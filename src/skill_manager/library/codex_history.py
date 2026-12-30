"""Read-only Codex adapter. A private stdio child never starts or resumes a thread."""

import json
import re
import subprocess
import threading
import time
from pathlib import Path

from .. import __version__
from .availability import clean_path
from .experience import (
    CORRECTION,
    MENTION,
    READ,
    REQUEST,
    RESOURCE,
    SCRIPT,
    Evidence,
    Task,
    brief,
)
from .learning import location
from .packages import LibraryError, key_for
from .rollout import local_events, merge_commands
from .skill_commands import HEADER_ONLY, check_signals, literal_evidence, shell_text

ALLOWED = {"initialize", "initialized", "thread/list", "thread/turns/list", "hooks/list"}
DONE = {"completed", "failed", "interrupted"}
MAX_REPLY = 12 * 1024 * 1024


def hook_status(binary, project, path):
    if not binary:
        raise LibraryError("未找到本机 Codex")
    with Reader(binary, threading.Event(), timeout=10) as reader:
        result = reader.call("hooks/list", {"cwds": [str(project)]})
    for entry in result["data"]:
        if clean_path(entry["cwd"]) != project:
            continue
        if entry.get("errors"):
            return "Codex 返回配置错误，请到 Hooks 设置核对。"
        statuses = {
            "managed": "已托管",
            "trusted": "已信任",
            "modified": "已变更，需重新审阅",
            "untrusted": "待审阅",
        }
        found = [
            hook
            for hook in entry["hooks"]
            if hook.get("sourcePath")
            and clean_path(hook["sourcePath"]) == path
            and hook["eventName"] == "userPromptSubmit"
        ]
        if found:
            return "本项目 UserPromptSubmit  ·  " + "、".join(
                statuses.get(h.get("trustStatus"), "未知") if h.get("enabled") else "已停用"
                for h in found
            )
    return "Codex 暂未列出项目提示，请核对项目信任状态和版本。"


