"""Offline full-package acceptance tests. All roots are disposable."""

from __future__ import annotations

import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest

from skill_manager.library import sources, storage
from skill_manager.library.manager import Library, effective_undos, preview
from skill_manager.library.packages import LibraryError, component, digest, linked
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import Draft


def package(folder: Path, name="report", version="1.0", text="生成日报") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {text}\nversion: '{version}'\n---\n# {text}",
        encoding="utf8",
    )
    (folder / "scripts").mkdir(exist_ok=True)
    (folder / "scripts" / "run.py").write_text("raise RuntimeError('never run')", encoding="utf8")
    (folder / "image.bin").write_bytes(b"\x00\x17\xff")
    return folder


@pytest.fixture
def setup(tmp_path):
    app = Library(tmp_path / "data")
    dirs = [tmp_path / n for n in ["Codex", "Claude", "OpenCode"]]
    for d in dirs:
        d.mkdir()
    ids = [app.register(d.name, d) for d in dirs]
    return app, dirs, ids, package(tmp_path / "source")


def test_in_place_then_adopt_and_sync(setup):
    app, dirs, ids, _ = setup
    source = package(dirs[0] / "custom-dir")
    original = (source / "SKILL.md").read_bytes()
    (row,) = app.inventory()
    assert row.kind == "原地" and not list(app.objects.iterdir())
    app.organize("报告")
    app.label([row.key], category="报告", tags=["中文", "办公"], favorite=True)
    app.sync([row], ids[:2])
    app = Library(app.folder)
    (row,) = app.inventory()
    assert row.managed and row.tags == ("中文", "办公") and row.favorite
    assert row.category == "报告" and list(app.objects.iterdir()) == [row.folder]
    assert (dirs[1] / "report" / "SKILL.md").read_bytes() == original
    assert (source / "SKILL.md").read_bytes() == original
    app.organize("报告", rename="写作")
    assert app.inventory()[0].category == "写作"
    app.organize("写作", rename="")
    assert not app.inventory()[0].category
    app.restore(app.history()[0]["id"])
    assert (source / "SKILL.md").exists() and not (dirs[1] / "report").exists()
    assert not app.inventory()[0].managed


def test_install_update_uninstall_restore(setup):
    app, dirs, ids, source = setup
    with Catalog(source) as cat:
        app.install(cat.rows, ids[:2])
    (row,) = app.inventory()
    assert set(row.targets) == set(ids[:2])
    app.sync([row], ids)
    (row,) = app.inventory()
    assert (dirs[2] / "report" / "image.bin").read_bytes() == b"\x00\x17\xff"
    assert app.check([row]) == ({}, [])
    package(source, version="2.0", text="新版")
    offers, errors = app.check([row])
    assert not errors and "+# 新版" in preview(row, offers[row.key])
    app.update([(row, offers[row.key])])
    assert app.inventory()[0].pkg.version == "2.0"
    assert all("新版" in (d / "report/SKILL.md").read_text("utf8") for d in dirs)
    app.restore(app.history()[0]["id"])
    (row,) = app.inventory()
    assert row.pkg.version == "1.0"
    app.uninstall([row], ids[:1])
    assert not (dirs[0] / "report").exists()
    assert (dirs[1] / "report").exists()
    app.uninstall(app.inventory(), [], remove=True)
    assert not app.inventory()
    app.restore(app.history()[0]["id"])
    assert len(app.inventory()[0].targets) == 2


def test_local_change_conflict_resolution(setup):
    app, dirs, ids, src = setup
    app.install(Catalog(src).rows, ids)
    package(src, version="1.1")
    (row,) = app.inventory()
    offers, _ = app.check([row])
    local = dirs[1] / "report" / "scripts" / "run.py"
    local.write_text("local", encoding="utf8")
    with pytest.raises(LibraryError):
        app.update([(row, offers[row.key])])
    assert app.inventory()[0].status[ids[1]] == "本地修改"
    assert local.read_text() == "local" and app.inventory()[0].pkg.version == "1.0"
    with pytest.raises(LibraryError):
        app.uninstall([row], [], remove=True)
    app.update([(row, app.local_candidate(row, ids[1]))], local=ids[1])
    assert all((d / "report/scripts/run.py").read_text() == "local" for d in dirs)
    assert not app.inventory()[0].problem


