"""A fake stdio CLI exercises real Windows pipes without contacting a model or user login."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from skill_manager.library import codex_review as review
from skill_manager.library.packages import LibraryError

_CLI = r"""
import json, os, sys, time
from pathlib import Path

mode, op = sys.argv[1:3]
if op == 'login':
    print("WARNING: local temporary directory", file=sys.stderr)
    if mode == 'api' or mode == 'mismatch' and '-c' in sys.argv:
        print("Logged in using an API key: PRIVATE", file=sys.stderr)
    elif mode == 'exit':
        print("Logged in using ChatGPT")
        sys.exit(1)
    elif mode == 'unknown':
        print("Not logged in using ChatGPT")
    elif mode == 'both':
        print("Logged in using ChatGPT\nLogged in using an API key: PRIVATE")
    else:
        print("Logged in using ChatGPT", file=sys.stderr)
elif op == 'app-server':
    calls = 0
    for text in sys.stdin:
        packet = json.loads(text)
        rpc = packet["method"]
        result = {}
        if rpc == 'initialized':
            continue
        if rpc == 'initialize' and mode == 'offline':
            sys.exit(7)
        if rpc == 'account/rateLimits/read':
            assert packet['params'] == {'excludeResetCreditDetails': True, 'supportsLunaReserve': False}
            assert 'model_provider="openai"' in sys.argv
            if mode == 'quota_unavailable':
                result = {}
            elif mode == 'quota_offline':
                sys.exit(7)
            else:
                result = {
                    'ordinaryUsageAllowed':mode != 'restricted',
                    'rateLimits':{'primary':{'usedPercent': 100 if mode=='depleted' else 6}},
                }
        elif rpc == 'thread/list':
            calls += 1
            opts = packet['params']
            assert opts['currentAccountOnly'] and opts['useStateDbOnly'] and 'cwd' not in opts
            if mode == 'stuck':
                time.sleep(20)
            row = {"id":"sample", "status":{"type":"notLoaded"}, "updatedAt":int(time.time())-500}
            if mode == 'active' or mode == 'resume' and calls > 1:
                row["status"]["type"] = "active"
            if mode in ("own", "other"):
                row.update(ephemeral=True, source='exec', cwd=os.getcwd() if mode=='own' else 'elsewhere')
                row["status"]["type"] = "active"
            if mode == 'recent':
                row["updatedAt"] = int(time.time())
            if mode == 'missing':
                del row["updatedAt"]
            if mode == 'broken' and calls > 1:
                print("invalid", flush=True)
                continue
            result = {"data":[row]}
        elif rpc == 'thread/turns/list':
            assert packet['params'] == {
                'threadId':'sample', 'itemsView':'notLoaded', 'sortDirection':'desc', 'limit':1,
            }
            turn = {'status':'completed', 'completedAt':int(time.time()) - 480}
            if mode == 'inProgress':
                turn['status'] = 'inProgress'
            if mode == 'unfinished':
                turn = {'status':'interrupted'}
            result = {"data":[turn]}
        else:
            assert rpc == 'initialize'
        print(json.dumps({'id':packet['id'], 'result':result}), flush=True)
elif op == 'exec':
    if mode in ('timeout', 'cancel', 'resume', 'broken'):
        time.sleep(20)
    prompt = sys.stdin.buffer.read().decode()
    if mode == 'too_big':
        sys.stdout.buffer.write(b'z' * 2000000)
    elif mode == 'empty':
        print(' ')
    elif mode == 'bad':
        print('PRIVATE', file=sys.stderr)
        sys.exit(1)
    else:
        result = {'prompt':prompt}
        if '--output-schema' in sys.argv:
            schema = Path(sys.argv[sys.argv.index('--output-schema') + 1])
            result['schema'] = json.loads(schema.read_text(encoding='utf8'))
        print(json.dumps(result))