class Reader:
    allowed = ALLOWED
    app_server_args = ()

    def __init__(self, binary, cancel, timeout=45, *, env=None, cwd=None):
        self.binary, self.cancel, self.timeout = binary, cancel, timeout
        self.env, self.cwd = env, cwd
        self.seq = 0

    def __enter__(self):
        self.proc = subprocess.Popen(
            [str(self.binary), "app-server", *self.app_server_args],
            env=self.env,
            cwd=self.cwd or Path.home(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.closed = threading.Event()
        self.watch = threading.Thread(target=self._watch, daemon=True)
        self.watch.start()
        try:
            self.call(
                "initialize",
                {
                    "clientInfo": {"name": "skill_manager", "version": __version__},
                    "capabilities": {"experimentalApi": True},
                },
            )
            self.call("initialized", {})
        except BaseException:
            self.__exit__()
            raise
        return self

    def _watch(self):
        deadline = time.monotonic() + self.timeout
        while not self.closed.wait(0.2):
            if self.cancel.is_set() or time.monotonic() >= deadline:
                self.proc.kill()
                return

    def __exit__(self, *_):
        self.closed.set()
        self.watch.join(1)
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)
        self.proc.stdout.close()

    def call(self, method, params):
        if method not in self.allowed or self.cancel.is_set():
            raise LibraryError("读取已取消或请求不受支持")
        self.seq += 1
        packet = {"method": method, "params": params}
        if method != "initialized":
            packet["id"] = self.seq
        self.proc.stdin.write((json.dumps(packet) + "\n").encode())
        self.proc.stdin.flush()
        if method == "initialized":
            return
        while not self.cancel.is_set():
            raw = self.proc.stdout.readline(MAX_REPLY + 1)
            if not raw or len(raw) > MAX_REPLY:
                raise LibraryError("Codex 历史读取超时、中断或单页过大。未改动已有记录。")
            line = json.loads(raw)
            if line.get("id") != self.seq or "method" in line:
                continue
            if "error" in line or not isinstance(line.get("result"), dict):
                raise LibraryError(f"本机 Codex 无法读取 {method}，请检查登录状态与版本")
            return line["result"]
        raise LibraryError("读取已取消")


def pages(client, method, params, count):
    rows = []
    params = dict(params)
    for _ in range(count):
        value = client.call(method, params)
        batch = value.get("data")
        if not isinstance(batch, list):
            raise LibraryError("本机 Codex 历史格式不兼容")
        rows.extend(batch)
        if not value.get("nextCursor"):
            return rows, False
        params = {**params, "cursor": value["nextCursor"]}
    return rows, True


def evidence_for(items, known, project):
    hints = {}
    failures = 0
    texts = []

    def note(raw, kind, cwd, headers=None):
        if not isinstance(raw, str) or not raw:
            return
        # Treat paths from history as strings only. Never open them or resolve network paths.
        path = clean_path(raw)
        if not path.is_absolute():
            path = Path(cwd) / path
        path = Path(location(path))
        for directory in path.parents:
            key = str(directory)
            if key not in known:
                continue
            rel = path.relative_to(directory)
            if (
                kind == READ
                and rel.as_posix().casefold() == "skill.md"
                and headers is not None
                and known[key][0].casefold() not in headers
            ):
                return
            if kind == READ and rel.as_posix().casefold() != "skill.md":
                if rel.parts[0].casefold() not in {
                    "assets",
                    "templates",
                    "reference",
                    "references",
                    "scripts",
                }:
                    return
                kind = RESOURCE
            elif kind == SCRIPT and rel.parts[0].casefold() != "scripts":
                return
            elif kind == REQUEST and rel.as_posix().casefold() != "skill.md":
                return
            hints[key, kind] = Evidence(known[key][0], key, kind)
            return

    for item in items:
        typ = item.get("type")
        if typ == "userMessage":
            for part in item.get("content", []):
                if part.get("type") == "text":
                    text = part.get("text", "")
                    if not text.lstrip().startswith("<send_user_message_question_reply>"):
                        texts.append(text)
                elif part.get("type") == "skill":
                    name = part.get("name", "")
                    note(part.get("path"), REQUEST, project)
                    if name and not any(
                        e.name == name and e.kind == REQUEST for e in hints.values()
                    ):
                        hints[name, REQUEST] = Evidence(brief(name), "", REQUEST)
        if typ not in {"commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall"}:
            continue
        if (
            item.get("status") == "failed"
            or item.get("success") is False
            or item.get("exitCode") not in (None, 0)
        ):
            failures += 1
            continue
        if typ != "commandExecution" or item.get("status") != "completed":
            continue
        cwd = item.get("cwd") or project
        for action in item.get("commandActions") or []:
            if action.get("type") == "read" and not HEADER_ONLY.search(
                shell_text(action.get("cmd") or item.get("command"))
            ):
                note(action.get("path"), READ, cwd)
        note(item.get("scriptPath"), SCRIPT, cwd)
        for path, kind, names in literal_evidence(item):
            note(path, kind, cwd, names)
    text = " ".join(texts).strip()
    names = {x[0] for x in known.values()}
    for name in re.findall(r"(?<![\w$])\$([a-z][\w-]{1,79})\b", text):
        if name in names and not any(e.name == name for e in hints.values()):
            hints[name, MENTION] = Evidence(name, "", MENTION)
    return text, list(hints.values()), failures


def convert(thread, turn, items, known, project, truncated=False):
    stamp = int(turn.get("completedAt") or 0)
    if not stamp or turn.get("status") not in DONE:
        return None
    text, evidence, failures = evidence_for(items, known, project)
    if not text and not evidence:
        return None
    start = int(turn.get("startedAt") or 0)
    ms = turn.get("durationMs")
    return Task(
        thread,
        turn["id"],
        stamp,
        brief(text) or "指定技能",
        turn["status"],
        evidence,
        max(0, int(ms / 1000)) if ms is not None else None,
        failures,
        bool(CORRECTION.search(text[:150])),
        started=start,
        incomplete=truncated,
        checks=check_signals(items),
    )


def collect(client, store, known, previous, cancel, *, now=None, automatic=False):
    """Bound each pass. Cursor marks advance only after complete, uncancelled collection."""
    now = int(now or time.time())
    scope = store.scope
    project = store.project
    sources = ["cli", "vscode", "appServer"]
    threads, more = pages(
        client,
        "thread/list",
        {
            "cwd": str(project),
            "limit": 20,
            "sortKey": "updated_at",
            "sortDirection": "desc",
            "archived": False,
            "sourceKinds": sources,
            "currentAccountOnly": True,
        },
        2,
    )
    cursors = store.cursors()
    attempts = store.attempts()
    attempted = set()
    seen, tasks = {}, []
    limited = set()
    checked = 0
    unfinished = 0
    pending = {}
    for thread in threads:
        tid = thread["id"]
        updated = int(thread.get("updatedAt") or 0)
        if (
            not updated
            or updated < now - 30 * 86400
            or thread.get("ephemeral")
            or thread.get("parentThreadId")
            or thread.get("forkedFromId")
            or thread.get("source") not in sources
            or location(clean_path(thread.get("cwd", ""))) != scope
        ):
            continue
        active = (thread.get("status") or {}).get("type") == "active" or updated > now - 120
        if active and automatic:
            return "项目近期有活动，稍后再检查"
        if cursors.get(tid, 0) < updated:
            pending[tid] = (thread, updated, active)
    # An unavailable log or a live thread must not starve the rest of the project.
    for tid in sorted(pending, key=lambda k: attempts.get(k, 0)):
        thread, updated, active = pending[tid]
        if checked >= (3 if automatic else 10) or len(tasks) >= 60:
            more = True
            break
        # Some hosts advertise thread/items/list in the schema but reject it at runtime.
        turns, older = pages(
            client,
            "thread/turns/list",
            {
                "threadId": tid,
                "itemsView": "full",
                "sortDirection": "desc",
                "limit": 4,
            },
            8,
        )
        more |= older
        attempted.add(tid)
        checked += 1
        # A private reader can label the currently running turn "interrupted".
        # A terminal status without an end timestamp is not a completion.
        missing_end = sum(t.get("status") not in DONE or not t.get("completedAt") for t in turns)
        if missing_end and automatic:
            return "项目有进行中的任务，稍后再检查"
        unfinished += missing_end
        eligible = {
            t["id"]
            for t in turns
            if t.get("status") in DONE and now - 30 * 86400 <= int(t.get("completedAt") or 0) <= now
        }
        supplement = local_events(thread, scope, eligible, cancel)
        sequence = []
        partial = False
        for turn in reversed(turns):
            if turn["id"] not in eligible:
                continue
            if turn.get("itemsView") != "full" or not isinstance(turn.get("items"), list):
                raise LibraryError("Codex 没有返回完整轮次，已保留原记录")
            events = supplement.get(turn["id"], {})
            items = merge_commands(turn["items"], events.get("commands"))
            task = convert(tid, turn, items, known, project)
            if task:
                task.usage = events.get("tokens") or None
                task.cached_input = events.get("cached_input")
                if thread.get("path") and not events.get("complete"):
                    partial = True
                    limited.add(task.key)
                    task.incomplete = True
                sequence.append(task)
        tasks.extend(sequence)
        if not active and not missing_end and not partial:
            seen[tid] = updated
    if cancel.is_set():
        raise LibraryError("读取已取消")
    message = f"检查 {checked} 个会话 · 读取 {len(tasks)} 轮"
    if unfinished:
        message += f" · 跳过 {unfinished} 轮未结束任务"
    if more:
        message += " · 仅覆盖部分历史"
    if limited:
        message += f" · {len(limited)} 轮本地证据不足，已有记录保留"
    # A batch limit can defer an already listed session. A new revision, a
    # different rollout, or a live thread must not inherit that observation.
    sessions = {
        tid: key_for(tid, str(updated), thread["source"], str(thread.get("path") or ""))
        for tid, (thread, updated, active) in pending.items()
        if not active
    }
    store.ingest(
        tasks,
        seen,
        known,
        previous,
        message,
        now,
        limited=limited,
        attempted=attempted,
        sessions=sessions,
    )
    return message
