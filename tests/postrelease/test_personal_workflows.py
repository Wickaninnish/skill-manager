"""End-to-end library operations against disposable homes, projects and actual files."""

import hashlib
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.health import cases
from skill_manager.library.manager import Library, preview
from skill_manager.library.packages import LibraryError
from skill_manager.library.projects import Journal
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare, receipt, recheck, scan

USER_PATHS = (".agents/skills", ".claude/skills", ".config/opencode/skills", ".qoder/skills")
PROJECT_PATHS = (".agents/skills", ".claude/skills", ".opencode/skills", ".qoder/skills")


@pytest.fixture(name="tmp_path")
def personal_workspace():
    # Leave room for package digests and backup paths under a long Windows TEMP.
    with TemporaryDirectory(prefix="lib-") as folder:
        yield Path(folder)


def bundle(path, name="qa-release", content=b"initial"):
    (path / "references").mkdir(parents=True, exist_ok=True)
    (path / "templates/empty").mkdir(parents=True, exist_ok=True)
    (path / "scripts").mkdir(exist_ok=True)
    (path / "SKILL.md").write_bytes(
        f"---\nname: {name}\ndescription: 交付检查\nmetadata:\n  version: '2.2'\n---\n"
        "[check](references/check.md)\n".encode()
    )
    (path / "references/check.md").write_bytes(content)
    (path / "templates/样例.bin").write_bytes(b"\x00\xff\x80\r\n")
    (path / "scripts/check.py").write_bytes(b"raise AssertionError('do not execute')\n")
    return path


def contents(folder):
    """Read files independently of the library's digest and include empty directories."""
    assert folder.is_dir()
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() if p.is_file() else None
        for p in folder.rglob("*")
    }


def test_discover_personal_and_project_copies_without_confusing_their_paths(tmp_path):
    home, project = tmp_path / "本机 用户", tmp_path / "交付 项目"
    personal = [home / p for p in (*USER_PATHS, ".codex/skills")]
    local = [project / p for p in PROJECT_PATHS]
    protected = [
        home / p for p in (".codex/skills/.system", ".codex/plugins/cache", ".claude/plugins/cache")
    ]
    for i, folder in enumerate(personal + local + protected):
        bundle(folder / "qa-release", content=bytes([i]))
    before = contents(home), contents(project)
    lib = Library(tmp_path / "store", home)
    assert len(lib.roots) == 8
    lib.discover(home, project)
    lib.discover(home, project)
    assert len(lib.roots) == 12
    rows = lib.inventory()
    assert len({r.key for r in rows}) == len(rows) == 12
    assert {r.folder.parent for r in rows if r.readonly} == set(protected)
    assert {r.folder.parent for r in rows if not r.readonly} == set(personal + local)
    assert all(r.pkg.version == "2.2" for r in rows)
    home_keys = {r.key for r in rows if r.folder.parent in personal}
    lib.organize("交付")
    lib.label(home_keys, category="交付", tags=["Windows", " Windows ", ""], favorite=True)
    lib.organize("交付", rename="验收")
    reopened = Library(lib.folder)
    assert {r.key for r in reopened.inventory() if r.category == "验收"} == home_keys
    reopened.organize("验收", rename="")
    for row in reopened.inventory():
        assert not row.category
        assert row.favorite == (row.key in home_keys)
        assert row.tags == (("Windows",) if row.key in home_keys else ())
        if row.readonly:
            with pytest.raises(LibraryError, match="只读"):
                reopened.sync([row], [])
    assert (contents(home), contents(project)) == before
    assert not reopened.history()


