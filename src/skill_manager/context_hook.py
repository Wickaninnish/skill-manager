"""Standalone, optional Codex hook. No Qt, no subprocesses, no network, no prompt logs."""

import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from itertools import islice
from pathlib import Path
from urllib.parse import quote


def _local_io(path):
    """This file also runs by itself under python -I, without the desktop package."""
    if (
        os.name == "nt"
        and path.is_absolute()
        and not path.drive.startswith("\\\\")
        and ".." not in path.parts
        and len(str(path).encode("utf-16-le", "surrogatepass")) >= 2 * 248
    ):
        return Path("\\\\?\\" + str(path))
    return path


def database_uri(path):
    """Keep the SQLite mode separate from every character of the physical name."""
    physical = _local_io(path)
    if physical != path:
        # Path.as_uri() mistakes the '?' in a Win32 extended prefix for a host.
        return "file:" + quote(str(physical), safe="")
    return path.as_uri()


def normalized(text):
    text = " ".join(text.casefold().split())
    return re.sub(r"(?<=[\u4e00-\u9fff]) | (?=[\u4e00-\u9fff])", "", text)


# Match the action being declined. Adjacent phrases can make a different request.
ZH_NO = (
    r"(?:不要求|不需要|不希望|不要|不用|无需|不必|不是|取消|(?<![识区类分特个级性])别|"
    r"不再|停止|禁止|跳过|勿|不)"
)
EN_NO = r"\b(?:do not|don['’]t|no(?: need to)?|skip|never|without)\b"
NEGATION = re.compile(ZH_NO + "|" + EN_NO)
NEGATED_PREFIX = re.compile(
    rf"(?:{ZH_NO}(?:你|我们|帮我|为我|再|去|先|主动|自动|进行|执行|使用|做|调用|启用|"
    r"运行|生成|写|撰写|编写|创建|输出|提供|制作|整理|发送|提交|发布){0,5}"
    rf"|{EN_NO}(?: (?:run|use|do|start|write|create|generate|send|publish|the|a|an|any)){{0,4}} ?)"
    r"""["'「“《]?$"""
)
NEGATED_SUFFIX = re.compile(
    r"""^["'」”》]?(?:这次|本次|今天|暂时|先|现在){0,2}"""
    r"(?:不需要|不要|不用|不做|不写|不生成|取消|跳过|免了)(?:了|吧)?(?=$|[，。；！？,.;!?\s])"
)
PART_OF_WORD = re.compile(r"[a-z0-9_]")


def words(text):
    result = set()
    for word in re.findall(r"[a-z][a-z0-9_-]+|[\u4e00-\u9fff]+", text):
        if word[0] >= "\u4e00":
            result.update(word[i : i + 2] for i in range(len(word) - 1))
        else:
            result.add(word)
    return result


def _score(trigger, prompt, vocabulary=None):
    if len(trigger) < 3:
        return 0
    if trigger in prompt:
        # A substring of an identifier or an explicitly negated request is not a match.
        for match_ in re.finditer(re.escape(trigger), prompt):
            start, end = match_.span()
            if start and PART_OF_WORD.match(prompt[start - 1]) and PART_OF_WORD.match(trigger[0]):
                continue
            if (
                end < len(prompt)
                and PART_OF_WORD.match(prompt[end])
                and PART_OF_WORD.match(trigger[-1])
            ):
                continue
            if NEGATED_PREFIX.search(prompt[max(0, start - 60) : start]):
                continue
            if NEGATED_SUFFIX.match(prompt[end : end + 26]):
                continue
            return 1.0
        return 0
    # Do not turn an opposite instruction into a match via word overlap.
    if NEGATION.search(prompt) or re.search(
        r"不|禁止|仅|只读|只讨论|\b(?:not|never|only|no|without)\b", trigger
    ):
        return 0
    a, b = words(trigger), vocabulary if vocabulary is not None else words(prompt)
    common = len(a & b)
    return common / len(a) if common >= 3 and common >= 0.75 * len(a) else 0


def score(trigger, prompt):
    return _score(normalized(trigger), normalized(prompt[:3000]))


def match(rows, prompt):
    text = normalized(prompt[:3000])
    if not text:
        return []
    vocabulary = words(text)
    active = (r for r in rows if r["state"] == "已采用" and not r.get("event"))
    ranked = []
    scores = {}
    for row in islice(active, 200):
        if row["kind"] not in ("技能推荐", "项目经验"):
            continue
        trigger = normalized(row["trigger"])
        if trigger not in scores:
            scores[trigger] = _score(trigger, text, vocabulary)
        if scores[trigger]:
            ranked.append((scores[trigger], row))
    picked = []
    for _, row in sorted(ranked, key=lambda pair: pair[0], reverse=True):
        if row["kind"] == "技能推荐":
            stamp = source_stamp(row.get("path", ""))
            if not stamp or row.get("source_stamp", stamp) != stamp:
                continue
        picked.append(row)
        if len(picked) == 2:
            break
    return picked


