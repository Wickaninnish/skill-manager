"""One opt-in, isolated Codex CLI request, using ChatGPT login only."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .codex_history import Reader
from .packages import LibraryError, linked

MAX_PROMPT = 96 * 1024
MAX_ANSWER = 64 * 1024
_LOGIN_TIMEOUT = 8
_PROBE_TIMEOUT = 10
_EXEC_TIMEOUT = 150
_INTERVAL = 6
_LOCK = threading.Lock()
_AUTH = "仅支持本机 Codex 的 ChatGPT 登录。未确认登录方式，不会使用 API Key 或自动切换计费方式。"
_BUSY = "检测到 Codex 正在工作或最近两分钟内有活动。已让出，请稍后重试。"
_UNKNOWN = "无法确认 Codex 空闲，已暂停复盘。请检查本机 CLI 版本和登录状态。"
_QUOTA_UNKNOWN = "无法确认当前账号的 Codex 可用额度。未发送复盘材料，请检查登录、网络和 CLI 版本。"
_QUOTA_LIMIT = "当前账号的常规 Codex 额度或使用权限受限。未发送复盘材料，请等额度恢复后重试。"


class ReviewError(LibraryError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _check(cancel):
    if cancel.is_set():
        raise ReviewError("cancelled", "复盘已取消。")


def _environment():
    # No API keys, custom model endpoints, remote sessions, or inherited thread ids.
    allowed = {
        "PATH",
        "PATHEXT",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TMP",
        "TEMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "HOMEDRIVE",
        "HOMEPATH",
        "USERNAME",
        "LANG",
        "LC_ALL",
        "CODEX_HOME",
        "XDG_CONFIG_HOME",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def _store(env):
    """Match the user's CLI preference, never probe multiple credential stores."""
    home = Path(env.get("CODEX_HOME", Path.home() / ".codex"))
    config = home / "config.toml"
    if not home.is_absolute() or linked(config):
        raise ReviewError("auth", "无法核实本机 Codex 的登录存储设置。")
    try:
        with config.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError
        mode = tomllib.loads(raw.decode("utf-8-sig")).get("cli_auth_credentials_store", "file")
    except FileNotFoundError:
        mode = "file"  # CLI default when no user config is present.
    except (OSError, ValueError, RecursionError):
        raise ReviewError("auth", "无法核实本机 Codex 的登录存储设置。") from None
    if mode not in ("file", "keyring"):
        raise ReviewError("auth", "无法确认同一登录来源。复盘仅支持固定的 file 或 keyring 存储。")
    return f'cli_auth_credentials_store="{mode}"'


class _ReviewReader(Reader):
    """Quota inspection is restricted to reviews, never routine history collection."""

    allowed = (Reader.allowed - {"hooks/list"}) | {"account/rateLimits/read"}

    def __init__(self, binary, cancel, *, store, **kwargs):
        super().__init__(binary, cancel, **kwargs)
        self.app_server_args = (
            "-c",
            store,
            "-c",
            'model_provider="openai"',
            "-c",
            "features.plugins=false",
            "-c",
            "features.apps=false",
            "-c",
            "features.hooks=false",
        )