def test_adopt_across_four_platforms_and_custom_then_restore_local_edit(tmp_path):
    home = tmp_path / "个人 空间"
    platforms = [home / path for path in USER_PATHS]
    extra = tmp_path / "自定义 目录"
    for folder in [*platforms, extra]:
        folder.mkdir(parents=True)
    source = bundle(platforms[0] / "历史目录")
    original = contents(source)
    lib = Library(tmp_path / "store", home)
    custom = lib.register("自定义", extra)
    targets = [p / "qa-release" for p in platforms[1:]]
    snap = Snapshot()
    other_roots = [rid for rid in lib.roots if rid != custom]
    plan = prepare(lib, snap, None, "sync", lib.inventory(), other_roots)
    assert not any(p.exists() for p in targets) and not lib.history()
    plan.apply(lib, snap, None)
    (row,) = lib.inventory()
    assert not row.needs_sync() and custom not in row.targets and not list(extra.iterdir())
    assert all(contents(p) == original for p in [source, *targets])
    assert prepare(lib, snap, None, "sync", [row], list(row.targets)) is None
    prepare(lib, snap, None, "sync", [row], [custom]).apply(lib, snap, None)
    targets.append(extra / "qa-release")
    (extra / "qa-release/references/check.md").write_bytes(b"custom edit")
    (row,) = lib.inventory()
    assert row.needs_sync(custom) and row.status[custom] == "本地修改"
    with pytest.raises(LibraryError, match="本地修改"):
        prepare(lib, snap, None, "sync", [row], [custom])
    local = lib.local_candidate(row, custom)
    edited = contents(targets[-1])
    prepare(lib, snap, None, "update", [(row, local)], local=custom).apply(lib, snap, None)
    assert all(contents(p) == edited for p in [source, *targets])
    reopened = Library(lib.folder)
    prepare(reopened, snap, None, "restore", lib.last_event_id).apply(reopened, snap, None)
    assert contents(targets[-1]) == edited
    assert all(contents(p) == original for p in [source, *targets[:-1]])
    (row,) = reopened.inventory()
    assert row.needs_sync(custom) and contents(row.folder) == original


def test_repair_missing_copy_without_overwriting_a_different_platforms_script(tmp_path):
    platforms = [tmp_path / p for p in USER_PATHS]
    for p in platforms:
        p.mkdir(parents=True)
    lib = Library(tmp_path / "store", tmp_path)
    ids = {Path(r["path"]): rid for rid, r in lib.roots.items()}
    source = bundle(tmp_path / "external")
    original = contents(source)
    with Catalog(source / "SKILL.md", lib.folder) as catalog:
        lib.install(catalog.rows, list(lib.roots))
    copies = [p / "qa-release" for p in platforms]
    copies[3].rename(tmp_path / "moved-away")
    local_script = copies[1] / "scripts/check.py"
    local_script.write_bytes(b"# personal edit\n")
    changed, missing = ids[platforms[1]], ids[platforms[3]]
    (row,) = lib.inventory()
    assert row.status[missing] == "已缺失" and row.status[changed] == "本地修改"
    assert {rid for rid in ids.values() if row.needs_sync(rid)} == {changed, missing}
    with pytest.raises(LibraryError, match="本地修改"):
        lib.sync([row], [missing, changed])
    assert not copies[3].exists() and len(lib.history()) == 1
    lib.sync([row], [missing])
    assert local_script.read_bytes() == b"# personal edit\n"
    assert all(contents(copies[i]) == original for i in (0, 2, 3))
    (row,) = lib.inventory()
    assert row.needs_sync(changed) and not row.needs_sync(missing)
    local = lib.local_candidate(row, changed)
    assert "+# personal edit" in preview(row, local)
    snap = Snapshot()
    plan = prepare(lib, snap, None, "reset_copy", row, changed, local)
    local_script.write_bytes(b"# later edit\n")
    with pytest.raises(LibraryError, match="本地修改"):
        plan.apply(lib, snap, None)
    assert local_script.read_bytes() == b"# later edit\n" and len(lib.history()) == 2
    lib.reset_copy(row, changed, lib.local_candidate(row, changed))
    assert all(contents(p) == original for p in copies)
    lib.restore(lib.last_event_id)
    assert local_script.read_bytes() == b"# later edit\n"
    assert contents(source) == contents(tmp_path / "moved-away") == original


