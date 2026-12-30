"""Native client discovery checks use temporary manifests without skill bodies."""

import errno
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skill_manager.library import client_probe as probe
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, metadata
from skill_manager.library.platforms import CLAUDE, OPEN, QODER


def create(root, leaf="query", name="query", text="secret body"):
    folder = root / leaf
    folder.mkdir(parents=True)
    file = folder / "SKILL.md"
    file.write_text(f"---\nname: {name}\ndescription: private work\n---\n{text}\n", encoding="utf8")
    (folder / "never-run.py").write_text("raise RuntimeError", encoding="utf8")
    return file


def layout(tmp_path, root=".qoder/skills", leaf="alt-1"):
    home = tmp_path / "h"
    project = tmp_path / "w"
    original = create(project / root, leaf)
    create(tmp_path / "other" / root, "foreign", "foreign")
    lib = Library(tmp_path / "s", home)
    lib.discover(home, project)
    lib.discover(home, tmp_path / "other")
    return lib, project, original


def binary(tmp_path, key):
    exe = tmp_path / (probe.COMMANDS[key] + (".exe" if os.name == "nt" else ""))
    with Path(sys.executable).open("rb") as interpreter:
        exe.write_bytes(interpreter.read(4))
    exe.chmod(0o700)
    return exe


@pytest.mark.parametrize("busy", [2, 99], ids=["released", "still-busy"])
@pytest.mark.parametrize("failure", ["success", "timeout", "client-error"])
def test_workspace_cleanup_retains_client_result(tmp_path, monkeypatch, busy, failure):
    lib, project, original = layout(tmp_path, ".opencode/skills", "query")
    before = original.read_bytes()
    exe = binary(tmp_path, OPEN)
    attempts, delays = [], []
    dispose = probe.tempfile.TemporaryDirectory.cleanup

    def cleanup(workspace):
        attempts.append(workspace)
        if len(attempts) <= busy:
            raise PermissionError(errno.EACCES, "directory in use")
        dispose(workspace)

    def run(exe, args, cwd, env, stdin=b""):
        if args == ["--version"]:
            return "1.19.6"
        if failure == "timeout":
            raise subprocess.TimeoutExpired("private-arguments", 35)
        if failure == "client-error":
            raise LibraryError("客户端退出码 3")
        return "[]"

    monkeypatch.setattr(probe, "_run", run)
    monkeypatch.setattr(probe.tempfile.TemporaryDirectory, "cleanup", cleanup)
    monkeypatch.setattr(probe.time, "sleep", delays.append)
    permanent = busy == 99
    try:
        if failure == "success" and not permanent:
            result = probe.check(lib, project, OPEN, exe)
            assert len(result.items) == 1 and not result.items[0].seen
        else:
            with pytest.raises(LibraryError) as error:
                probe.check(lib, project, OPEN, exe)
            message = str(error.value)
            assert ("读取超时" in message) == (failure == "timeout")
            assert ("客户端退出码 3" in message) == (failure == "client-error")
            assert "private-arguments" not in message
            assert ("无法清理" in message) == permanent
            if permanent:
                assert str(probe.clean_path(attempts[0].name)) in message
        assert 2 < len(attempts) <= 6 and len(delays) == len(attempts) - 1
        assert 0 < sum(delays) <= 2
        assert all(workspace is attempts[0] for workspace in attempts)
        assert Path(attempts[0].name).exists() == permanent
        assert original.read_bytes() == before and not lib.history()
    finally:
        if attempts:
            dispose(attempts[0])


@pytest.mark.parametrize("client", [OPEN, CLAUDE, QODER])
@pytest.mark.parametrize("wrapper", [b"#!/bin/sh\nexit 9\n", b"@echo off\r\n", b""])
def test_client_selector_skips_wrappers_even_with_correct_name_and_mode(
    tmp_path, monkeypatch, client, wrapper
):
    first, second = tmp_path / "scripts", tmp_path / "native"
    first.mkdir()
    second.mkdir()
    script = binary(first, client)
    script.chmod(0o700)
    script.write_bytes(wrapper)
    native = binary(second, client)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, [first, second])))
    monkeypatch.delenv("APPDATA", raising=False)
    assert probe.find_client(client) == native
    assert probe.executable(native, client) == native
    with pytest.raises(LibraryError, match="原生程序"):
        probe.executable(script, client)
    monkeypatch.setenv("PATH", str(first))
    assert probe.find_client(client) is None


