"""ForgettingEngine 决策逻辑单元测试."""

from __future__ import annotations

from pathlib import Path

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.forgetting.engine import ForgettingEngine
from skill_manager.forgetting.models import CompressionLayer, ForgettingDecision


def _make_skill(
    skill_id: str = "codex:test",
    name: str = "Test",
    instructions: str = "Do something.",
    importance: int = 5,
) -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        instructions=instructions,
        source_format=skill_id.split(":")[0],
        metadata={"importance": importance},
    )


class FakeScorer:
    def __init__(self, total_score: float = 50, last_used_days: float = 0, usage_count: int = 10, importance: int = 5):
        self._score = total_score
        self._days = last_used_days
        self._count = usage_count
        self._importance = importance

    def compute_score(self, skill):
        from skill_manager.usage.models import ScoreBreakdown
        return ScoreBreakdown(
            skill_id=skill.id,
            skill_name=skill.name,
            total_score=self._score,
            usage_count=self._count,
            last_used_days=self._days,
            importance=self._importance,
        )


class FakeRegistry:
    def __init__(self, skills: list[CanonicalSkill]) -> None:
        self._skills = {s.id: s for s in skills}

    def list_all(self) -> list[CanonicalSkill]:
        return list(self._skills.values())

    def get_by_id(self, skill_id: str) -> CanonicalSkill | None:
        return self._skills.get(skill_id)

    def add_skill(self, skill: CanonicalSkill) -> None:
        self._skills[skill.id] = skill


class FakeTracker:
    def get_aggregate(self, skill_id: str):
        return None

    def get_all_aggregates(self):
        return {}


class FakeVersioner:
    def __init__(self) -> None:
        self._archived: list = []

    def archive(self, skill, reason="") -> int:
        self._archived.append((skill.id, reason))
        return len(self._archived)


class TestForgettingEngineDecision:
    def test_importance_10_protected(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=5, last_used_days=200, importance=10)
        registry = FakeRegistry([_make_skill(importance=10)])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=FakeVersioner(),
            log_dir=tmp_path,
        )

        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        assert dec.should_compress is False
        assert "永不过滤" in dec.reason

    def test_low_score_old_skill_recommends_mvsr(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=5, last_used_days=100, importance=5)
        registry = FakeRegistry([_make_skill()])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=FakeVersioner(),
            log_dir=tmp_path,
        )

        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        assert dec.recommended_layer == CompressionLayer.MVSR
        assert dec.should_compress is True

    def test_high_score_recent_skill_keeps_full(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=80, last_used_days=5, importance=5)
        registry = FakeRegistry([_make_skill()])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=FakeVersioner(),
            log_dir=tmp_path,
        )

        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        assert dec.recommended_layer == CompressionLayer.FULL
        assert dec.should_compress is False

    def test_medium_score_old_triggers_compact(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=30, last_used_days=40, importance=5)
        registry = FakeRegistry([_make_skill()])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=FakeVersioner(),
            log_dir=tmp_path,
        )

        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        assert dec.recommended_layer == CompressionLayer.COMPACT

    def test_nonexistent_skill(self, tmp_path: Path) -> None:
        registry = FakeRegistry([])
        engine = ForgettingEngine(
            scorer=FakeScorer(), tracker=FakeTracker(),
            registry=registry, versioner=FakeVersioner(),
            log_dir=tmp_path,
        )
        assert engine.analyze_skill("nonexistent") is None


class TestForgettingEngineExecute:
    def test_execute_compresses_and_archives(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=5, last_used_days=100)
        versioner = FakeVersioner()
        registry = FakeRegistry([
            _make_skill(instructions="Deploy the app.\n\n必须 verify.\n\nExtra notes."),
        ])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=versioner,
            log_dir=tmp_path,
        )

        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        dec.should_compress = True

        records = engine.execute([dec])
        assert len(records) == 1
        assert len(versioner._archived) == 1  # 归档被调用

        # 技能已被压缩
        skill = registry.get_by_id("codex:test")
        assert skill is not None
        assert skill.metadata.get("_sm_forget_layer") == "mvsr"


class TestForgettingEngineRestore:
    def test_restore_recovers_original(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=5, last_used_days=100)
        versioner = FakeVersioner()
        original_instr = "Original full instructions for testing."
        registry = FakeRegistry([_make_skill(instructions=original_instr)])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=versioner,
            log_dir=tmp_path,
        )

        # 先压缩
        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        dec.should_compress = True
        engine.execute([dec])

        # 再恢复
        restored = engine.restore("codex:test")
        assert restored is not None
        assert restored.instructions == original_instr


class TestForgettingEngineCooldown:
    def test_cooldown_active_after_execute(self, tmp_path: Path) -> None:
        scorer = FakeScorer(total_score=5, last_used_days=100)
        versioner = FakeVersioner()
        registry = FakeRegistry([_make_skill()])
        engine = ForgettingEngine(
            scorer=scorer, tracker=FakeTracker(),
            registry=registry, versioner=versioner,
            log_dir=tmp_path,
        )
        # 设置冷却期为365天（执行后立即可见）
        engine._cooldown_days = 365

        dec = engine.analyze_skill("codex:test")
        assert dec is not None
        dec.should_compress = True
        engine.execute([dec])

        # 再次分析应该显示冷却期
        dec2 = engine.analyze_skill("codex:test")
        assert dec2 is not None
        assert dec2.cooldown_active is True


class TestSingleton:
    def test_get_forgetting_engine(self) -> None:
        from skill_manager.forgetting.engine import get_forgetting_engine
        e1 = get_forgetting_engine()
        e2 = get_forgetting_engine()
        assert e1 is e2