def test_external_uninstall_and_collision_safe_restore(setup):
    app, dirs, ids, src = setup
    local = package(dirs[0] / "report")
    (row,) = app.inventory()
    app.uninstall([row], [ids[0]])
    assert not local.exists()
    event = app.history()[0]
    package(local, version="other")
    with pytest.raises(LibraryError):
        app.restore(event["id"])
    with pytest.raises(LibraryError):
        app.install(Catalog(src).rows, ids)
    assert app.inventory()[0].pkg.version == "other"
    assert not (dirs[1] / "report").exists()


def test_stale_local_selection_cannot_delete_adopted_target(setup):
    app, dirs, ids, _ = setup
    local = package(dirs[0] / "report")
    (stale,) = app.inventory()
    app.sync([stale], [])
    with pytest.raises(LibraryError):
        app.uninstall([stale], [ids[0]])
    assert local.is_dir() and not app.inventory()[0].problem
    assert len(app.history()) == 1


def test_target_selection_is_detached_from_database_state(setup):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    (row,) = app.inventory()
    unrelated = package(dirs[1] / "unrelated")
    row.targets[ids[1]] = unrelated.name
    with pytest.raises(LibraryError):
        app.uninstall([row], [ids[1]])
    assert unrelated.is_dir() and len(app.history()) == 1


@pytest.mark.parametrize("occupied", ["record", "external", "record-and-file"])
def test_undo_missing_installation_does_not_capture_new_owner(setup, occupied):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    target = dirs[0] / "report"
    target.rename(src.parent / "moved")
    app.uninstall(app.inventory(), ids)
    event = app.history()[0]
    if occupied == "external":
        package(target, version="external")
    else:
        with Catalog(package(src.parent / "other", version="new")) as cat:
            app.install(cat.rows, ids[:1])
        if occupied == "record":
            target.rename(src.parent / "moved-again")
    history, state = app.history(), app.state
    with pytest.raises(LibraryError):
        app.restore(event["id"])
    assert app.history() == history and app.state == state
    assert target.exists() == (occupied != "record")


def test_undo_missing_installation_can_restore_and_repair(setup):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    target = dirs[0] / "report"
    target.rename(src.parent / "moved")
    app.uninstall(app.inventory(), [], remove=True)
    app.restore(app.history()[0]["id"])
    (row,) = app.inventory()
    assert row.status[ids[0]] == "已缺失" and not target.exists()
    app.sync([row], ids[:1])
    assert target.is_dir() and not app.inventory()[0].problem


def test_local_undo_rejects_reused_missing_managed_path(setup):
    app, dirs, ids, src = setup
    target = package(dirs[0] / "report")
    app.uninstall(app.inventory(), ids)
    local_event = app.history()[0]
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    target.rename(src.parent / "moved")
    with pytest.raises(LibraryError):
        app.restore(local_event["id"])
    assert not target.exists() and len(app.history()) == 2


def test_identical_reinstall_cannot_be_deleted_by_stale_undo(setup):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
        first = app.history()[0]["id"]
        app.uninstall(app.inventory(), [], remove=True)
        app.install(cat.rows, ids[:1])
    with pytest.raises(LibraryError):
        app.restore(first)
    assert (dirs[0] / "report").is_dir() and len(app.history()) == 3
    # Once both later actions have been reversed, the first install can be undone.
    app.restore(3)
    app.restore(2)
    app.restore(first)
    assert not app.inventory() and not list(dirs[0].iterdir())


@pytest.mark.parametrize("cancel_id, inactive", [(1, {1, 2}), (3, {1, 3})])
def test_undo_chain_allows_reversing_a_restored_change(setup, cancel_id, inactive):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    app.restore(1)
    with pytest.raises(LibraryError, match="已经撤销"):
        app.restore(1)
    app.restore(2)
    assert effective_undos(reversed(app.history())) == {2}
    assert (dirs[0] / "report").is_dir()
    app.restore(cancel_id)
    assert effective_undos(app.history()) == inactive
    assert not app.inventory() and not list(dirs[0].iterdir())
    app.restore(4)
    assert effective_undos(app.history()) == {2, 4}
    assert (dirs[0] / "report").is_dir()


def test_same_name_and_builtin(tmp_path):
    home = tmp_path / "home"
    package(home / ".codex/skills/a")
    package(home / ".agents/skills/b")
    package(home / ".codex/skills/.system/one")
    package(home / ".codex/plugins/cache/p/1/skills/two")
    app = Library(tmp_path / "data", home)
    rows = app.inventory()
    assert len(rows) == len({r.key for r in rows}) == 4
    assert sum(r.readonly for r in rows) == 2
    for r in rows:
        if r.readonly:
            with pytest.raises(LibraryError):
                app.uninstall([r], [], remove=True)
            with pytest.raises(LibraryError):
                app.configure(next(iter(r.targets)), active=True, readonly=False)
    assert not app.history()