else:
    sys.exit(1)
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    cli = tmp_path / "cli.py"
    cli.write_text(_CLI, encoding="utf8")
    original = subprocess.Popen
    calls = []
    cancel = threading.Event()
    for key in (
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "CODEX_THREAD_ID",
        "OPENAI_BASE_URL",
        "API_SECRET",
    ):
        monkeypatch.setenv(key, "PRIVATE")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(review, "_INTERVAL", 0.1)
    monkeypatch.setattr(review, "_EXEC_TIMEOUT", 3)

    def invoke(cmd, *args, **kwargs):
        assert Path(cmd[0]) == cli
        assert "PRIVATE" not in kwargs["env"].values()
        assert kwargs["env"]["CODEX_HOME"] == str(tmp_path)
        assert "sample prompt" not in cmd
        assert not kwargs.get("shell")
        proc = original([sys.executable, "-u", cli, run.mode, *cmd[1:]], *args, **kwargs)
        calls.append((cmd[1:], kwargs["cwd"], proc))
        if run.mode == "cancel" and cmd[1] == "exec":
            threading.Timer(0.15, cancel.set).start()
        return proc

    def run(mode="ok", prompt="sample prompt", **kwargs):
        run.mode = mode
        return review.run_review(cli, prompt, cancel, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", invoke)
    run.calls = calls
    run.cancel = cancel
    yield run
    assert all(proc.poll() is not None for _, _, proc in calls)
    assert not any(cwd.exists() for _, cwd, _ in calls)


def test_explicit_chatgpt_only_isolated_ephemeral_stdio(fake):
    schema = {"type": "object", "description": "技能"}
    starts = []
    prompt = "sample prompt\n中文\n--resume"
    result = fake(prompt=prompt, schema=schema, before_start=lambda: starts.append(len(fake.calls)))
    assert starts == [3]
    assert json.loads(result) == {"prompt": prompt, "schema": schema}
    assert [cmd[0] for cmd, *_ in fake.calls] == ["login", "app-server", "login", "login", "exec"]
    assert len({cwd for _, cwd, _ in fake.calls}) == 1
    argv = fake.calls[-1][0]
    assert argv[-1] == "-"
    assert "resume" not in argv and "fork" not in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("--web-search") + 1] == "disabled"
    assert {
        "--ephemeral",
        "--skip-git-repo-check",
        "--ignore-user-config",
        "--no-read-memories",
        "--no-subagents",
        'forced_login_method="chatgpt"',
        'model_provider="openai"',
        "features.shell_tool=false",
        "features.apps=false",
        "features.hooks=false",
        "features.plugins=false",
        "features.multi_agent_v2=false",
        "project_doc_max_bytes=0",
    }.issubset(argv)
    assert fake.calls[2][0][-1] in argv
    assert fake.calls[2][0] == fake.calls[3][0]


@pytest.mark.parametrize("mode", ["api", "exit", "unknown", "both", "mismatch"])
def test_refuses_ambiguous_or_api_login_before_reservation(fake, mode):
    with pytest.raises(review.ReviewError) as err:
        fake(mode, before_start=lambda: pytest.fail("unexpected reservation"))
    assert err.value.code == "auth"
    assert "PRIVATE" not in str(err.value)
    assert not any(cmd[0] == "exec" for cmd, *_ in fake.calls)


@pytest.mark.parametrize(
    "mode", ["active", "recent", "inProgress", "unfinished", "missing", "offline", "stuck"]
)
def test_idle_probe_must_succeed_before_request(fake, mode, monkeypatch):
    if mode == "stuck":
        monkeypatch.setattr(review, "_PROBE_TIMEOUT", 0.5)
    with pytest.raises(LibraryError) as err:
        fake(mode, before_start=lambda: pytest.fail("unexpected reservation"))
    if mode in ("active", "recent", "inProgress", "unfinished"):
        assert err.value.code == "busy"
    assert not any(cmd[0] == "exec" for cmd, *_ in fake.calls)


@pytest.mark.parametrize(
    "mode,code",
    [
        ("resume", "busy"),
        ("broken", "unavailable"),
        ("timeout", "timeout"),
        ("cancel", "cancelled"),
        ("too_big", "invalid"),
        ("empty", "invalid"),
        ("bad", "failed"),
    ],
)
def test_aborts_only_own_process_and_never_retries(fake, mode, code, monkeypatch):
    if mode == "timeout":
        monkeypatch.setattr(review, "_EXEC_TIMEOUT", 0.25)
    starts = []
    start = time.monotonic()
    with pytest.raises(review.ReviewError) as err:
        fake(mode, prompt="a" * review.MAX_PROMPT, before_start=lambda: starts.append(1))
    assert time.monotonic() - start < 10
    assert err.value.code == code
    assert "PRIVATE" not in str(err.value)
    assert starts == [1] and len(fake.calls) == 5
    assert fake.calls[-1][0][0] == "exec"


def test_reservation_can_reject_or_cancel_and_serializes_requests(fake):
    def reject():
        with pytest.raises(review.ReviewError) as err:
            fake()
        assert err.value.code == "busy"
        raise LibraryError("复盘材料已改变")

    with pytest.raises(LibraryError, match="复盘材料已改变"):
        fake(before_start=reject)
    with pytest.raises(review.ReviewError) as err:
        fake(before_start=fake.cancel.set)
    assert err.value.code == "cancelled"
    assert not any(cmd[0] == "exec" for cmd, *_ in fake.calls)