def _require_quota(data):
    """Only included ordinary access. Credits, balances and reset estimates are not proof."""
    if not isinstance(data, dict) or data.get("ordinaryUsageAllowed") is not True:
        if isinstance(data, dict) and data.get("ordinaryUsageAllowed") is False:
            raise ReviewError("quota", _QUOTA_LIMIT)
        raise ReviewError("quota", _QUOTA_UNKNOWN)
    snapshots = [data.get("rateLimits")]
    buckets = data.get("rateLimitsByLimitId")
    if buckets is not None:
        if not isinstance(buckets, dict):
            raise ReviewError("quota", _QUOTA_UNKNOWN)
        if "codex" in buckets:
            snapshots.append(buckets["codex"])
    for snapshot in snapshots:
        if not isinstance(snapshot, dict) or snapshot.get("limitId") not in (None, "codex"):
            raise ReviewError("quota", _QUOTA_UNKNOWN)
        reached = snapshot.get("spendControlReached")
        if snapshot.get("rateLimitReachedType") is not None or reached is True:
            raise ReviewError("quota", _QUOTA_LIMIT)
        if reached is not None and reached is not False:
            raise ReviewError("quota", _QUOTA_UNKNOWN)
        cap = snapshot.get("individualLimit")
        if cap is not None:
            left = cap.get("remainingPercent") if isinstance(cap, dict) else None
            if type(left) is not int or not 0 <= left <= 100:
                raise ReviewError("quota", _QUOTA_UNKNOWN)
            if left == 0:
                raise ReviewError("quota", _QUOTA_LIMIT)
        windows = [snapshot.get(k) for k in ("primary", "secondary")]
        if all(window is None for window in windows):
            raise ReviewError("quota", _QUOTA_UNKNOWN)
        for window in windows:
            if window is None:
                continue
            used = window.get("usedPercent") if isinstance(window, dict) else None
            if type(used) is not int or used < 0:
                raise ReviewError("quota", _QUOTA_UNKNOWN)
            if used >= 100:
                raise ReviewError("quota", _QUOTA_LIMIT)


class _Activity:
    """Read quota and optionally recent activity. Never subscribe to or resume a thread."""

    def __init__(self, cancel):
        self.cancel = cancel
        self.deadline = time.monotonic() + _PROBE_TIMEOUT
        self.checked = set()

    def is_set(self):
        # Reader's watchdog must also bound an individual blocked metadata query.
        return self.cancel.is_set() or time.monotonic() >= self.deadline

    def quota(self, reader):
        _check(self.cancel)
        self.deadline = time.monotonic() + _PROBE_TIMEOUT
        try:
            data = reader.call(
                "account/rateLimits/read",
                {"excludeResetCreditDetails": True, "supportsLunaReserve": False},
            )
            _check(self.cancel)
            if self.is_set():
                raise ReviewError("quota", _QUOTA_UNKNOWN)
            _require_quota(data)
        except ReviewError:
            raise
        except (LibraryError, OSError, ValueError, TypeError, KeyError, AttributeError):
            _check(self.cancel)
            raise ReviewError("quota", _QUOTA_UNKNOWN) from None
        finally:
            self.deadline = float("inf")

    def check(self, reader):
        _check(self.cancel)
        self.deadline = time.monotonic() + _PROBE_TIMEOUT
        try:
            self._probe(reader)
            if self.is_set():
                raise ReviewError("unavailable", _UNKNOWN)
        except ReviewError:
            raise
        except (LibraryError, OSError, ValueError, TypeError, KeyError, AttributeError):
            _check(self.cancel)
            raise ReviewError("unavailable", _UNKNOWN) from None
        finally:
            self.deadline = float("inf")

    def _probe(self, reader):
        rows = reader.call(
            "thread/list",
            {
                "limit": 8,
                "sortKey": "updated_at",
                "sortDirection": "desc",
                "archived": False,
                "sourceKinds": ["cli", "vscode", "appServer", "exec"],
                "modelProviders": [],
                "currentAccountOnly": True,
                "useStateDbOnly": True,
            },
        )["data"]
        if not isinstance(rows, list):
            raise ValueError
        now = time.time()
        for i, row in enumerate(rows):
            if (
                row.get("ephemeral") is True
                and row.get("source") == "exec"
                and reader.cwd
                and Path(row.get("cwd", "")) == reader.cwd
            ):
                # Some CLI versions also list in-memory work. Only our unique
                # scratch directory identifies this review, never skip other jobs.
                continue
            status, stamp = row["status"]["type"], row["updatedAt"]
            if type(stamp) is not int or stamp <= 0 or not row["id"]:
                raise ValueError
            if status in ("active", "inProgress", "running") or stamp > now - 120:
                raise ReviewError("busy", _BUSY)
            if status not in ("idle", "notLoaded"):
                raise ValueError
            # A private server may label a long-running turn "interrupted" with no
            # end time. Inspect status only on the latest recent turns, at most once.
            key = (row["id"], stamp)
            if i >= 3 or stamp < now - 6 * 3600 or key in self.checked:
                continue
            turns = reader.call(
                "thread/turns/list",
                {
                    "threadId": row["id"],
                    "itemsView": "notLoaded",
                    "sortDirection": "desc",
                    "limit": 1,
                },
            )["data"]
            if not isinstance(turns, list) or not turns:
                raise ValueError
            turn = turns[0]
            if turn["status"] not in ("completed", "failed", "interrupted") or not turn.get(
                "completedAt"
            ):
                raise ReviewError("busy", _BUSY)
            if type(turn["completedAt"]) is not int or turn["completedAt"] <= 0:
                raise ValueError
            if turn["completedAt"] > now - 120:
                raise ReviewError("busy", _BUSY)
            self.checked.add(key)