def test_zip_same_version_batch_update_with_conflict_and_lost_source(tmp_path):
    folders = [tmp_path / p for p in PROJECT_PATHS]
    for p in folders:
        p.mkdir(parents=True)
    lib = Library(tmp_path / "store")
    lib.discover(tmp_path / "empty-home", tmp_path)
    source, archive = tmp_path / "source", tmp_path / "来源 包.zip"
    names = ("qa-release", "qa-review")

    def publish(content):
        with zipfile.ZipFile(archive, "w") as output:
            for name in names:
                for p in bundle(source / name, name, content).rglob("*"):
                    output.write(p, p.relative_to(source).as_posix())

    publish(b"initial")
    snap = Snapshot()
    with Catalog(archive, lib.folder) as catalog:
        plan = prepare(lib, snap, None, "install", catalog.rows, [])
    plan.apply(lib, snap, None)
    assert all(not r.needs_sync() and not r.targets for r in lib.inventory())
    assert all(not list(p.iterdir()) for p in folders)
    lib.sync(lib.inventory(), list(lib.roots))
    publish(b"revised")
    rows = lib.inventory()
    offers, errors = lib.check(rows)
    assert not errors and len(offers) == 2
    changes = [(r, offers[r.key]) for r in rows]
    for r, offer in changes:
        assert offer.package.version == r.pkg.version
        assert "+revised" in preview(r, offer)
    plan = prepare(lib, snap, None, "update", changes)
    conflict = folders[-1] / names[-1] / "references/check.md"
    conflict.write_bytes(b"personal")
    before = [contents(p) for p in folders]
    with pytest.raises(LibraryError, match="本地修改"):
        plan.apply(lib, snap, None)
    assert [contents(p) for p in folders] == before and len(lib.history()) == 2
    conflict.write_bytes(b"initial")
    prepare(lib, snap, None, "update", changes).apply(lib, snap, None)
    assert len(lib.history()[0]["files"]) == len(names) * len(folders) == 8
    archive.rename(tmp_path / "offline.zip")
    offers, errors = lib.check(lib.inventory())
    assert not offers and len(errors) == 1
    assert all(contents(p / name) == contents(source / name) for p in folders for name in names)
    lib.restore(lib.last_event_id)
    assert all(
        (p / n / "references/check.md").read_bytes() == b"initial" for p in folders for n in names
    )


def test_offline_repair_revalidation_preserves_the_original_four_results(tmp_path):
    folders = [tmp_path / p for p in USER_PATHS]
    donor = bundle(tmp_path / ".codex/skills/qa-release")
    digest = hashlib.sha256((donor / "references/check.md").read_bytes()).hexdigest()
    targets = [bundle(p / "qa-release") for p in folders]
    for p in targets:
        (p / "references/check.md").unlink()
    lib = Library(tmp_path / "store", tmp_path)
    snap = Snapshot(project=tmp_path)
    report = scan(lib, snap, tmp_path)
    requests = [
        (report.units[c.ids[0]], c.candidates[0], c.primary.missing)
        for c in cases(report)
        if c.batchable
    ]
    assert len(requests) == 4
    plan = prepare(lib, snap, tmp_path, "repair_many", requests)
    assert all(not (p / "references/check.md").exists() for p in targets)
    proof = receipt(plan, plan.apply(lib, snap, tmp_path))
    assert len(proof["verification"]) == 4
    assert all(
        v["result"] == "已修复" and v["actual_sha256"] == digest for v in proof["verification"]
    )
    journal = Journal(lib.folder, tmp_path)
    journal.record(proof)
    (targets[1] / "references/check.md").unlink()
    (targets[2] / "references/check.md").write_bytes(b"different")
    (targets[3] / "other").write_bytes(b"new sibling")
    stamp, previous = journal.history()[0]
    checked = recheck(stamp, previous, scan(lib, snap, tmp_path))
    journal.record(checked)
    assert {Path(v["target"]): v["result"] for v in checked["verification"]} == dict(
        zip(targets, ["已修复", "仍存在", "内容不符", "未核实"], strict=True)
    )
    latest, original = Journal(lib.folder, tmp_path).history()
    assert latest[1]["verified_against"] == stamp and original == (stamp, previous)
    assert latest[1]["warning"] == original[1]["warning"] == "未连接 Codex"
    assert len(lib.history()) == 1
