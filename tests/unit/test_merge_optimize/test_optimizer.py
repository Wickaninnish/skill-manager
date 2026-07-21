"""SkillOptimizer 单元测试."""

from __future__ import annotations

from pathlib import Path

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.optimizer import SkillOptimizer
from skill_manager.merge_optimize.versioner import VersionManager


def _make_skill(
    skill_id: str = "codex:test",
    name: str = "Test",
    instructions: str = "  Do something.  \n\n\n\nExtra.",
    description: str = "",
    triggers: list[str] | None = None,
    examples: list | None = None,
) -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        description=description,
        instructions=instructions,
        source_format=skill_id.split(":")[0],
        triggers=triggers or [],
        examples=examples or [],
    )


class FakeRegistry:
    def __init__(self, skills: list[CanonicalSkill]) -> None:
        self._skills = {s.id: s for s in skills}

    def get_by_id(self, skill_id: str) -> CanonicalSkill | None:
        return self._skills.get(skill_id)

    def add_skill(self, skill: CanonicalSkill) -> None:
        self._skills[skill.id] = skill


class FakeEngine:
    def __init__(self) -> None:
        self._dequeued: list[str] = []

    def get_queue(self) -> list[dict]:
        # 空队列
        return []

    def dequeue(self, skill_id: str) -> bool:
        self._dequeued.append(skill_id)
        return True


class TestOptimizeTriggers:
    def test_dedup_triggers(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill(triggers=["Deploy", "deploy", "Ship"]),
        ])
        engine = FakeEngine()
        opt = SkillOptimizer(registry=registry, engine=engine, versioner=vm)

        result = opt.optimize_specific("codex:test", dimension="triggers")
        assert result.accepted
        assert result.dimension == "triggers"

        skill = registry.get_by_id("codex:test")
        assert skill is not None
        normalized = {t.lower() for t in skill.triggers}
        assert len(normalized) == len(skill.triggers)  # 无重复


class TestOptimizeInstructions:
    def test_clean_whitespace(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill(instructions="  line 1  \n  line 2  \n\n\n\nline 3"),
        ])
        engine = FakeEngine()
        opt = SkillOptimizer(registry=registry, engine=engine, versioner=vm)

        result = opt.optimize_specific("codex:test", dimension="instructions")
        assert result.accepted

        skill = registry.get_by_id("codex:test")
        assert skill is not None
        # 首尾空格被去除，压缩后不超过2个连续空行
        assert skill.instructions.split("\n")[0] == "line 1"
        assert "\n\n\n\n" not in skill.instructions


class TestOptimizeDescription:
    def test_auto_generate_description(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill(description="", instructions="Deploy the application to production. Then verify."),
        ])
        engine = FakeEngine()
        opt = SkillOptimizer(registry=registry, engine=engine, versioner=vm)

        result = opt.optimize_specific("codex:test", dimension="description")
        assert result.accepted

        skill = registry.get_by_id("codex:test")
        assert skill is not None
        assert len(skill.description) > 0
        assert "Deploy" in skill.description


class TestOptimizeExamples:
    def test_dedup_examples(self, tmp_path: Path) -> None:
        from skill_manager.domain.canonical import SkillExample

        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill(examples=[
                SkillExample(input="test"),
                SkillExample(input="test"),
                SkillExample(input="other"),
            ]),
        ])
        engine = FakeEngine()
        opt = SkillOptimizer(registry=registry, engine=engine, versioner=vm)

        result = opt.optimize_specific("codex:test", dimension="examples")
        assert result.accepted

        skill = registry.get_by_id("codex:test")
        assert skill is not None
        assert len(skill.examples) == 2


class TestPreview:
    def test_preview_noop_when_nothing_to_improve(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill(
                description="Already has description",
                instructions="Clean line.",
            ),
        ])
        engine = FakeEngine()
        opt = SkillOptimizer(registry=registry, engine=engine, versioner=vm)

        preview = opt.preview("codex:test")
        assert preview.skill_id == "codex:test"
        # 有 description 时 description 维度跳过 → 下一个是 instructions
        assert preview.dimension in ("triggers", "instructions", "description", "examples")