def _capture(args, cwd, env, cancel, *, payload=None, probe=None):
    """Drain bounded stdout and write stdin off the polling thread, even on Windows."""
    _check(cancel)
    login = payload is None
    limit = 8192 if login else MAX_ANSWER
    deadline = time.monotonic() + (_LOGIN_TIMEOUT if login else _EXEC_TIMEOUT)
    next_probe = time.monotonic() + _INTERVAL
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL if login else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if login else subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    result = bytearray()
    failed = threading.Event()

    def read():
        try:
            with proc.stdout:
                result.extend(proc.stdout.read(limit + 1))
        except OSError:
            failed.set()

    def write():
        try:
            with proc.stdin:
                proc.stdin.write(payload)
        except OSError:
            failed.set()

    workers = [threading.Thread(target=read, daemon=True)]
    if not login:
        workers.append(threading.Thread(target=write, daemon=True))
    try:
        for worker in workers:
            worker.start()
        while proc.poll() is None:
            _check(cancel)
            if len(result) > limit:
                raise ReviewError("invalid", "Codex 返回内容过长，已停止读取。")
            now = time.monotonic()
            if now >= deadline:
                raise ReviewError("timeout", "本次 Codex 请求超时，已停止。")
            if probe and now >= next_probe:
                probe()
                next_probe = time.monotonic() + _INTERVAL
            cancel.wait(0.1)
    finally:
        if proc.poll() is None:
            proc.kill()  # Only our own temporary process, never the user's session.
        proc.wait(timeout=3)
        for worker in workers:
            if worker.ident is not None:
                worker.join(timeout=1)
    _check(cancel)
    # Reading the cap can close the pipe first and make the CLI report a broken pipe.
    if len(result) > limit:
        raise ReviewError("invalid", "Codex 返回内容过长，已停止读取。")
    if proc.returncode or failed.is_set() or any(w.is_alive() for w in workers):
        if login:
            raise ReviewError("auth", _AUTH)
        raise ReviewError("failed", "Codex 未完成复盘，请检查登录、版本和可用额度。")
    if not result.strip():
        raise ReviewError("invalid", "Codex 未返回有效结果。")
    return result.decode("utf-8").strip()


def _require_login(args, cwd, env, cancel):
    # Both streams can carry status. Allow CLI startup warnings, never echo its output.
    status = _capture(args, cwd, env, cancel)
    lines = [v.strip() for v in status.splitlines() if v.strip() and not v.startswith("WARNING: ")]
    if lines != ["Logged in using ChatGPT"] or "api key" in status.lower():
        raise ReviewError("auth", _AUTH)


def _command(binary, folder, schema, store):
    args = [
        binary,
        "exec",
        "--ephemeral",
        "--skip-git-repo-check",
        "--ignore-user-config",
        "--no-read-memories",
        "--no-subagents",
        "--sandbox",
        "read-only",
        "--web-search",
        "disabled",
    ]
    settings = [
        store,
        'forced_login_method="chatgpt"',
        'model_provider="openai"',
        "project_doc_max_bytes=0",
        'approval_policy="never"',
    ]
    for feature in (
        "shell_tool",
        "unified_exec",
        "apps",
        "plugins",
        "hooks",
        "memories",
        "multi_agent",
        "multi_agent_v2",
        "computer_use",
        "image_generation",
    ):
        settings.append(f"features.{feature}=false")
    for setting in settings:
        args.extend(("-c", setting))
    if schema is not None:
        output_schema = folder / "schema.json"
        output_schema.write_text(json.dumps(schema, allow_nan=False), encoding="utf-8")
        args.extend(("--output-schema", str(output_schema)))
    return [*args, "-"]


