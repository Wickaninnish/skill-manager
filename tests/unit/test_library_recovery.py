"""Crash real child processes only inside disposable, isolated platform roots."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skill_manager.library import storage
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, digest
from skill_manager.library.paths import io_path
from skill_manager.library.sources import Catalog

CHILD = """
import os, sys
from pathlib import Path
from skill_manager.library import storage
from skill_manager.library.manager import Library
from skill_manager.library.sources import Catalog

mode = sys.argv[1]
base = Path.cwd()
app = Library(base / "store")
rename = Path.rename
copy = storage.copy_package
cleanup = storage.shutil.rmtree

def stop_at_rename(self, other):
    moved = rename(self, other)
    if mode == "old" and other.name.startswith(".sm-old-"):
        os._exit(87)
    if mode in ("new", "install", "one") and self.name.startswith(".sm-new-"):
        os._exit(87)
    return moved

def stop_at_stage(src, dst, *args, **kwargs):
    copy(src, dst, *args, **kwargs)
    if mode == "stage" and dst.name.startswith(".sm-new-"):
        os._exit(87)

def stop_before_cleanup(path, *args, **kwargs):
    if mode == "committed" and Path(path).name.startswith(".sm-old-"):
        os._exit(87)
    return cleanup(path, *args, **kwargs)

Path.rename = stop_at_rename
storage.copy_package = stop_at_stage
storage.shutil.rmtree = stop_before_cleanup
if mode in ("install", "one"):
    with Catalog(base / "source", base) as catalog:
        app.install(catalog.rows, list(app.roots))
else:
    (row,) = app.inventory()
    offers, errors = app.check([row])
    assert not errors
    app.update([(row, offers[row.key])])