def test_client_selector_checks_the_current_contents_of_a_linked_file(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    native = binary(tmp_path, QODER)
    link = folder / native.name
    if os.name == "nt":
        try:
            link.hardlink_to(native)
        except OSError:
            pytest.skip("test filesystem does not support hardlinks")
    else:
        link.symlink_to(native)
    monkeypatch.setenv("PATH", str(folder))
    assert probe.find_client(QODER) == link
    assert probe.executable(link, QODER) == link
    native.write_bytes(b"#!/bin/sh\nexit 0\n")
    assert probe.find_client(QODER) is None
    with pytest.raises(LibraryError):
        probe.executable(link, QODER)


@pytest.mark.parametrize("badge", ["[on]", "[off]", "[on] [locked by author]"])
def test_qoder_uses_actual_alias_location_and_only_synthetic_metadata(tmp_path, monkeypatch, badge):
    lib, project, original = layout(tmp_path)
    before = original.read_bytes()
    seen = []
    monkeypatch.setenv("SOME_AUTH_TOKEN", "not-for-the-client")

    def call(exe, args, cwd, env, stdin=b""):
        assert not {"SOME_AUTH_TOKEN", "API_KEY", "OPENAI_API_KEY"}.intersection(env)
        assert Path(env["HOME"]) != lib.home and cwd != project
        seen.append(cwd)
        if args == ["--version"]:
            return "1.2.7\n"
        assert args == ["skills", "list"]
        doc = cwd / ".qoder/skills/alt-1/SKILL.md"
        assert doc.is_file() and not (doc.parent / "never-run.py").exists()
        value = doc.read_text(encoding="utf8")
        assert all(s not in value for s in ("secret body", "private work", "foreign"))
        marker = metadata(doc.parent)[1]
        return f"Discovered Agent Skills:\n\nalt-1 {badge}\n  Description: {marker}\n  Location: {doc}\n"

    monkeypatch.setattr(probe, "_run", call)
    result = probe.check(lib, project, QODER, binary(tmp_path, QODER))
    assert len(seen) == 2 and not seen[-1].exists()
    (row,) = result.items
    assert row.path == original.parent and row.alias == "alt-1" and row.name == "query"
    assert row.seen and not row.conflict
    assert "alt-1" in result.render() and "隔离" in result.render()
    assert original.read_bytes() == before and not lib.history()


@pytest.mark.parametrize("filter_name", ["missing", "foreign"])
def test_missing_opencode_skill_never_sends_a_command(tmp_path, monkeypatch, filter_name):
    lib, project, _ = layout(tmp_path, ".opencode/skills", "query")
    monkeypatch.setattr(probe, "_run", lambda *a: pytest.fail("must not start the client"))
    with pytest.raises(LibraryError, match="未找到"):
        probe.check(lib, project, OPEN, binary(tmp_path, OPEN), filter_name)


def test_one_reported_opencode_path_cannot_resolve_a_conflict(tmp_path, monkeypatch):
    lib, project, _ = layout(tmp_path, ".opencode/skills", "query")
    create(lib.home / ".agents/skills", text="other instructions")
    lib.discover(lib.home)

    def call(exe, args, cwd, env, stdin=b""):
        if args == ["--version"]:
            return "1.19.6"
        assert args == ["debug", "skill"]
        folder = cwd / ".opencode/skills/query"
        return json.dumps(
            [dict(name="query", location=str(folder / "SKILL.md"), description=metadata(folder)[1])]
        )

    monkeypatch.setattr(probe, "_run", call)
    report = probe.check(lib, project, OPEN, binary(tmp_path, OPEN))
    assert sum(x.seen for x in report.items) == 1
    assert len(report.items) == 2 and all(x.conflict for x in report.items)
    assert "同名" in report.render() and "选择" in report.render()


@pytest.mark.parametrize("ending", ["", " (project)"])
def test_claude_reads_control_response_only(tmp_path, monkeypatch, ending):
    lib, project, _ = layout(tmp_path, ".claude/skills", "query")

    def call(exe, args, cwd, env, stdin=b""):
        if args == ["--version"]:
            return "2.1.347 (Claude Code)"
        request = json.loads(stdin)
        assert request["request"]["subtype"] == "initialize"
        assert "--no-session-persistence" in args and "--strict-mcp-config" in args
        marker = metadata(cwd / ".claude/skills/query")[1]
        command = dict(name="query", description=marker + ending, descriptionEnding=" (project)")
        return json.dumps(
            dict(
                type="control_response",
                response=dict(
                    request_id=request["request_id"],
                    subtype="success",
                    response=dict(commands=[command]),
                ),
            )
        )

    monkeypatch.setattr(probe, "_run", call)
    report = probe.check(lib, project, CLAUDE, binary(tmp_path, CLAUDE))
    assert len(report.items) == 1 and report.items[0].seen


def test_opencode_retries_cold_empty_partial_and_unavailable_catalog(tmp_path):
    marker = "sm-ready-probe"
    rows = [{"name": marker}, {"name": "query"}]
    reads = iter([(503, None), (200, []), (200, rows[:1]), (200, rows), (200, rows)])

    def read():
        status, data = next(reads)
        return status, {"location": {"directory": str(tmp_path)}, "data": data}

    assert probe.ready_list(read, tmp_path, marker, {"query"}, pause=lambda _: None) == rows


@pytest.mark.parametrize("status", [200, 503, 401])
def test_opencode_wrong_location_or_never_ready_is_unknown(tmp_path, status):
    def read():
        return status, {"location": {"directory": str(tmp_path / "other")}, "data": []}

    with pytest.raises(LibraryError):
        probe.ready_list(read, tmp_path, "ready", {"query"}, pause=lambda _: None)


def test_opencode_versions_use_independent_data_and_no_real_account(tmp_path):
    first = probe.environment(tmp_path / "a", tmp_path / "p", "oc1")
    second = probe.environment(tmp_path / "a", tmp_path / "p", "oc2")
    for key in ["XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"]:
        assert Path(first[key]) != Path(second[key])
    assert first["HOME"] == second["HOME"]
    assert first["OPENCODE_DISABLE_MODELS_FETCH"] == "1"


def test_opencode_one_limits_discovery_to_disposable_roots_without_git(tmp_path, monkeypatch):
    lib, project, original = layout(tmp_path, ".opencode/skills", "query")
    create(lib.home / ".agents/skills", "shared", "shared")
    lib.discover(lib.home)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(tmp_path / "foreign"))

    def run(exe, args, cwd, env, stdin=b""):
        assert env.get("OPENCODE_DISABLE_PROJECT_CONFIG") == "1"
        assert env.get("OPENCODE_DISABLE_EXTERNAL_SKILLS") == "1"
        if args == ["--version"]:
            return "1.19.6"
        assert args == ["debug", "skill"]
        home = Path(env["HOME"])
        assert home != lib.home and cwd != project
        assert Path(env["OPENCODE_CONFIG_DIR"]) == cwd / ".opencode"
        paths = json.loads(env["OPENCODE_CONFIG_CONTENT"])["skills"]["paths"]
        assert {Path(path) for path in paths} == {
            home / ".config/opencode/skills",
            *(
                root / f".{host}/skills"
                for root in (home, cwd)
                for host in ("agents", "claude", "opencode")
            ),
        }
        rows = []
        for folder in (home / ".agents/skills/shared", cwd / ".opencode/skills/query"):
            doc = folder / "SKILL.md"
            assert "secret body" not in doc.read_text(encoding="utf8")
            rows.append(dict(name=folder.name, location=str(doc), description=metadata(folder)[1]))
        return json.dumps(rows)

    monkeypatch.setattr(probe, "_run", run)
    report = probe.check(lib, project, OPEN, binary(tmp_path, OPEN))
    assert {item.alias for item in report.items} == {"query", "shared"}
    assert original.is_file() and not lib.history()


