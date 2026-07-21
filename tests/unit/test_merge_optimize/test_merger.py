"""MergeEngine 单元测试."""

from __future__ import annotations

from pathlib import Path

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.merger import MergeEngine
from skill_manager.merge_optimize.versioner import VersionManager
from skill_manager.similarity.models import MergeSuggestion, SkillPair


def _make_skill(
    skill_id: str,
    name: str = "Test",
    instructions: str = "Do something.",
    triggers: list[str] | None = None,
) -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        instructions=instructions,
        source_format=skill_id.split(":")[0],
        triggers=triggers or [],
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


def _make_pair(skill_a_id: str, skill_b_id: str, final_score: float = 0.95) -> SkillPair:
    return SkillPair(
        skill_a_id=skill_a_id,
        skill_b_id=skill_b_id,
        skill_a_name="A",
        skill_b_name="B",
        final_score=final_score,
        overlap_type="full",
    )


class TestMergeKeepHighPerformer:
    def test_deprecate_low_performer(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill("codex:keeper"),
            _make_skill("codex:old"),
        ])
        engine = MergeEngine(registry=registry, versioner=vm)

        pair = _make_pair("codex:keeper", "codex:old")
        suggestion = MergeSuggestion(
            pair=pair,
            strategy="keep_high_performer",
            recommended_action="保留高分",
            keep_skill_id="codex:keeper",
            deprecate_skill_id="codex:old",
        )

        result = engine.execute(suggestion)
        assert result.success
        assert result.action == "deprecated"
        assert result.deprecate_skill_id == "codex:old"
        assert result.keep_skill_id == "codex:keeper"

        # 废弃技能应有标记
        deprecated = registry.get_by_id("codex:old")
        assert deprecated is not None
        assert deprecated.metadata.get("_sm_deprecated") is True

    def test_keep_without_deprecate_id_fails(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([_make_skill("codex:a"), _make_skill("codex:b")])
        engine = MergeEngine(registry=registry, versioner=vm)

        pair = _make_pair("codex:a", "codex:b")
        suggestion = MergeSuggestion(
            pair=pair,
            strategy="keep_high_performer",
            recommended_action="",
        )

        result = engine.execute(suggestion)
        assert not result.success


class TestMergeSpecialize:
    def test_specialize_preserves_distinct_triggers(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill("codex:a", triggers=["deploy"]),
            _make_skill("codex:b", triggers=["ship"]),
        ])
        engine = MergeEngine(registry=registry, versioner=vm)

        pair = _make_pair("codex:a", "codex:b", final_score=0.8)
        pair.overlap_type = "partial"
        suggestion = MergeSuggestion(
            pair=pair,
            strategy="specialize",
            recommended_action="特殊化",
        )

        result = engine.execute(suggestion)
        assert result.success
        assert result.action == "specialized"

        skill_a = registry.get_by_id("codex:a")
        assert skill_a is not None
        assert skill_a.triggers == ["deploy"]
        skill_b = registry.get_by_id("codex:b")
        assert skill_b is not None
        assert skill_b.triggers == ["ship"]


class TestMergeComposite:
    def test_composite_creates_new_skill(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill("codex:a", name="Deploy"),
            _make_skill("codex:b", name="Test"),
        ])
        engine = MergeEngine(registry=registry, versioner=vm)

        pair = _make_pair("codex:a", "codex:b", final_score=0.6)
        pair.overlap_type = "complementary"
        suggestion = MergeSuggestion(
            pair=pair,
            strategy="composite",
            recommended_action="组合",
        )

        result = engine.execute(suggestion)
        assert result.success
        assert result.action == "composite"
        assert result.new_skill_id is not None
        assert result.new_skill_id.startswith("codex:composite-")

        new_skill = registry.get_by_id(result.new_skill_id)
        assert new_skill is not None
        assert new_skill.source_format == "codex"
        assert "Deploy" in new_skill.description

    def test_cross_platform_merge_is_rejected(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill("codex:a"),
            _make_skill("claude:b"),
        ])
        engine = MergeEngine(registry=registry, versioner=vm)
        suggestion = MergeSuggestion(
            pair=_make_pair("codex:a", "claude:b"),
            strategy="composite",
            recommended_action="组合",
        )

        result = engine.execute(suggestion)

        assert not result.success
        assert result.action == "noop"
        assert "跨平台" in result.message


class TestMergePreview:
    def test_preview_keep_high(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([])
        engine = MergeEngine(registry=registry, versioner=vm)

        pair = _make_pair("a", "b")
        suggestion = MergeSuggestion(
            pair=pair,
            strategy="keep_high_performer",
            recommended_action="保留 a",
            keep_skill_id="a",
            deprecate_skill_id="b",
        )

        preview = engine.preview(suggestion)
        assert "保留高分" in preview
        assert "a" in preview


class TestMergeCycleDetection:
    def test_no_cycle_normal(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        registry = FakeRegistry([
            _make_skill("codex:a"),
            _make_skill("codex:b"),
        ])
        engine = MergeEngine(registry=registry, versioner=vm)

        pair = _make_pair("codex:a", "codex:b")
        suggestion = MergeSuggestion(
            pair=pair,
            strategy="keep_high_performer",
            recommended_action="",
            keep_skill_id="codex:a",
            deprecate_skill_id="codex:b",
        )

        assert not engine._has_cycle(suggestion)
