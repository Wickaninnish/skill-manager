"""Local hook configuration transactions with disposable projects and runtimes."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from skill_manager.library import improvements as hooks
from skill_manager.library.learning import Learning
from skill_manager.library.packages import LibraryError, linked


@pytest.fixture
def store(hook_workspace, monkeypatch):
    home, project, data = (hook_workspace / n for n in ("home", "my project", "data"))
    for folder in (home, project, data):
        folder.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    return Learning(data, project)


@pytest.mark.skipif(os.name != "nt", reason="Codex runs Windows command hooks in PowerShell")
@pytest.mark.parametrize("usage", [False, True])
@pytest.mark.parametrize(
    ("folder", "operator"), [("工具 目录", False), ("工具 目录", True), ("工具", False)]
)
def test_windows_hook_replaces_only_an_exact_legacy_config_after_removal(
    store, hook_workspace, monkeypatch, usage, folder, operator
):
    install = hook_workspace / folder
    runner = install / "SkillManagerHook" / "SkillManagerHook.exe"
    runner.parent.mkdir(parents=True)
    runner.touch()
    monkeypatch.setattr(
        hooks, "sys", SimpleNamespace(frozen=True, executable=str(install / "app.exe"))
    )
    command = subprocess.list2cmdline([str(runner), str(store.path), store.scope])
    handler = {"type": "command", "command": ("& " if operator else "") + command, "timeout": 2}
    groups = {"UserPromptSubmit": [{"hooks": [handler]}]}
    if usage:
        groups["PostModelRequest"] = [{"hooks": [{**handler, "async": True}]}]
    legacy = json.dumps({"hooks": groups}, ensure_ascii=False, indent=2)
    target = hooks.hook_target(store)
    target.parent.mkdir()
    target.write_bytes(legacy.encode())
    current = hooks.hook_config(store, usage, match_existing=False)
    assert current != legacy and target.read_bytes() == legacy.encode()
    assert hooks.hook_config(store, usage) == legacy
    hooks.change_hook(store, legacy, remove=True)
    replacement = hooks.hook_config(store, usage)
    assert current == replacement
    for group in json.loads(replacement)["hooks"].values():
        item = group[0]["hooks"][0]
        assert item["command"] == ("& " if command.startswith('"') else "") + command
        assert item["timeout"] == 8
    with pytest.raises(LibraryError):
        hooks.change_hook(store, legacy)
    hooks.change_hook(store, replacement)
    assert target.read_bytes() == replacement.encode()
    hooks.change_hook(store, replacement, remove=True)
    edits = [
        legacy + "\n",
        legacy.replace('"timeout": 2', '"timeout": 3'),
        legacy.replace('"timeout": 2', '"timeout": 5'),
    ]
    if not operator and command.startswith('"'):
        edits.append(legacy.replace('"timeout": 2', '"timeout": 8'))
    if usage:
        edits.append(legacy.replace('"timeout": 2', '"timeout": 8', 1))
    for custom in edits:
        target.write_bytes(custom.encode())
        assert hooks.hook_config(store, usage) == replacement
        for attempt in (custom, legacy, replacement):
            with pytest.raises(LibraryError):
                hooks.change_hook(store, attempt, remove=True)
        assert target.read_bytes() == custom.encode()


def test_hook_startup_budget_is_platform_specific_and_preserves_opt_in(store):
    expected = 8 if os.name == "nt" else 2
    for usage in (False, True):
        groups = json.loads(hooks.hook_config(store, usage))["hooks"]
        assert set(groups) == (
            {"UserPromptSubmit", "PostModelRequest"} if usage else {"UserPromptSubmit"}
        )
        for event, group in groups.items():
            item = group[0]["hooks"][0]
            assert item["timeout"] == expected
            assert item.get("async", False) == (event == "PostModelRequest")
            if os.name != "nt":
                assert not item["command"].startswith("& ")
    assert not hooks.hook_target(store).exists()


def test_hook_rejects_shell_operators_and_powershell_smart_quotes(store, monkeypatch):
    for character in ["&", "$", ";", "'", chr(96), "(", "!", "“", "”", "’", "\n"]:
        binary = store.project / f"tool {character} test" / "app.exe"
        monkeypatch.setattr(hooks, "sys", SimpleNamespace(frozen=True, executable=str(binary)))
        with pytest.raises(LibraryError, match="特殊字符"):
            hooks.hook_config(store)
    assert not hooks.hook_target(store).exists()


def test_hook_self_check_can_use_special_temp_path_without_publishing_a_shell_command(
    store, hook_workspace, monkeypatch
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from skill_manager.desktop.app import application, check_evolution

    scratch = hook_workspace / "临时 & (自检) $sample"
    scratch.mkdir()
    assert check_evolution(scratch, application())
    assert not list(hook_workspace.rglob("hooks.json"))
    with pytest.raises(LibraryError, match="特殊字符"):
        hooks.hook_config(Learning(scratch / "learning-library", scratch / "example project"))


@pytest.mark.parametrize("frozen", [False, True])
@pytest.mark.parametrize("usage", [False, True])
def test_missing_runner_can_remove_only_exact_old_configuration(
    store, hook_workspace, monkeypatch, frozen, usage
):
    program = hook_workspace / "program files"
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
    store, hook_workspace, monkeypatch
):
    executable = hook_workspace / "pythonw.exe"
    executable.touch()
    monkeypatch.setattr(hooks, "sys", SimpleNamespace(executable=str(executable), frozen=False))
    config = hooks.hook_config(store)
    assert "python.exe" in config
    with pytest.raises(LibraryError, match="python.exe"):
        hooks.change_hook(store, config)
    assert not hooks.hook_target(store).exists()