@contextmanager
def _scratch():
    """Windows can hold a child process's working directory briefly after exit.

    The directory contains only our schema. Prompt and response use pipes. A late
    cleanup failure must never hide a successful answer and invite a second charge.
    """
    directory = tempfile.TemporaryDirectory(prefix="skill-review-")
    try:
        yield Path(directory.name)
    finally:
        for delay in (0, 0.1, 0.25, 0.5):
            if delay:
                time.sleep(delay)
            try:
                directory.cleanup()
                break
            except OSError:
                continue


def run_review(
    binary: str | Path,
    prompt: str,
    cancel: threading.Event,
    *,
    schema: dict | None = None,
    before_start: Callable[[], None] | None = None,
    allow_busy: bool = False,
) -> str:
    """Allow an explicit foreground request to skip only the idle check, once."""
    _check(cancel)
    if type(allow_busy) is not bool:
        raise ReviewError("invalid", "并行复盘需要明确的单次授权。")
    if not binary or not Path(binary).is_absolute() or not Path(binary).is_file():
        raise ReviewError("unavailable", "未找到本机 Codex CLI。")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > MAX_PROMPT:
        raise ReviewError("invalid", "请将复盘材料控制在 96 KiB 内，内容不能为空。")
    if not _LOCK.acquire(blocking=False):
        raise ReviewError("busy", "已有复盘进行中，请等待完成。")
    try:
        env = _environment()
        with _scratch() as cwd:
            store = _store(env)
            command = _command(str(binary), cwd, schema, store)
            login = [str(binary), "login", "status"]
            _require_login(login, cwd, env, cancel)
            monitor = _Activity(cancel)
            with ExitStack() as stack:
                try:
                    reader = stack.enter_context(
                        _ReviewReader(
                            binary,
                            monitor,
                            store=store,
                            timeout=_EXEC_TIMEOUT + 4 * _PROBE_TIMEOUT + 2 * _LOGIN_TIMEOUT,
                            env=env,
                            cwd=cwd,
                        )
                    )
                except (LibraryError, OSError, ValueError, TypeError, KeyError, AttributeError):
                    _check(cancel)
                    if allow_busy:
                        raise ReviewError("quota", _QUOTA_UNKNOWN) from None
                    raise ReviewError("unavailable", _UNKNOWN) from None
                if not allow_busy:
                    monitor.check(reader)
                last_probe = time.monotonic()
                monitor.quota(reader)
                # --ignore-user-config drops the user's credential store preference.
                # Confirm the exact same explicit store the isolated exec will use.
                if _store(env) != store:
                    raise ReviewError("auth", "Codex 登录存储设置已变化，请重新复盘。")
                _require_login([*login, "-c", store], cwd, env, cancel)
                _check(cancel)
                if not allow_busy and time.monotonic() - last_probe >= 2:
                    monitor.check(reader)
                    last_probe = time.monotonic()
                if before_start:
                    before_start()
                    # Check again after potentially expensive source/budget validation.
                    # Never send the forced-login option to a non-ChatGPT login.
                    _check(cancel)
                    if _store(env) != store:
                        raise ReviewError("auth", "Codex 登录存储设置已变化，请重新复盘。")
                    if not allow_busy and time.monotonic() - last_probe >= 2:
                        monitor.check(reader)
                    _require_login([*login, "-c", store], cwd, env, cancel)
                return _capture(
                    command,
                    cwd,
                    env,
                    cancel,
                    payload=prompt.encode(),
                    probe=None if allow_busy else lambda: monitor.check(reader),
                )
    except ReviewError:
        raise
    except LibraryError:
        _check(cancel)
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        _check(cancel)
        raise ReviewError("unavailable", "Codex 调用未完成，请检查 CLI 版本和本机权限。") from None
    finally:
        _LOCK.release()
