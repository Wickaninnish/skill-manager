"""VersionManager 单元测试."""

from __future__ import annotations

from pathlib import Path

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.versioner import VersionManager, get_version_manager


def _make_skill(skill_id: str = "codex:test", name: str = "Test") -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        instructions="Do something.",
        source_format=skill_id.split(":")[0],
    )


class TestVersionManagerArchive:
    def test_archive_increments_version(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill()

        v1 = vm.archive(skill, reason="initial")
        assert v1 == 1

        v2 = vm.archive(skill, reason="update")
        assert v2 == 2
        assert skill.metadata["_sm_version"] == 2

    def test_archive_creates_jsonl(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill()
        vm.archive(skill, reason="initial")

        history_file = tmp_path / "versions.jsonl"
        assert history_file.exists()

    def test_archive_parent_version(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill()
        vm.archive(skill, reason="init")
        vm.archive(skill, reason="child", parent_version=1)

        history = vm.get_history(skill.id)
        assert len(history) == 2
        assert history[1].get("parent_version") == 1


class TestVersionManagerGetHistory:
    def test_get_history_empty(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        assert vm.get_history("nonexistent") == []

    def test_get_history_returns_sorted(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill()
        vm.archive(skill, reason="v1")
        vm.archive(skill, reason="v2")
        vm.archive(skill, reason="v3")

        history = vm.get_history(skill.id)
        assert len(history) == 3
        assert history[0]["version_num"] == 1
        assert history[2]["version_num"] == 3

    def test_get_history_filters_by_skill_id(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        vm.archive(_make_skill("codex:a"), reason="a")
        vm.archive(_make_skill("codex:b"), reason="b")

        assert len(vm.get_history("codex:a")) == 1
        assert len(vm.get_history("codex:b")) == 1


class TestVersionManagerGetVersion:
    def test_get_version_restores_skill(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill(name="Original")
        vm.archive(skill, reason="init")

        restored = vm.get_version(skill.id, 1)
        assert restored is not None
        assert restored.name == "Original"

    def test_get_version_not_found(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        assert vm.get_version("nonexistent", 99) is None


class TestVersionManagerRollback:
    def test_rollback_returns_target_version(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill(name="v1")
        vm.archive(skill, reason="v1")

        skill.name = "v2"
        vm.archive(skill, reason="v2")

        restored = vm.rollback(skill.id, 1)
        assert restored is not None
        assert restored.name == "v1"

    def test_rollback_nonexistent(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        assert vm.rollback("nonexistent", 1) is None


class TestVersionManagerBumpVersion:
    def test_bump_version_increments(self, tmp_path: Path) -> None:
        vm = VersionManager(history_dir=tmp_path)
        skill = _make_skill()

        vm.bump_version(skill)
        assert skill.metadata["_sm_version"] == 1

        vm.bump_version(skill)
        assert skill.metadata["_sm_version"] == 2


class TestSingleton:
    def test_get_version_manager(self) -> None:
        v1 = get_version_manager()
        v2 = get_version_manager()
        assert v1 is v2
