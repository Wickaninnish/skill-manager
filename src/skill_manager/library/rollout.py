"""Optional local evidence for terminal turns whose stored tool items Codex omitted.

The app-server chooses the conversation. Do not search session directories, trust arbitrary
paths from messages or interpret scripts. Unknown formats produce no additional evidence.
"""

import json
import os
import re
from collections import defaultdict
from pathlib import Path

from .availability import clean_path
from .learning import location
from .packages import linked
from .skill_commands import HEADER_NAME, shell_text

# A long-running thread can exceed a hundred MiB, mostly large tool outputs.
# Verify the header first, then bound the work to the tail containing recent turns.
MAX_SPAN = 128 * 1024 * 1024
MAX_LINE = 2 * 1024 * 1024
# Only trust a known envelope at the beginning of an overlong record. Text inside
# a message or command output must never be interpreted as another JSONL event.
ENVELOPE = re.compile(
    rb'^\s*\{\s*(?:"timestamp"\s*:\s*"[^"\\]*"\s*,\s*)?'
    rb'"type"\s*:\s*"(response_item|event_msg)"\s*,\s*"payload"\s*:\s*\{\s*'
    rb'"type"\s*:\s*"([a-z_]+)"\s*[,}]'
)
TEXT_ONLY = {
    (b"response_item", b"message"),
    (b"response_item", b"reasoning"),
    (b"event_msg", b"user_message"),
    (b"event_msg", b"agent_message"),
    (b"event_msg", b"agent_reasoning"),
}
MESSAGE_ITEM = re.compile(
    rb'\s*(?:"(?:thread_id|turn_id)"\s*:\s*"[^"\\]*"\s*,\s*)*'
    rb'"item"\s*:\s*\{\s*"type"\s*:\s*"(?:AgentMessage|UserMessage|Reasoning)"\s*[,}]'
)


def local_events(thread, scope, allowed, cancel):
    if not thread.get("path") or not allowed:
        return {}
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        base = home / "sessions"
        path = clean_path(thread["path"])
        tid = thread["id"]
        if (
            not path.is_absolute()
            or not path.is_relative_to(base)
            or not re.fullmatch(r"[a-f0-9-]{32,36}", tid, re.I)
            or not path.name.startswith("rollout-")
            or not path.name.endswith("-" + tid + ".jsonl")
            or ".." in path.parts
            or linked(path)
            or path.resolve() != path
            or not path.is_file()
        ):
            return {}
        with path.open("rb") as stream:
            first = json.loads(stream.readline(MAX_LINE))
            header = first["payload"]
            if (
                first.get("type") != "session_meta"
                or header.get("id") != tid
                or location(clean_path(header["cwd"])) != scope
            ):
                return {}
            offset = os.fstat(stream.fileno()).st_size - MAX_SPAN
            if offset > stream.tell():
                stream.seek(offset - 1)
                stream.readline(MAX_LINE)
            return extract(stream, allowed, cancel)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError):
        return {}


def remember(commands, key, item, *, fallback=False):
    """A failed command is never promoted by a second representation of its call."""
    previous = commands.get(key)
    if previous:
        if previous["status"] == "failed" or (fallback and item["status"] != "failed"):
            return
        for field in ("command", "cwd", "commandActions", "aggregatedOutput"):
            if not item.get(field) and previous.get(field):
                item[field] = previous[field]
    commands[key] = item


def recorded_command(item):
    """Decode a single terminal item without letting malformed fields escape its turn."""
    code = item.get("exit_code")
    status = "failed" if item.get("success") is False else item.get("status", "completed")
    cwd = item.get("cwd")
    parsed = item.get("parsed_cmd") or []
    if (
        status not in ("completed", "failed")
        or (type(code) is not int and status != "failed")
        or (cwd is not None and not isinstance(cwd, str))
        or not isinstance(parsed, list)
        or not all(isinstance(action, dict) for action in parsed)
    ):
        return None
    actions = [
        dict(type="read", path=a["path"])
        for a in parsed
        if a.get("type") == "read" and isinstance(a.get("path"), str)
    ]
    cmd = command(shell_text(item.get("command")), code, cwd, actions)
    output = item.get("aggregated_output")
    if isinstance(output, str) and "skill.md" in cmd["command"].casefold():
        # For multi-file reads only the front matter names are needed.
        cmd["aggregatedOutput"] = "\n".join(
            "name: " + name for name in HEADER_NAME.findall(output[:262144])[:256]
        )
    elif isinstance(output, str) and output.strip():
        cmd["aggregatedOutput"] = "…"
    if status == "failed":
        cmd["status"] = "failed"
    return cmd


