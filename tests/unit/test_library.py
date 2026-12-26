"""Offline full-package acceptance tests. All roots are disposable."""

from __future__ import annotations

from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest

from skill_manager.library import sources
from skill_manager.library.manager import Library, preview
from skill_manager.library.packages import LibraryError
from skill_manager.library.sources import Catalog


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


def test_rollback_on_publish_failure(setup, monkeypatch):
    app, dirs, ids, src = setup
    app.install(Catalog(src).rows, ids)
    (row,) = app.inventory()
    package(src, version="2")
    offers, _ = app.check([row])
    original = Path.rename

    def fail(self, target):
        if self.name.startswith(".sm-new-") and target.parent == dirs[1]:
            raise OSError("simulated busy directory")
        return original(self, target)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(OSError):
        app.update([(row, offers[row.key])])
    assert all(len(list(d.iterdir())) == 1 for d in dirs)
    assert app.inventory()[0].pkg.version == "1.0" and not app.inventory()[0].problem
    assert len(app.history()) == 1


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
