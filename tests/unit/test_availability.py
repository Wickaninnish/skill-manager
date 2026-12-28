"""Runtime observations are project-specific and never change the user's actual skills."""

from pathlib import Path

import pytest

from skill_manager.library.availability import Snapshot, Source, group_rows, personal
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, inspect


def listing(project, *paths, errors=None):
    return {
        "data": [
            {"cwd": str(project / "different"), "skills": []},
            {
                "cwd": str(project),
                "skills": [
                    {"path": str(path / "SKILL.md"), "enabled": enabled} for path, enabled in paths
                ],
                "errors": errors or [],
            },
        ]
    }


def test_activation_by_project_and_path(tmp_path):
    root = tmp_path / ".codex/skills"
    first = root / "skill"
    other = tmp_path / ".agents/skills/skill"
    result = listing(tmp_path, (first, False), (other, True))
    snap = Snapshot.parse(result, tmp_path)
    assert snap.status(first) == "已停用"
    assert snap.status(other) == "已启用"
    assert snap.status(root / "third") == "未加载"
    assert snap.status(tmp_path / ".claude/skills/skill") == "未核实"
    assert Snapshot().status(root / "third") == "未核实"
    with pytest.raises(ValueError):
        Snapshot.parse(result, tmp_path / "unknown")
    result["data"][1]["skills"][0]["enabled"] = "false"
    with pytest.raises(ValueError):
        Snapshot.parse(result, tmp_path)


def test_name_uses_list_or_manifest_never_just_the_folder(tmp_path):
    alias, folder, unknown = [tmp_path / p for p in ("alias", "v2", "weekly")]
    data = listing(tmp_path, (alias, True), (folder, False), (unknown, True))
    data["data"][1]["skills"][0]["name"] = "WEEKLY"
    for p, header in [(folder, "name: weekly"), (unknown, "description: no identity")]:
        p.mkdir()
        (p / "SKILL.md").write_text(f"---\n{header}\n---\n", encoding="utf8")
    snap = Snapshot.parse(data, tmp_path)
    assert snap.named("Weekly") == {alias, folder}
    assert unknown not in snap.names
    skills = data["data"][1]["skills"]
    skills.append({**skills[0], "name": "another"})
    with pytest.raises(ValueError):
        Snapshot.parse(data, tmp_path)
    skills[-1] = {**skills[0], "enabled": False}
    with pytest.raises(ValueError):
        Snapshot.parse(data, tmp_path)


def test_only_confirmed_older_versions_are_historical(tmp_path):
    root = tmp_path / ".codex/plugins/cache/store"
    new = root / "plugin/1.10.0/skills/feature"
    old = root / "plugin/1.9.0/skills/feature"
    disabled = root / "plugin/1.1.0/skills/feature"
    backup = root / "plugin-backup-abcdef/plugin/1.10.0/skills/feature"
    snap = Snapshot.parse(listing(tmp_path, (new, True), (disabled, False)), tmp_path)
    assert snap.status(new) == "已启用"
    assert snap.status(old) == snap.status(backup) == "历史缓存"
    assert snap.status(disabled) == "已停用"
    assert snap.status(new.parent / "other") == "仅缓存"
    assert snap.status(root / "plugin/1.12.0/skills/feature") == "仅缓存"
    assert snap.status(root / "plugin/abc123/skills/feature") == "仅缓存"
    assert snap.status(root / "another/1.9.0/skills/feature") == "仅缓存"
    assert Snapshot().status(old) == "未核实"
    assert Snapshot().status(backup) == "历史缓存"
    partial = Snapshot.parse(listing(tmp_path, (new, True), errors=["unreadable"]), tmp_path)
    assert partial.status(new) == "已启用"
    assert partial.status(old) == "未核实"


def test_read_only_plugin_without_header_and_strict_import(tmp_path):
    base = tmp_path / ".claude/plugins/cache/market/gemini/1.1.0/skills"
    good = base / "read-me"
    bad = base / "broken"
    user = tmp_path / ".agents/skills/invalid"
    for p in (good, bad, user):
        p.mkdir(parents=True)
        text = "# Test\n\nPlugin docs" if p != bad else "---\nname: [oops\n---\n# No fallback"
        (p / "SKILL.md").write_text(text, encoding="utf8")
    lib = Library(tmp_path / "lib", tmp_path)
    (row,) = lib.inventory()
    assert not personal(row) and row.readonly
    assert len(lib.errors) == 2
    assert row.pkg.name == "read-me" and row.pkg.description == "Plugin docs"
    source = Source.describe(row, lib.roots, Snapshot())
    assert source.version == "插件 1.1.0" and source.summary == "未核实"
    with pytest.raises(LibraryError):
        inspect(good, source=True)
    with pytest.raises(LibraryError):
        lib.sync([row], [])
    assert not lib.history()


def test_grouping_keeps_source_identity_and_version_fields(tmp_path):
    for folder, version in [
        (".agents/skills/a", "metadata:\n  version: 4.13.8"),
        (".codex/skills/b", "version: 4.11.1\nmetadata:\n  version: old"),
        (".codex/skills/.system/c", ""),
    ]:
        p = tmp_path / folder
        p.mkdir(parents=True)
        (p / "SKILL.md").write_text(f"---\nname: Example\n{version}\n---\n", encoding="utf8")
    lib = Library(tmp_path / "library", tmp_path)
    rid = next(k for k, v in lib.roots.items() if v["name"] == "Codex")
    lib.configure(rid, active=True, readonly=True)
    rows = lib.inventory()
    assert len({r.key for r in rows}) == 3 and len(group_rows(rows)) == 1
    assert {r.pkg.version for r in rows if personal(r)} == {"4.13.8", "4.11.1"}
    assert {r.pkg.version for r in rows if r.readonly} == {"4.13.8", ""}
    assert len({Source.describe(r, lib.roots, Snapshot()).source_label for r in rows}) == 3


def test_warehouse_and_multiple_targets(tmp_path):
    from skill_manager.library.sources import Catalog

    home = tmp_path / "home"
    for root in (".agents/skills", ".claude/skills"):
        (home / root).mkdir(parents=True)
    lib = Library(tmp_path / "lib", home)
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "SKILL.md").write_text("---\nname: example\n---\n", encoding="utf8")
    with Catalog(folder) as catalog:
        lib.install(catalog.rows, [])
    (row,) = lib.inventory()
    assert personal(row) and Source.describe(row, lib.roots, Snapshot()).summary == "仅仓库"
    lib.sync([row], list(lib.roots))
    (row,) = lib.inventory()
    path = home / ".agents/skills/example"
    snap = Snapshot.parse(listing(tmp_path, (path, True)), tmp_path)
    source = Source.describe(row, lib.roots, snap)
    assert source.summary == "部分启用"
    assert set(source.states.values()) == {"已启用", "未核实"}
    assert path in source.locations.values()
    assert str(Path(row.origin)) in source.info