def extract(stream, allowed, cancel):
    current = None
    events = defaultdict(lambda: {"commands": {}, "tokens": 0, "complete": False})
    calls = {}
    totals = set()
    remaining = MAX_SPAN
    waiting = set(allowed)
    incomplete = set()
    while waiting and remaining and not cancel.is_set():
        line = stream.readline(min(remaining, MAX_LINE))
        remaining -= len(line)
        if not line:
            break
        if not line.endswith(b"\n"):
            prefix = line[:1024]
            envelope = ENVELOPE.match(prefix)
            text_only = envelope and (
                envelope.groups() in TEXT_ONLY
                or envelope.groups() == (b"event_msg", b"item_completed")
                and MESSAGE_ITEM.match(prefix, envelope.end())
            )
            if not text_only:
                if current in waiting:
                    incomplete.add(current)
                # A command cannot start another turn. Unrecognised records may.
                if not envelope or envelope[2] not in {
                    b"item_completed",
                    b"exec_command_end",
                    b"function_call",
                    b"function_call_output",
                }:
                    current = None
                    calls.clear()
            while line and remaining and not line.endswith(b"\n") and not cancel.is_set():
                line = stream.readline(min(remaining, MAX_LINE))
                remaining -= len(line)
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            if current in waiting:
                incomplete.add(current)
            current = None
            calls.clear()
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("payload"), dict):
            if current in waiting:
                incomplete.add(current)
            current = None
            calls.clear()
            continue
        typ = entry.get("type")
        if typ not in ("event_msg", "turn_context", "response_item"):
            continue
        data = entry["payload"]
        kind = data.get("type")
        if typ == "turn_context" or (typ == "event_msg" and kind == "task_started"):
            next_turn = data.get("turn_id")
            if current != next_turn:
                calls.clear()
                current = next_turn if isinstance(next_turn, str) else None
            continue
        if data.get("turn_id", current) != current:
            continue
        if not isinstance(kind, str):
            if current in waiting:
                incomplete.add(current)
            current = None
            calls.clear()
            continue
        if typ == "event_msg" and kind in {"task_complete", "turn_aborted"}:
            if current in waiting:
                events[current]["complete"] = current not in incomplete
                waiting.discard(current)
            current = None
            calls.clear()
            continue
        key = data.get("call_id")
        if typ == "event_msg" and kind == "token_count":
            info = data.get("info") or {}
            if not isinstance(info, dict):
                continue
            cumulative = info.get("total_token_usage") or {}
            usage = info.get("last_token_usage") or {}
            if not isinstance(cumulative, dict) or not isinstance(usage, dict):
                continue
            total = cumulative.get("total_tokens")
            last = usage.get("total_tokens")
            if (
                type(total) is int
                and type(last) is int
                and total not in totals
                and 0 < last <= total
            ):
                totals.add(total)
                # The first event of a selected turn may repeat the final usage of
                # a preceding, unselected turn. Learn that baseline without storing it.
                if current not in waiting:
                    continue
                event = events[current]
                event["tokens"] += last
                cached = usage.get("cached_input_tokens")
                old = event.get("cached_input", 0)
                if type(cached) is int and 0 <= cached <= last and old is not None:
                    event["cached_input"] = old + cached
                else:
                    event["cached_input"] = None
        elif current not in waiting:
            continue
        elif typ == "event_msg" and kind in {"exec_command_end", "item_completed"}:
            item = data
            if kind == "item_completed":
                item = data.get("item")
                if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                    incomplete.add(current)
                    continue
                if item.get("type") != "CommandExecution":
                    continue
                key = item.get("id")
            cmd = recorded_command(item)
            if not isinstance(key, str) or not key or cmd is None:
                incomplete.add(current)
                continue
            remember(events[current]["commands"], key, cmd)
        elif (
            typ == "response_item"
            and kind == "function_call"
            and isinstance(key, str)
            and key
            and data.get("name")
            in (
                "shell_command",
                "exec_command",
                "functions.exec_command",
                "functions.shell_command",
            )
        ):
            try:
                args = json.loads(data.get("arguments", ""))
                cmd = args.get("cmd") or args.get("command")
                cwd = args.get("workdir")
                if (
                    isinstance(cmd, str)
                    and len(cmd) < 4096
                    and (cwd is None or isinstance(cwd, str))
                ):
                    calls[key] = (cmd, cwd)
            except (ValueError, TypeError, AttributeError, RecursionError):
                continue
        elif (
            typ == "response_item"
            and kind == "function_call_output"
            and isinstance(key, str)
            and key in calls
        ):
            out = data.get("output")
            if not isinstance(out, str):
                continue
            m = re.match(r"^(?:Exit code:\s*|Process exited with code\s+)(-?\d{1,10})\s*\r?\n", out)
            if m:
                text, cwd = calls[key]
                remember(
                    events[current]["commands"],
                    key,
                    command(text, int(m[1]), cwd, []),
                    fallback=True,
                )
    return events


def merge_commands(items, recorded):
    """Join once per call ID. A failure in any terminal representation wins."""

    def failed(item):
        return (
            item.get("status") == "failed"
            or item.get("success") is False
            or item.get("exitCode") not in (None, 0)
        )

    merged = []
    positions = {}
    for item in items:
        key = item.get("id")
        if item.get("type") == "commandExecution" and isinstance(key, str) and key:
            if key in positions:
                index = positions[key]
                previous = merged[index]
                if not failed(previous) and (failed(item) or previous.get("status") != "completed"):
                    merged[index] = item
                continue
            positions[key] = len(merged)
        merged.append(item)
    for key, local in (recorded or {}).items():
        if key not in positions:
            merged.append(local)
            continue
        index = positions[key]
        item = merged[index]
        if item.get("status") == "completed" and not failed(item):
            merged[index] = {
                **item,
                "command": local.get("command") or item.get("command"),
                "cwd": item.get("cwd") or local.get("cwd"),
                "commandActions": local.get("commandActions") or item.get("commandActions"),
                "aggregatedOutput": local.get("aggregatedOutput") or item.get("aggregatedOutput"),
                "exitCode": local["exitCode"],
                "status": local["status"],
            }
    return merged


def command(text, code, cwd, actions):
    return dict(
        type="commandExecution",
        command=text,
        cwd=cwd,
        commandActions=actions,
        status="completed" if code == 0 else "failed",
        exitCode=code,
    )