"""


def skill(path, name="demo", version="1"):
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: '{version}'\n---\nbody", encoding="utf8"
    )
    (path / "asset.bin").write_bytes(b"\0\xff" + version.encode())
    return path


def install(app, source, roots):
    with Catalog(source, app.folder) as catalog:
        app.install(catalog.rows, roots)


def snapshot(roots):
    return {p: p.read_bytes() for root in roots for p in root.rglob("*") if p.is_file()}


def crash(tmp_path, mode):
    app = Library(tmp_path / "store")
    roots = [tmp_path / n for n in (["a"] if mode == "one" else ["a", "b"])]
    for root in roots:
        root.mkdir()
        app.register(root.name, root)
    source = skill(tmp_path / "source")
    if mode not in ("install", "one"):
        install(app, source, list(app.roots))
        skill(source, version="2")
    child = subprocess.run(
        [sys.executable, "-B", "-c", CHILD, mode],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert child.returncode == 87, child.stderr
    return app.folder, roots


@pytest.mark.parametrize("mode", ["stage", "old", "new", "install", "one", "committed"])
def test_restart_protects_the_entire_interrupted_operation_without_moving_files(tmp_path, mode):
    folder, roots = crash(tmp_path, mode)
    (note,) = io_path(folder).glob(".sm-pending-*.json")
    payload = note.read_bytes()
    entries = json.loads(payload)["files"]
    assert {Path(item["target"]) for item in entries} == {root / "demo" for root in roots}
    before = snapshot(roots)
    app = Library(folder)
    (row,) = app.inventory()
    assert len(app.recovery_warnings) == 1 and app.errors == app.recovery_warnings
    assert str(note) in app.errors[0] and all(str(root / "demo") in app.errors[0] for root in roots)
    assert len(app.history()) == (
        0 if mode in ("one", "install") else 2 if mode == "committed" else 1
    )
    for root in roots:
        for artifact in root.glob(".sm-*"):
            assert str(artifact) in app.errors[0]
            with pytest.raises(LibraryError):
                Catalog(artifact, tmp_path)
            with pytest.raises(LibraryError):
                Catalog(artifact / "SKILL.md", tmp_path)
    with pytest.raises(LibraryError, match="写入已暂停"):
        if mode == "old":
            app.sync([row], list(app.roots))
        else:
            app.uninstall([row], list(app.roots))
    assert snapshot(roots) == before and note.read_bytes() == payload
    # A verified note identifies the exact destinations. Other skills still work.
    install(app, skill(tmp_path / "other", name="other"), list(app.roots))
    assert note.read_bytes() == payload and all((p / "other").is_dir() for p in roots)


def test_verified_manual_recovery_releases_hold_only_after_artifacts_are_moved(tmp_path):
    folder, roots = crash(tmp_path, "old")
    app = Library(folder)
    (note,) = io_path(folder).glob(".sm-pending-*.json")
    vault = tmp_path / "verified"
    vault.mkdir()
    for entry in json.loads(note.read_bytes())["files"]:
        target, old = Path(entry["target"]), Path(entry["old_path"])
        if not target.exists():
            assert digest(old) == entry["old"]
            old.rename(target)
        assert digest(target) == entry["old"]
        new = Path(entry["new_path"])
        assert digest(new) == entry["new"]
        new.rename(vault / new.name)
    app.inventory()
    assert app.recovery_warnings
    note.rename(io_path(vault) / note.name)
    (row,) = app.inventory()
    assert not app.recovery_warnings and not row.problem
    offers, errors = app.check([row])
    assert not errors
    app.update([(row, offers[row.key])])
    assert app.inventory()[0].pkg.version == "2" and all((p / "demo").exists() for p in roots)
    assert not list(folder.glob(".sm-pending-*.json"))


def test_legacy_artifacts_hold_only_their_platform_and_are_never_imported(tmp_path):
    app = Library(tmp_path / "store")
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    ids = [app.register(p.name, p) for p in (a, b)]
    old = skill(a / (".SM-OLD-" + "f" * 32))
    new = skill(a / (".sm-new-" + "e" * 32))
    assert not app.inventory()
    assert str(old) in app.errors[0] and str(new) in app.errors[0]
    with pytest.raises(LibraryError):
        Catalog(a, tmp_path)
    with pytest.raises(LibraryError):
        app.register("old", old)
    src = skill(tmp_path / "source")
    with pytest.raises(LibraryError, match="暂停该平台"):
        install(app, src, ids)
    install(app, src, ids[1:])
    assert (b / "demo").is_dir() and old.is_dir() and new.is_dir()
    old.rename(tmp_path / "verified-old")
    new.rename(tmp_path / "verified-new")
    app.sync(app.inventory(), ids)
    assert not app.recovery_warnings and (a / "demo").is_dir()


def test_malformed_or_modified_note_refuses_writes_but_keeps_history_accessible(tmp_path):
    folder, roots = crash(tmp_path, "one")
    (note,) = io_path(folder).glob(".sm-pending-*.json")
    altered = note.read_bytes().replace(b"demo", b"other")
    note.write_bytes(altered)
    app = Library(folder)
    app.inventory()
    assert "损坏" in app.errors[0] and str(note) in app.errors[0] and not app.history()
    with pytest.raises(LibraryError, match="损坏"):
        install(app, skill(tmp_path / "independent", name="safe"), list(app.roots))
    assert note.read_bytes() == altered and not (roots[0] / "safe").exists()


def test_changed_record_during_staging_is_not_deleted_or_published(tmp_path, monkeypatch):
    app = Library(tmp_path / "store")
    platform = tmp_path / "root"
    platform.mkdir()
    rid = app.register("a", platform)
    copy = storage.copy_package

    def edit_record(src, dst, *args, **kwargs):
        copy(src, dst, *args, **kwargs)
        if dst.name.startswith(".sm-new-"):
            (record,) = io_path(app.folder).glob(".sm-pending-*.json")
            record.write_bytes(b"external change")

    monkeypatch.setattr(storage, "copy_package", edit_record)
    with pytest.raises(LibraryError, match="清单已变化"):
        install(app, skill(tmp_path / "source"), [rid])
    (record,) = io_path(app.folder).glob(".sm-pending-*.json")
    assert record.read_bytes() == b"external change" and not list(platform.iterdir())
    assert not app.history() and not app.inventory() and app.recovery_warnings


@pytest.mark.parametrize("failure", ["record", "copy", "swap"])
def test_handled_failure_leaves_no_stale_hold_or_partial_copy(tmp_path, monkeypatch, failure):
    app = Library(tmp_path / "store")
    roots = [tmp_path / "a", tmp_path / "b"]
    for root in roots:
        root.mkdir()
        app.register(root.name, root)
    source = skill(tmp_path / "source")
    install(app, source, list(app.roots))
    before = snapshot(roots)
    (row,) = app.inventory()
    skill(source, version="2")
    offers, _ = app.check([row])
    copy, rename = storage.copy_package, Path.rename

    def fail_sync(fd):
        raise OSError("simulated disk error")

    def fail_copy(src, dst, *args, **kwargs):
        if dst.name.startswith(".sm-new-"):
            dst.mkdir()
            (dst / "partial").write_bytes(b"unfinished")
            raise OSError("simulated copy error")
        copy(src, dst, *args, **kwargs)

    def fail_publish(self, target):
        if self.name.startswith(".sm-new-") and target.parent == roots[-1]:
            raise OSError("simulated rename error")
        return rename(self, target)

    with monkeypatch.context() as m:
        if failure == "record":
            m.setattr(storage.os, "fsync", fail_sync)
        elif failure == "copy":
            m.setattr(storage, "copy_package", fail_copy)
        else:
            m.setattr(Path, "rename", fail_publish)
        with pytest.raises(OSError, match="simulated"):
            app.update([(row, offers[row.key])])
    restored = Library(app.folder)
    assert not restored.inventory()[0].problem and not restored.recovery_warnings
    assert snapshot(roots) == before and len(restored.history()) == 1
