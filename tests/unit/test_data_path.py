"""Exercise a merged MSIX directory without touching Windows' real user data."""

import json
from pathlib import Path

import pytest

from skill_manager.library import data_path, improvements
from skill_manager.library.learning import Learning
from skill_manager.library.packages import LibraryError
from skill_manager.library.projects import Journal


@pytest.fixture
def overlay(hook_workspace, monkeypatch):
    local = hook_workspace / "Local"
    family = "Test.Host_abcdefghij123"
    cache = local / "Packages" / family / "LocalCache" / "Local"
    relative = Path("Skill Manager", "library", "learning.db")
    logical, physical = local / relative, cache / relative
    project = hook_workspace / "project"
    for folder in (logical.parent, physical.parent, project):
        folder.mkdir(parents=True)
    store = Learning(physical.parent, project)
    store.enable(True)
    Journal(logical.parent, project)

    # OS virtualization is per-file. A directory resolve still returns the original folder.
    original, stat = Path.resolve, Path.stat
    identity = physical.stat()

    def resolve(path, *args, **kwargs):
        return physical if path == logical else original(path, *args, **kwargs)

    def overlay_stat(path, *args, **kwargs):
        return identity if path == logical else stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(Path, "stat", overlay_stat)
    monkeypatch.setattr(data_path, "_package_location", lambda: (local, family))
    return logical, physical, project


def test_existing_learning_db_opens_without_switching_the_library(overlay):
    logical, physical, project = overlay
    original = (logical.parent / "governance.db").read_bytes()
    store = Learning(logical.parent, project)
    assert store.path == logical and store.settings()["automatic"]
    with store.db() as db:
        assert Path(db.execute("PRAGMA database_list").fetchone()["file"]) == physical
    store.enable(False)
    assert not Learning(physical.parent, project).settings()["automatic"]
    assert (logical.parent / "governance.db").read_bytes() == original
    assert not (physical.parent / "governance.db").exists()


def test_mapping_rechecked_each_time_and_must_identify_same_file(overlay):
    logical, physical, project = overlay
    store = Learning(logical.parent, project)
    physical.rename(physical.parent / "previous.db")
    physical.write_bytes(b"different file")
    with pytest.raises(LibraryError, match="重定向"):
        store.enable(False)
    assert physical.read_bytes() == b"different file"


@pytest.mark.parametrize("wrong", ["none", "package", "root", "folder", "file", "cache"])
def test_rejects_unknown_package_or_redirected_component(overlay, monkeypatch, wrong):
    logical, physical, project = overlay
    local, family = data_path._package_location()
    contexts = {"none": None, "package": (local, "Other_Host"), "root": (local.parent, family)}
    if wrong in contexts:
        monkeypatch.setattr(data_path, "_package_location", lambda: contexts[wrong])
    else:
        link = {"folder": logical.parent, "file": logical, "cache": physical.parents[3]}[wrong]
        monkeypatch.setattr(data_path, "linked", lambda candidate: candidate == link)
    with pytest.raises(LibraryError, match="重定向"):
        Learning(logical.parent, project)


def test_custom_data_dir_never_gets_msix_exception(overlay, monkeypatch):
    logical, physical, project = overlay
    custom = project / "learning.db"
    resolve = Path.resolve
    monkeypatch.setattr(
        Path, "resolve", lambda p, *a, **kw: physical if p == custom else resolve(p, *a, **kw)
    )
    stat = Path.stat
    monkeypatch.setattr(
        Path, "stat", lambda p, *a, **kw: stat(logical if p == custom else p, *a, **kw)
    )
    with pytest.raises(LibraryError, match="重定向"):
        Learning(project, project)


@pytest.mark.parametrize("usage", [False, True])
def test_hook_reuses_verified_file_and_old_logical_config_is_removable(overlay, usage):
    logical, physical, project = overlay
    store = Learning(logical.parent, project)
    config = improvements.hook_config(store, usage)
    command = json.loads(config)["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert str(physical) in command
    path = improvements.hook_target(store)
    improvements.change_hook(store, config)
    assert path.read_bytes() == config.encode()
    improvements.change_hook(store, config, remove=True)
    old = json.loads(config)
    for group in old["hooks"].values():
        handler = group[0]["hooks"][0]
        handler["command"] = handler["command"].replace(str(physical), str(logical))
        handler["timeout"] = 2
    legacy = json.dumps(old, ensure_ascii=False, indent=2)
    path.write_bytes(legacy.encode())
    assert improvements.hook_config(store, usage) == legacy
    improvements.change_hook(store, legacy, remove=True)
    assert not path.exists() and improvements.hook_config(store, usage) == config


def test_plain_database_does_not_require_package_identity(tmp_path, monkeypatch):
    def unexpected():
        pytest.fail("non-virtualized paths do not need a Windows package")

    monkeypatch.setattr(data_path, "_package_location", unexpected)
    store = Learning(tmp_path, tmp_path)
    assert not store.settings()["automatic"]


def test_evolution_displays_original_tasks_under_merged_directory(overlay, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QThreadPool

    from skill_manager.desktop import window
    from skill_manager.desktop.app import application
    from skill_manager.library.availability import Snapshot
    from skill_manager.library.experience import Task
    from skill_manager.library.manager import Library

    logical, physical, project = overlay
    original = Learning(physical.parent, project)
    original.enable(False)
    task = Task("session", "turn", 1700000000, "记录验收结果", "completed")
    original.ingest([task], {}, {}, original.settings(), "")
    app = application()
    monkeypatch.setattr(window, "notice", lambda *args: pytest.fail(str(args[1:])))
    win = window.Window(Library(logical.parent), project.parent, False)
    try:
        win.use_project(project, Snapshot({}, "", project=project))
        win.evolution()
        assert win.toolname == "能力进化"
        assert [item.key for item in win.tool.tasks] == [task.key]
        assert win.lib.folder == logical.parent and not win.learner.job
    finally:
        win.close()
        assert QThreadPool.globalInstance().waitForDone(8000)
        app.processEvents()