@pytest.mark.parametrize("client,root", [(QODER, ".qoder"), (CLAUDE, ".claude")])
def test_filter_keeps_competing_directory_aliases_in_both_scopes(tmp_path, client, root):
    from skill_manager.library.availability import Snapshot
    from skill_manager.library.validation import scan

    lib, project, _ = layout(tmp_path, root + "/skills", "same-folder")
    create(lib.home / root / "skills", "same-folder", "other-name", "other")
    lib.discover(lib.home)
    for query in ("query", "same-folder", "other-name"):
        entries = probe.candidates(lib, project, client, query)
        assert len(entries) == 2 and all(e.conflict for e in entries)
    warnings = scan(lib, Snapshot(), project).issues
    (issue,) = [i for i in warnings if i.rule == "client-ambiguity"]
    assert client in issue.title and "same-folder" in issue.title


@pytest.mark.parametrize("client", [OPEN, CLAUDE])
def test_probe_does_not_invent_a_declared_name_or_expose_a_hidden_command(
    tmp_path, monkeypatch, client
):
    lib, project, doc = layout(tmp_path, ".claude/skills", "hidden")
    doc.write_text(
        "---\ndescription: private\nuser-invocable: false\n---\nsecret\n", encoding="utf8"
    )

    def capture(client_key, version, exe, cwd, env, marker, expected):
        raw = (cwd / ".claude/skills/hidden/SKILL.md").read_text(encoding="utf8")
        assert "user-invocable: false" in raw and "name:" not in raw
        assert "private" not in raw and "secret" not in raw
        assert (cwd / ".git/HEAD").is_file() and (cwd / ".git/objects").is_dir()
        if client_key == OPEN:
            assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
            assert Path(env["OPENCODE_CONFIG_DIR"]) == cwd / ".opencode"
            paths = json.loads(env["OPENCODE_CONFIG_CONTENT"])["skills"]["paths"]
            assert set(map(Path, paths)) == {
                cwd / ".agents/skills",
                cwd / ".claude/skills",
                Path(env["HOME"]) / ".config/opencode/skills",
            }
        return []

    monkeypatch.setattr(probe, "_run", lambda *a: "2.6.7")
    monkeypatch.setattr(probe, "_discover", capture)
    report = probe.check(lib, project, client, binary(tmp_path, client))
    assert len(report.items) == 1 and not report.items[0].seen
