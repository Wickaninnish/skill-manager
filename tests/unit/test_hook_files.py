"""Local hook configuration transactions with disposable projects and runtimes."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from skill_manager.library import improvements as hooks
from skill_manager.library.learning import Learning
from skill_manager.library.packages import LibraryError, linked


@pytest.fixture
def store(tmp_path, monkeypatch):
    home, project, data = (tmp_path / n for n in ("home", "my project", "data"))
    for folder in (home, project, data):
        folder.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    return Learning(data, project)


@pytest.mark.parametrize("frozen", [False, True])
@pytest.mark.parametrize("usage", [False, True])
def test_missing_runner_can_remove_only_exact_old_configuration(
    store, tmp_path, monkeypatch, frozen, usage
):
    program = tmp_path / "program files"
    program.mkdir()
    if frozen:
        exe = program / "SkillManager.exe"
        runner = program / "SkillManagerHook" / "SkillManagerHook.exe"
        runner.parent.mkdir()
    else:
        exe = program / "pythonw.exe"
        (program / "python.exe").touch()
        runner = program / "context_hook.py"
        monkeypatch.setattr(hooks, "context_hook", SimpleNamespace(__file__=str(runner)))
    exe.touch()
    runner.touch()
    monkeypatch.setattr(hooks, "sys", SimpleNamespace(executable=str(exe), frozen=frozen))
    config = hooks.hook_config(store, usage)
    command = json.loads(config)["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert str(runner) in command and (frozen or ("python.exe" in command and " -I " in command))
    target = hooks.hook_target(store)
    hooks.change_hook(store, config)
    runner.rename(program / "old-runner")
    assert hooks.hook_config(store, usage) == config
    with pytest.raises(LibraryError, match="提示程序"):
        hooks.validate_hook_runtime(store)
    with pytest.raises(LibraryError):
        hooks.change_hook(store, hooks.hook_config(store, not usage), remove=True)
    assert target.read_bytes() == config.encode()
    hooks.change_hook(store, config, remove=True)
    with pytest.raises(LibraryError, match="提示程序"):
        hooks.change_hook(store, config)
    assert not target.exists()


@pytest.mark.parametrize("existing", [False, True])
def test_failed_flush_leaves_no_partial_file_or_unowned_changes(store, monkeypatch, existing):
    path = hooks.hook_target(store)
    config = hooks.hook_config(store)
    if existing:
        path.parent.mkdir()

    def fail(_):
        assert not path.exists()
        raise OSError("simulated disk failure")

    with monkeypatch.context() as m:
        m.setattr(hooks.os, "fsync", fail)
        with pytest.raises(OSError, match="simulated disk failure"):
            hooks.change_hook(store, config)
    assert path.parent.exists() == existing
    assert not list(path.parent.glob("*"))
    hooks.change_hook(store, config)
    assert path.read_bytes() == config.encode()


def test_existing_configuration_wins_even_during_publication(store, monkeypatch):
    path = hooks.hook_target(store)
    publish = hooks._publish

    def concurrent_save(source, target):
        assert target == path and not target.exists()
        target.write_bytes(b"user settings")
        publish(source, target)

    monkeypatch.setattr(hooks, "_publish", concurrent_save)
    with pytest.raises(FileExistsError):
        hooks.change_hook(store, hooks.hook_config(store))
    assert path.read_bytes() == b"user settings" and list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("replace", [False, True])
def test_edit_during_removal_restores_the_user_file(store, monkeypatch, replace):
    path = hooks.hook_target(store)
    config = hooks.hook_config(store)
    hooks.change_hook(store, config)
    rename = Path.rename

    def edit_while_removing(self, target):
        if self == path:
            if replace:
                rename(path, store.project / "previous")
            path.write_bytes(b"updated by user")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", edit_while_removing)
    with pytest.raises(LibraryError, match="变化"):
        hooks.change_hook(store, config, remove=True)
    assert path.read_bytes() == b"updated by user" and list(path.parent.iterdir()) == [path]


def test_removal_conflict_keeps_both_versions_and_reports_backup(store, monkeypatch):
    path = hooks.hook_target(store)
    config = hooks.hook_config(store)
    hooks.change_hook(store, config)
    rename = Path.rename

    def concurrent_save(self, target):
        result = rename(self, target)
        if self == path:
            path.write_bytes(b"new version")
        return result

    monkeypatch.setattr(Path, "rename", concurrent_save)
    with pytest.raises(LibraryError, match="保留的原件") as exc:
        hooks.change_hook(store, config, remove=True)
    (backup,) = path.parent.glob(".sm-hooks-*")
    assert str(backup) in str(exc.value) and backup.read_bytes() == config.encode()
    assert path.read_bytes() == b"new version"


def test_failed_removal_rolls_back_whole_file(store, monkeypatch):
    path = hooks.hook_target(store)
    config = hooks.hook_config(store)
    hooks.change_hook(store, config)
    unlink = Path.unlink

    def fail_once(self, *args, **kwargs):
        monkeypatch.setattr(Path, "unlink", unlink)
        raise PermissionError("file busy")

    monkeypatch.setattr(Path, "unlink", fail_once)
    with pytest.raises(PermissionError, match="file busy"):
        hooks.change_hook(store, config, remove=True)
    assert path.read_bytes() == config.encode() and list(path.parent.iterdir()) == [path]


def test_scope_mismatch_and_global_configuration_are_never_written(store, monkeypatch):
    path = hooks.hook_target(store)
    with monkeypatch.context() as m:
        m.setenv("CODEX_HOME", str(path.parent))
        with pytest.raises(LibraryError):
            hooks.change_hook(store, hooks.hook_config(store))
    store.scope += "-other"
    with pytest.raises(LibraryError):
        hooks.change_hook(store, hooks.hook_config(store))
    assert not path.parent.exists()


def test_redirect_before_publication_aborts_without_install(store, monkeypatch):
    target = hooks.hook_target(store)
    redirected = False

    def change_after_write(_):
        nonlocal redirected
        redirected = True

    monkeypatch.setattr(hooks.os, "fsync", change_after_write)
    monkeypatch.setattr(hooks, "linked", lambda p: (redirected and p == target.parent) or linked(p))
    with pytest.raises(LibraryError, match="重定向"):
        hooks.change_hook(store, hooks.hook_config(store))
    assert not target.exists()


def test_missing_database_during_publish_does_not_install_broken_hook(store, monkeypatch):
    path = hooks.hook_target(store)
    config = hooks.hook_config(store)

    def move_database(_):
        store.path.rename(store.path.with_name("displaced.db"))

    monkeypatch.setattr(hooks.os, "fsync", move_database)
    with pytest.raises(LibraryError, match="数据库"):
        hooks.change_hook(store, config)
    assert not path.parent.exists()


def test_missing_console_python_refuses_install_but_still_renders_preview(
    store, tmp_path, monkeypatch
):
    executable = tmp_path / "pythonw.exe"
    executable.touch()
    monkeypatch.setattr(hooks, "sys", SimpleNamespace(executable=str(executable), frozen=False))
    config = hooks.hook_config(store)
    assert "python.exe" in config
    with pytest.raises(LibraryError, match="python.exe"):
        hooks.change_hook(store, config)
    assert not hooks.hook_target(store).exists()
