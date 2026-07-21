"""Single-platform root management and transactional publication tests."""

from __future__ import annotations

from pathlib import Path

from skill_manager.adapters.registry import AdapterRegistry
from skill_manager.skill.backup import create_snapshot, restore_snapshot, tree_digest
from skill_manager.skill.managed_root import ManagedRootStore
from skill_manager.skill.persistence import persist_skills
from skill_manager.skill.registry import SkillRegistry


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _codex_root(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / ".codex" / "skills"
    skill_file = root / "vercel-deploy" / "SKILL.md"
    skill_file.parent.mkdir(parents=True)
    skill_file.write_bytes((FIXTURES / "sample_codex_skill.md").read_bytes())
    return root, skill_file


def test_managed_root_is_single_active_and_backup_is_sibling(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    first, _ = _codex_root(tmp_path)
    second = tmp_path / ".claude" / "skills"
    second.mkdir(parents=True)
    store = ManagedRootStore()

    first_root = store.register(first, "codex")
    second_root = store.register(second, "claude")

    assert first_root.backups.parent == first.parent
    assert first_root.backups.name == "skills_backup"
    assert store.get_active() == second_root
    assert len(store.list_all()) == 2


def test_registry_reads_real_platform_root_not_data_copy(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    root, _ = _codex_root(tmp_path)
    ManagedRootStore().register(root, "codex")
    (tmp_path / "data" / "skills").mkdir(parents=True)
    (tmp_path / "data" / "skills" / "ignored.md").write_text(
        "not a skill", encoding="utf-8"
    )

    registry = SkillRegistry()
    registry.reload()

    assert registry.get_by_id("codex:vercel-deploy") is not None
    assert registry.count() == 1


def test_publication_updates_original_and_creates_verified_full_snapshot(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    root, skill_file = _codex_root(tmp_path)
    auxiliary = root / "vercel-deploy" / "references" / "notes.txt"
    auxiliary.parent.mkdir(parents=True)
    auxiliary.write_text("keep me", encoding="utf-8")
    ManagedRootStore().register(root, "codex")
    registry = SkillRegistry()
    registry.reload()
    skill = registry.get_by_id("codex:vercel-deploy")
    assert skill is not None
    original = skill_file.read_text(encoding="utf-8")
    skill.description = "Updated directly in the Agent platform directory"
    skill.metadata["importance"] = 9

    result = persist_skills(
        [skill], AdapterRegistry(), operation="test-optimize"
    )

    assert result.success, result.error
    assert "Updated directly" in skill_file.read_text(encoding="utf-8")
    assert auxiliary.read_text(encoding="utf-8") == "keep me"
    snapshot = Path(result.snapshot_path or "")
    assert snapshot.parent == root.parent / "skills_backup"
    assert (snapshot / "skills" / "vercel-deploy" / "SKILL.md").read_text(
        encoding="utf-8"
    ) == original
    assert (snapshot / "skills" / "vercel-deploy" / "references" / "notes.txt").exists()

    registry.reload()
    reloaded = registry.get_by_id("codex:vercel-deploy")
    assert reloaded is not None
    assert reloaded.metadata["importance"] == 9


def test_deprecation_removes_active_package_but_backup_keeps_it(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    root, skill_file = _codex_root(tmp_path)
    ManagedRootStore().register(root, "codex")
    registry = SkillRegistry()
    registry.reload()
    skill = registry.get_by_id("codex:vercel-deploy")
    assert skill is not None
    skill.metadata["_sm_deprecated"] = True

    result = persist_skills(
        [skill], AdapterRegistry(), operation="test-merge-deprecate"
    )

    assert result.success, result.error
    assert not skill_file.exists()
    snapshot = Path(result.snapshot_path or "")
    assert (
        snapshot / "skills" / "vercel-deploy" / "SKILL.md"
    ).exists()


def test_snapshot_restore_round_trip(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    root.mkdir()
    source = root / "value.txt"
    source.write_text("before", encoding="utf-8")
    digest = tree_digest(root)
    snapshot = create_snapshot(root, tmp_path / "skills_backup", "test")
    source.write_text("after", encoding="utf-8")

    restore_snapshot(snapshot.path, root)

    assert source.read_text(encoding="utf-8") == "before"
    assert tree_digest(root) == digest


def test_publication_rejects_cross_platform_skill_without_touching_root(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    root, skill_file = _codex_root(tmp_path)
    ManagedRootStore().register(root, "codex")
    registry = SkillRegistry()
    registry.reload()
    skill = registry.get_by_id("codex:vercel-deploy")
    assert skill is not None
    before = skill_file.read_bytes()
    skill.source_format = "claude"

    result = persist_skills([skill], AdapterRegistry(), operation="invalid")

    assert not result.success
    assert skill_file.read_bytes() == before
    assert not (root.parent / "skills_backup").exists()
