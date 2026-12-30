"""Exercise SQLite access and the standalone, isolated Python Hook at real path limits."""

import json
import sqlite3
import subprocess
from contextlib import closing
from tempfile import TemporaryDirectory

import pytest

from skill_manager import context_hook
from skill_manager.library.experience import PASSED, READ, RULE, Evidence, Proposal, Task
from skill_manager.library.improvements import change_hook, hook_argv, hook_config, hook_target
from skill_manager.library.learning import Learning, location
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.paths import clean_path, io_path


@pytest.fixture
def root(hook_workspace):
    # Let the test runner clean up overlong descendants through the same namespace as the app.
    with TemporaryDirectory(dir=io_path(hook_workspace)) as base:
        yield clean_path(base)


def deep(base, length):
    while len(str(base)) < length:
        count = min(80, length - len(str(base)) - 1)
        if count <= 0:
            break
        base = base / ("a" * count)
    io_path(base).mkdir(parents=True)
    return base


def invoke(store, payload):
    command = hook_argv(store.path, store.scope)
    result = subprocess.run(
        command,
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=8,
        check=True,
    )
    assert not result.stderr
    return json.loads(result.stdout) if result.stdout else None


@pytest.mark.parametrize("length", [241, 260, 280, 360])
def test_deep_store_config_logs_and_standalone_hook_round_trip(root, length):
    project = deep(root / "项目 #", length)
    folder = deep(root / "学习库 #", length)
    lib = Library(folder)
    store = Learning(lib.folder, project)
    assert store.path == folder / "learning.db"
    store.enable(True)
    rule = store.decide(Proposal(RULE, "生成周报", "先核对范围", "手动", []), "已采用")
    skill = project / ".agents" / "skills" / "demo"
    io_path(skill).mkdir(parents=True)
    io_path(skill / "SKILL.md").write_text("Demo", encoding="utf8")
    assert context_hook.source_stamp(str(skill))
    known = {location(skill): ("demo", "1", "confirmed")}
    store.ingest([], {}, known, store.settings(), "", 1000)
    text = hook_config(store, True)
    command = json.loads(text)["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert str(store.path) in command and store.scope in command
    change_hook(store, text)
    config = hook_target(store)
    assert config == project / ".codex/hooks.json" and io_path(config).read_bytes() == text.encode()
    event = dict(
        hook_event_name="UserPromptSubmit",
        prompt="生成周报 PRIVATE_INPUT",
        cwd=str(project),
        turn_id="sample",
    )
    result = invoke(store, event)
    assert "先核对范围" in result["hookSpecificOutput"]["additionalContext"]
    assert not invoke(store, dict(event, cwd=str(root)))
    assert not invoke(
        store,
        dict(event, hook_event_name="PostModelRequest", token_usage={"total_tokens": 55}),
    )
    task = Task(
        "thread",
        "sample",
        1200,
        "生成周报",
        "completed",
        [Evidence("demo", location(skill), READ)],
        started=1100,
    )
    store.ingest([task], {}, known, store.settings(), "", 1300)
    store.rate(task.key, PASSED)
    reopened = Learning(folder, project)
    (saved,) = reopened.tasks()
    assert saved.uses[location(skill)].digest == "confirmed"
    assert saved.hits == [rule] and saved.usage == 55 and saved.feedback == PASSED
    assert b"PRIVATE_INPUT" not in io_path(store.path).read_bytes()
    assert reopened.settings()["automatic"] and hook_config(reopened, True) == text
    io_path(config).write_bytes(text.encode() + b"\n")
    with pytest.raises(LibraryError, match="变化"):
        change_hook(reopened, text, remove=True)
    assert io_path(config).read_bytes() == text.encode() + b"\n"
    io_path(config).write_bytes(text.encode())
    change_hook(reopened, text, remove=True)
    assert not io_path(config).exists()


@pytest.mark.parametrize("length", [120, 241, 260, 280, 360])
def test_sqlite_file_uri_cannot_change_mode_or_choose_another_database(root, length):
    project = deep(root / "项目", 90)
    folder = deep(root / "库 # %3Fmode=ro&vfs=missing", length)
    db = Learning(folder, project)
    db.enable(True)
    uri = context_hook.database_uri(db.path)
    assert "?" not in uri and "#" not in uri
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True)) as read:
        assert clean_path(read.execute("PRAGMA database_list").fetchone()[2]) == db.path
        assert read.execute("SELECT automatic FROM settings").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            read.execute("UPDATE settings SET automatic=0")
    with closing(sqlite3.connect(uri + "?mode=rw", uri=True)) as write, write:
        write.execute("UPDATE settings SET automatic=0")
    assert not db.settings()["automatic"]
    missing = folder / "absent.db"
    absent = context_hook.database_uri(missing)
    for mode in ("ro", "rw"):
        with pytest.raises(sqlite3.OperationalError):
            sqlite3.connect(absent + "?mode=" + mode, uri=True)
    context_hook.record(absent, db.scope, {"turn_id": "one"}, [1])
    assert not io_path(missing).exists()
    # Valid as a database filename, unsafe as a shell argument.
    with pytest.raises(LibraryError, match="特殊字符"):
        hook_config(db)