def test_batch_zip_install_and_missing_target_repair(setup, tmp_path):
    app, dirs, ids, src = setup
    archive = tmp_path / "bundle.zip"
    with ZipFile(archive, "w") as f:
        for name in ["a", "b"]:
            f.writestr(f"repo/{name}/SKILL.md", f"---\nname: {name}\n---\nbody")
            f.writestr(f"repo/{name}/scripts/main.js", "example")
    with Catalog(archive) as cat:
        app.install(cat.rows, ids[:1])
    assert len(app.inventory()) == 2
    assert (dirs[0] / "a/scripts/main.js").read_text() == "example"
    (dirs[0] / "a").rename(tmp_path / "displaced")
    rows = app.inventory()
    assert rows[0].problem == "已缺失"
    app.sync(rows, ids)
    assert all(not r.problem for r in app.inventory())
    app.uninstall(app.inventory(), ids)
    assert all(row.managed and not row.targets for row in app.inventory())


@pytest.mark.parametrize("path", ["../escape", "C:/outside", "/abs", "a\\b", "x:stream", "PRN.txt"])
def test_zip_rejects_dangerous_paths(tmp_path, path):
    with ZipFile(tmp_path / "a.zip", "w") as archive:
        archive.writestr(path, b"fail")
    with pytest.raises(LibraryError):
        Catalog(tmp_path / "a.zip", tmp_path)
    assert not (tmp_path / "escape").exists()


def test_zip_link_and_case_collisions(tmp_path):
    z = tmp_path / "a.zip"
    link = ZipInfo("x")
    link.external_attr = 0o120777 << 16
    with ZipFile(z, "w") as archive:
        archive.writestr(link, "target")
    with pytest.raises(LibraryError):
        Catalog(z, tmp_path)
    with ZipFile(z, "w") as archive:
        archive.writestr("name/x", "1")
        archive.writestr("NAME/x", "2")
    with pytest.raises(LibraryError):
        Catalog(z, tmp_path)


@pytest.mark.parametrize("path", ["repo/Demo", "Repo/demo", "repo"])
def test_zip_rejects_alias_or_file_in_place_of_parent(tmp_path, path):
    z = tmp_path / "bundle.zip"
    with ZipFile(z, "w") as archive:
        archive.writestr("repo/demo/SKILL.md", "---\nname: demo\n---\n")
        archive.writestr(path if path == "repo" else path + "/scripts/test.py", "pass")
    with pytest.raises(LibraryError):
        Catalog(z, tmp_path)
    assert not list(tmp_path.glob("sm-source-*"))


@pytest.mark.parametrize("raw_name", [b"pkg/a\\b", b"pkg/a\x00b"])
def test_zip_rejects_names_rewritten_by_zipfile(tmp_path, raw_name):
    archive = tmp_path / "bundle.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("pkg/SKILL.md", "---\nname: pkg\n---\n")
        z.writestr("pkg/a-b", "example")
    # ZipFile.writestr would normalize the original names before writing the ZIP.
    archive.write_bytes(archive.read_bytes().replace(b"pkg/a-b", raw_name))
    with pytest.raises(LibraryError):
        Catalog(archive, tmp_path)
    assert not list(tmp_path.glob("sm-source-*"))


@pytest.mark.parametrize("name", ["CON .txt", "CONIN$", "conout$", "LPT².txt", "Com¹"])
def test_windows_reserved_components(name):
    with pytest.raises(LibraryError):
        component(name)