def test_invalid_prompt_no_cli(fake):
    for prompt in ("", "  ", "中" * 40000):
        with pytest.raises(review.ReviewError) as err:
            fake(prompt=prompt)
        assert err.value.code == "invalid"
    fake.cancel.set()
    with pytest.raises(review.ReviewError) as err:
        fake()
    assert err.value.code == "cancelled"
    assert not fake.calls


@pytest.mark.parametrize("value", ['"auto"', '"ephemeral"', '"unknown"', '"broken'])
def test_no_fallback_or_unknown_store(fake, tmp_path, value):
    (tmp_path / "config.toml").write_text(f"cli_auth_credentials_store = {value}")
    with pytest.raises(review.ReviewError) as err:
        fake()
    assert err.value.code == "auth"
    assert not fake.calls


def test_explicit_store_used_by_status_and_exec(fake, tmp_path):
    (tmp_path / "config.toml").write_text('cli_auth_credentials_store = "keyring"')
    fake()
    for cmd, *_ in fake.calls[-2:]:
        assert 'cli_auth_credentials_store="keyring"' in cmd


def test_only_own_ephemeral_scratch_can_be_ignored(fake):
    with pytest.raises(review.ReviewError) as err:
        fake("other")
    assert err.value.code == "busy"
    assert json.loads(fake("own")) == {"prompt": "sample prompt"}


def test_manual_override_is_ephemeral_and_bounded(fake):
    starts = []
    assert json.loads(fake("active", allow_busy=True, before_start=lambda: starts.append(1))) == {
        "prompt": "sample prompt"
    }
    assert starts == [1] and sum(cmd[0] == "exec" for cmd, *_ in fake.calls) == 1
    assert [cmd[0] for cmd, *_ in fake.calls].count("login") == 3
    cmd = fake.calls[-1][0]
    assert "--ephemeral" in cmd and "read-only" in cmd and 'forced_login_method="chatgpt"' in cmd
    with pytest.raises(review.ReviewError) as err:
        fake("active")
    assert err.value.code == "busy"
    assert sum(cmd[0] == "exec" for cmd, *_ in fake.calls) == 1


def test_transient_windows_scratch_lock_does_not_mask_answer_or_busy(fake, monkeypatch):
    original = review.tempfile.TemporaryDirectory.cleanup
    locked = set()

    def release_later(directory):
        if directory.name not in locked:
            locked.add(directory.name)
            raise PermissionError("Windows still holds the process working directory")
        original(directory)

    monkeypatch.setattr(review.tempfile.TemporaryDirectory, "cleanup", release_later)
    with pytest.raises(review.ReviewError) as err:
        fake("active")
    assert err.value.code == "busy"
    assert json.loads(fake("active", allow_busy=True)) == {"prompt": "sample prompt"}
    assert len(locked) == 2
    assert sum(cmd[0] == "exec" for cmd, *_ in fake.calls) == 1


@pytest.mark.parametrize("allow_busy", [True, False])
@pytest.mark.parametrize("mode", ["quota_offline", "quota_unavailable", "depleted", "restricted"])
def test_unconfirmed_or_exhausted_quota_never_reserves_or_sends(fake, mode, allow_busy):
    with pytest.raises(review.ReviewError) as err:
        fake(
            mode, allow_busy=allow_busy, before_start=lambda: pytest.fail("unexpected reservation")
        )
    assert err.value.code == "quota"
    assert not any(cmd[0] == "exec" for cmd, *_ in fake.calls)


@pytest.mark.parametrize(
    "mode,code", [("api", "auth"), ("mismatch", "auth"), ("cancel", "cancelled")]
)
def test_parallel_cannot_bypass_login_or_cancellation(fake, mode, code):
    with pytest.raises(review.ReviewError) as err:
        fake(mode, allow_busy=True)
    assert err.value.code == code
    assert sum(cmd[0] == "exec" for cmd, *_ in fake.calls) == int(mode == "cancel")


@pytest.mark.parametrize("mode", ["store", "auth"])
def test_login_drift_while_reserving_never_launches_exec(fake, tmp_path, mode):
    def change():
        if mode == "store":
            (tmp_path / "config.toml").write_text('cli_auth_credentials_store = "keyring"')
        else:
            fake.mode = "api"

    with pytest.raises(review.ReviewError) as err:
        fake(before_start=change)
    assert err.value.code == "auth"
    assert not any(cmd[0] == "exec" for cmd, *_ in fake.calls)