def source_stamp(path):
    if not live_path(path, skill=True):
        return None
    try:
        info = _local_io(Path(path) / "SKILL.md").stat()
        return [info.st_ino, info.st_size, info.st_mtime_ns]
    except OSError:
        return None


def live_path(value, *, skill=False):
    """Check a previously reviewed local path without reading any skill content."""
    try:
        if not value or value.startswith(("\\\\", "//")) or "\x00" in value:
            return False
        path = Path(value)
        if not path.is_absolute() or not _local_io(path).is_dir() or path.resolve() != path:
            return False
        if skill:
            doc = path / "SKILL.md"
            return _local_io(doc).is_file() and doc.resolve() == doc
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def render(selected):
    if not selected:
        return ""
    note = "项目中已审阅的经验，仅供参考。以用户本次要求为准，先确认适用性和技能可用性。"
    lines = []
    for row in selected:
        line = row["advice"][:250]
        if row["kind"] == "技能推荐" and row.get("path"):
            line += "  选定来源 " + row["path"][:240]
        lines.append("· " + line)
    return note + "\n" + "\n".join(lines)


def context(rows, prompt):
    return render(match(rows, prompt))


def record(uri, scope, event, hits=()):
    """Optional counters. Busy databases must not delay or block a Codex turn."""
    tid = event.get("turn_id", "")
    if not re.fullmatch("[a-zA-Z0-9_-]{1,90}", tid):
        return
    usage = (
        (event.get("token_usage") or {})
        if event.get("hook_event_name") == "PostModelRequest"
        else {}
    )
    total = usage.get("total_tokens", usage.get("totalTokens"))
    if type(total) is not int or not 0 < total <= 10**9:
        total = None
    if not hits and total is None:
        return
    try:
        with closing(sqlite3.connect(uri + "?mode=rw", uri=True, timeout=0.02)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if (
                total is not None
                and db.execute(
                    "SELECT 1 FROM recording_paused WHERE project=?", (scope,)
                ).fetchone()
            ):
                return
            if hits:
                # A project clear/revocation may have raced the read-only match.
                if not all(
                    db.execute(
                        "SELECT 1 FROM decisions WHERE id=? AND project=? AND state='已采用'",
                        (identity, scope),
                    ).fetchone()
                    for identity in hits
                ):
                    return
            db.execute(
                """INSERT INTO observations(project,turn,hits,tokens) VALUES (?,?,?,?)
                ON CONFLICT(project,turn) DO UPDATE SET
                hits=COALESCE(excluded.hits,observations.hits),
                tokens=CASE WHEN excluded.tokens IS NULL THEN observations.tokens
                         ELSE COALESCE(observations.tokens,0)+excluded.tokens END""",
                (scope, tid, json.dumps(hits) if hits else None, total),
            )
            db.execute(
                """DELETE FROM observations WHERE project=? AND rowid NOT IN
                (SELECT rowid FROM observations WHERE project=? ORDER BY rowid DESC LIMIT 1000)""",
                (scope, scope),
            )
    except sqlite3.Error:
        pass


def respond(database, scope, event):
    if os.path.normcase(os.path.normpath(event.get("cwd", ""))) != scope or not live_path(scope):
        return
    path = Path(database).absolute()
    if not _local_io(path).is_file() or path.resolve() != path:
        return
    uri = database_uri(path)
    if event.get("hook_event_name") == "PostModelRequest":
        record(uri, scope, event)
        return
    if event.get("hook_event_name") != "UserPromptSubmit" or not event.get("prompt"):
        return
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True, timeout=0.05)) as db:
        rows = [
            dict(json.loads(row[0]), state="已采用", id=row[1])
            for row in db.execute(
                """SELECT body,id FROM decisions WHERE project=? AND state='已采用' AND event IS NULL
               ORDER BY id DESC LIMIT 200""",
                (scope,),
            )
        ]
    selected = match(rows, event["prompt"])
    message = render(selected)
    if message:
        record(uri, scope, event, [r["id"] for r in selected])
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": message,
            }
        }


def main():
    try:
        raw = sys.stdin.buffer.read(262145)
        if len(raw) > 262144:
            return
        event = json.loads(raw)
        reply = respond(sys.argv[1], sys.argv[2], event)
        if reply:
            print(json.dumps(reply, ensure_ascii=True))
    except Exception:
        # Failure must never block the user's turn or echo private input.
        return


if __name__ == "__main__":
    main()