def test_dangling_junction_is_a_link(tmp_path, monkeypatch):
    path = tmp_path / "missing"
    info = SimpleNamespace(
        st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    assert not path.exists()
    monkeypatch.setattr(Path, "lstat", lambda self: info)
    assert linked(path)


@pytest.mark.parametrize("redirect", ["objects", "folder", "db"])
def test_redirected_storage_rejected_before_writes(setup, monkeypatch, redirect):
    app, dirs, ids, src = setup
    alias = getattr(app, redirect)
    with Catalog(src) as cat, monkeypatch.context() as m:
        m.setattr(storage, "linked", lambda path: path == alias or linked(path))
        with pytest.raises(LibraryError, match="重定向"):
            app.install(cat.rows, ids)
        with pytest.raises(LibraryError, match="重定向"):
            app.organize("临时")
    assert not list(app.objects.iterdir()) and not any(list(d.iterdir()) for d in dirs)
    assert not app.history() and not Library(app.folder).state["categories"]


def test_folder_scan_skips_staged_and_displaced_backups(setup):
    app, dirs, _, _ = setup
    package(dirs[0] / ".sm-old-temporary", name="old")
    package(dirs[0] / ".sm-new-temporary", name="new")
    package(dirs[0] / "report")
    with Catalog(dirs[0], app.folder) as cat:
        assert [row.package.name for row in cat.rows] == ["report"]


def test_stale_preview_and_optimistic_lock(setup):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        package(src, version="2")
        with pytest.raises(LibraryError):
            app.install(cat.rows, ids)
    other = Library(app.folder)
    app.install(Catalog(src).rows, ids)
    with pytest.raises(LibraryError):
        other.organize("过时")
    assert len(other.inventory()) == 1


def test_warehouse_only_plan_rechecks_snapshot_before_commit(setup):
    app, _, _, src = setup
    draft = Draft(app)
    with Catalog(src) as cat:
        draft.install(cat.rows, [])
        code = cat.rows[0].package.digest
    (app.object(code) / "image.bin").write_bytes(b"modified")
    with pytest.raises(LibraryError):
        app.commit(*draft.pending)
    assert not app.inventory() and not app.history()
    with Catalog(src) as cat, pytest.raises(LibraryError):
        app.install(cat.rows, [])
    assert (app.object(code) / "image.bin").read_bytes() == b"modified"


def test_concurrent_previews_reuse_only_a_valid_snapshot(setup, monkeypatch):
    app, _, _, src = setup
    other = Library(app.folder)
    code = digest(src)
    both_staged = Barrier(2, timeout=15)
    copy = storage.copy_package

    def parallel_copy(*args, **kwargs):
        copy(*args, **kwargs)
        both_staged.wait()

    monkeypatch.setattr(storage, "copy_package", parallel_copy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(lib.preserve, src, code) for lib in [app, other]]
        for future in futures:
            future.result()
    assert digest(app.object(code)) == code and list(app.objects.iterdir()) == [app.object(code)]
    assert not app.history()


def test_concurrent_labels_do_not_overwrite_categories(setup):
    app, _, _, _ = setup
    other = Library(app.folder)
    ready = Barrier(2, timeout=15)

    def organize(lib, category):
        ready.wait()
        try:
            lib.organize(category)
        except LibraryError:
            return ""
        return category

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = list(pool.map(organize, [app, other], ["办公", "自动化"]))
    saved = Library(app.folder).state["categories"]
    assert writes.count("") == 1 and saved == [v for v in writes if v]


def test_same_instance_interleaved_install_cannot_erase_newer_metadata(setup, monkeypatch):
    app, dirs, ids, src = setup
    preserve = app.preserve

    def interleave(*args, **kwargs):
        preserve(*args, **kwargs)
        app.organize("新分类")

    monkeypatch.setattr(app, "preserve", interleave)
    with Catalog(src) as cat, pytest.raises(LibraryError, match="刷新"):
        app.install(cat.rows, ids)
    actual = Library(app.folder)
    assert actual.state["categories"] == ["新分类"] and not actual.history()
    assert not any(list(d.iterdir()) for d in dirs)


def test_external_change_during_original_rename_is_preserved(setup, monkeypatch):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    target = dirs[0] / "report"
    original = Path.rename

    def edit_during_swap(self, other):
        if self == target and other.name.startswith(".sm-old-"):
            (self / "image.bin").write_bytes(b"external edit")
        return original(self, other)

    monkeypatch.setattr(Path, "rename", edit_during_swap)
    with pytest.raises(LibraryError):
        app.uninstall(app.inventory(), ids)
    assert (target / "image.bin").read_bytes() == b"external edit"
    assert list(dirs[0].iterdir()) == [target] and len(app.history()) == 1


@pytest.mark.parametrize("action", ["install", "sync"])
def test_interrupted_distribution_has_no_partial_files_or_registration(setup, monkeypatch, action):
    app, dirs, ids, src = setup
    original = Path.rename
    published = []

    def fail_second_publish(self, target):
        if self.name.startswith(".sm-new-"):
            if published:
                raise OSError("second destination unavailable")
            published.append(target)
        return original(self, target)

    monkeypatch.setattr(Path, "rename", fail_second_publish)
    with Catalog(src) as cat:
        if action == "sync":
            app.install(cat.rows, [])
        state, history = app.state, app.history()
        with pytest.raises(OSError, match="second destination"):
            if action == "install":
                app.install(cat.rows, ids)
            else:
                app.sync(app.inventory(), ids)
    restored = Library(app.folder)
    assert len(published) == 1 and not any(list(d.iterdir()) for d in dirs)
    assert restored.state == state and restored.history() == history


def test_rollback_on_publish_failure(setup, monkeypatch):
    app, dirs, ids, src = setup
    app.install(Catalog(src).rows, ids)
    (row,) = app.inventory()
    package(src, version="2")
    offers, _ = app.check([row])
    original = Path.rename
    blocked = []

    def fail(self, target):
        if self.name.startswith(".sm-new-") and target.parent == dirs[1]:
            raise OSError("simulated busy directory")
        if self.name.startswith(".sm-old-"):
            with closing(sqlite3.connect(app.db, timeout=0)) as probe:
                try:
                    probe.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    blocked.append("locked" in str(exc))
                else:
                    blocked.append(False)
        return original(self, target)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(OSError):
        app.update([(row, offers[row.key])])
    assert all(len(list(d.iterdir())) == 1 for d in dirs)
    assert app.inventory()[0].pkg.version == "1.0" and not app.inventory()[0].problem
    assert len(app.history()) == 1
    assert blocked and all(blocked)


def test_github_tree_source(monkeypatch, tmp_path):
    archive = tmp_path / "repo.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("skills-main/skills/a/SKILL.md", "---\nname: a\n---\ntest")
        z.writestr("skills-main/skills/b/SKILL.md", "---\nname: b\n---\ntest")

    def download(url, timeout):
        assert url == "https://codeload.github.com/example/skills/zip/main"
        return archive.open("rb")

    monkeypatch.setattr(sources.urllib.request, "urlopen", download)
    with Catalog("https://github.com/example/skills/tree/main/skills/a", tmp_path) as cat:
        assert [r.package.name for r in cat.rows] == ["a"]
    for url in ["file:///repo", "https://secret@host/repo", "http://host/repo"]:
        with pytest.raises(LibraryError):
            Catalog(url, tmp_path)


def test_reset_copy_reversible_and_unchanged_upstream(setup):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.install(cat.rows, ids[:1])
    local = package(dirs[0] / "report", version="local")
    (row,) = app.inventory()
    seen = app.local_candidate(row, ids[0])
    app.reset_copy(row, ids[0], seen)
    assert not app.inventory()[0].problem
    app.restore(app.history()[0]["id"])
    assert "local" in (local / "SKILL.md").read_text(encoding="utf8")
    app.update([(row, seen)], local=ids[0])
    assert app.check(app.inventory()) == ({}, [])
    package(src, version="2")
    assert row.key in app.check(app.inventory())[0]


def test_disable_and_read_only_block_writes(setup):
    app, dirs, ids, src = setup
    with Catalog(src) as cat:
        app.configure(ids[0], active=False, readonly=False)
        with pytest.raises(LibraryError):
            app.install(cat.rows, ids)
        app.configure(ids[0], active=True, readonly=True)
        with pytest.raises(LibraryError):
            app.install(cat.rows, ids)
    assert not any(list(d.iterdir()) for d in dirs)
    assert not app.inventory()


def test_batch_updates_and_rollback_verifies_backup(setup):
    app, dirs, ids, src = setup
    second = package(src.parent / "other", name="abc")
    (second / "empty").mkdir()
    with Catalog(src) as left, Catalog(second) as right:
        app.install(left.rows + right.rows, ids)
    assert all((d / "abc/empty").is_dir() for d in dirs)
    old = app.inventory()
    package(src, version="2")
    package(second, name="abc", version="3")
    offers, errors = app.check(old)
    assert not errors
    app.update([(r, offers[r.key]) for r in old])
    assert [r.pkg.version for r in app.inventory()] == ["3", "2"]
    (old[0].folder / "image.bin").write_bytes(b"bad")
    with pytest.raises(LibraryError):
        app.restore(app.history()[0]["id"])
    assert [r.pkg.version for r in app.inventory()] == ["3", "2"]


def test_git_remote_is_noninteractive_and_read_as_archive(tmp_path, monkeypatch):
    calls = []

    def simulate(command, **kwargs):
        calls.append(command)
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        if "archive" in command:
            with ZipFile(command[command.index("-o") + 1], "w") as z:
                z.writestr("skills/a/SKILL.md", "---\nname: a\n---\nreport")
        return sources.subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(sources.shutil, "which", lambda cmd: "git")
    monkeypatch.setattr(sources.subprocess, "run", simulate)
    with Catalog("https://git.example.org/project.git", tmp_path) as c:
        assert c.rows[0].subdir == "skills/a"
    assert len(calls) == 2 and "--no-checkout" in calls[0]
