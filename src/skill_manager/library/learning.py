"""The consent boundary is one project. This database contains no transcripts or commands."""

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path

from ..context_hook import database_uri, source_stamp
from .data_path import learning_database
from .experience import (
    CREATE,
    FEEDBACK,
    IMPROVE,
    ROUTE,
    SKIP,
    STRONG,
    UNKNOWN,
    Task,
    brief,
    change_snapshots,
    link_corrections,
    proposals,
)
from .manager import effective_undos
from .packages import LibraryError, inspect, key_for, linked
from .paths import long_path
from .projects import project_key
from .storage import destination

# Version only the read cursors. Older desktop builds may still share this database.
CURSOR_PREFIX = "v3:"
ATTEMPT_PREFIX = "retry-v3:"


def location(path):
    return os.path.normcase(os.path.normpath(str(path)))


def sources(rows, roots):
    result = {}
    for row in rows:
        for rid, leaf in row.targets.items():
            if row.status[rid] in ("离线", "已停用", "已缺失", "需检查"):
                continue
            path = Path(roots[rid]["path"]) / leaf
            pkg, _ = row.copies.get(rid, (row.pkg, ""))
            if pkg.digest:
                result[location(path)] = (pkg.name, pkg.version, pkg.digest)
        if row.observed == "项目发现" and row.pkg.digest:
            result[location(row.folder)] = (row.pkg.name, row.pkg.version, row.pkg.digest)
    return result


def writable_source(row):
    return bool(
        row
        and not row.readonly
        and not row.observed
        and row.pkg.digest
        and row.targets
        and all(s in {"已同步", "原地"} for s in row.status.values())
    )


def destinations(rows, roots):
    return {
        location(Path(roots[k]["path"]) / leaf): row
        for row in rows
        for k, leaf in row.targets.items()
        if k in roots
    }


def routable(snapshot, project):
    snap = snapshot.for_project(project)
    if snap.warning:
        return {}
    return {
        location(path): snap.names[path].casefold()
        for path, on in snap.entries.items()
        if on and path in snap.names
    }


def suggestions(tasks, available, records, rows, targets, routes):
    """Show historical use regardless of current availability, but offer viable edits only."""
    handled = {
        key
        for r in records
        if r["state"] != "已撤回"
        for key in (r["proposal"], r.get("source_key"))
    }
    existing = {r.pkg.name.casefold() for r in rows}
    return [
        p
        for p in proposals(tasks, available)
        if p.key not in handled
        and (p.kind != ROUTE or routes.get(p.path) == p.name.casefold())
        and (p.kind != IMPROVE or writable_source(targets.get(p.path)))
        and (p.kind != CREATE or not p.name or p.name.casefold() not in existing)
    ]


def _slot(write):
    return key_for(write["root"], os.path.normcase(write["leaf"]))


def _library_writes(folder, after):
    """Read only the writes since the preceding batch, including restores."""
    path = folder / "library.db"
    if linked(path) or linked(folder) or folder.resolve() != folder.absolute():
        raise LibraryError("技能库位置已变化")
    if not long_path(path).exists():
        # A standalone learning store can have an external catalog and no library.
        return -1, {}
    latest = {}
    uri = database_uri(path.absolute()) + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as library:
        library.execute("BEGIN")
        end = library.execute("SELECT COALESCE(MAX(id),0) FROM history").fetchone()[0]
        if after is not None:
            for event, body in library.execute(
                "SELECT id,body FROM history WHERE id>? ORDER BY id DESC", (after,)
            ):
                for write in json.loads(body)["files"]:
                    latest.setdefault(_slot(write), event)
    return end, latest


def _read_changes(lib, record):
    """Read the exact targets of the committed change, never a path supplied by a task."""
    events = lib.history()
    if not events or record["event"] != events[0]["id"]:
        return {}
    event = events[0]
    _, expected = change_snapshots(record, event)
    if not expected:
        return {}
    observed = {}
    for write in event["files"]:
        path = destination(lib.roots[write["root"]], write["leaf"])
        package = inspect(path)
        if write["new"] != expected or package.digest != expected or package.name != record["name"]:
            return {}
        version = key_for(package.name, package.version, package.digest)
        observed[location(path)] = (_slot(write), version)
    if record["kind"] == IMPROVE and record["path"] not in observed:
        return {}
    return observed


def _source_slot(path):
    # The same root and leaf keys as Library.register and _slot. Do not resolve
    # paths supplied by history, or reopen the source while saving a scan.
    folder = Path(path)
    return key_for(key_for("root", location(folder.parent)), os.path.normcase(folder.name))


class Learning:
    def __init__(self, folder, project):
        self.project = Path(project).resolve()
        self.scope = project_key(self.project)
        self.path = Path(folder) / "learning.db"
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(
                    project TEXT PRIMARY KEY, automatic INTEGER DEFAULT 0, checked INTEGER DEFAULT 0,
                    versions TEXT DEFAULT '{}', message TEXT DEFAULT '', generation INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS tasks(
                    project TEXT, id TEXT, stamp INTEGER, body TEXT, feedback TEXT,
                    PRIMARY KEY(project,id));
                CREATE TABLE IF NOT EXISTS task_details(
                    project TEXT, id TEXT, revision TEXT, cached_input INTEGER,
                    PRIMARY KEY(project,id));
                CREATE TABLE IF NOT EXISTS examined(
                    project TEXT, thread TEXT, updated INTEGER, PRIMARY KEY(project,thread));
                CREATE TABLE IF NOT EXISTS scan_state(
                    project TEXT PRIMARY KEY, generation INTEGER, event INTEGER, windows TEXT);
                CREATE TABLE IF NOT EXISTS observations(
                    project TEXT, turn TEXT, hits TEXT, tokens INTEGER, PRIMARY KEY(project,turn));
                CREATE TABLE IF NOT EXISTS recording_paused(project TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS review_settings(
                    project TEXT PRIMARY KEY, daily INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS reviews(
                    project TEXT, proposal TEXT, fingerprint TEXT, result TEXT, at INTEGER,
                    PRIMARY KEY(project,proposal));
                CREATE TABLE IF NOT EXISTS review_sources(
                    project TEXT, proposal TEXT, fingerprint TEXT, origin TEXT, context TEXT,
                    PRIMARY KEY(project,proposal));
                CREATE TABLE IF NOT EXISTS acceptance(
                    project TEXT, decision INTEGER, results TEXT, PRIMARY KEY(project,decision));
                CREATE TABLE IF NOT EXISTS change_anchors(
                    project TEXT, source TEXT, slot TEXT, version TEXT, at INTEGER,
                    decision INTEGER, event INTEGER, PRIMARY KEY(project,source));
                CREATE TABLE IF NOT EXISTS review_budget(
                    project TEXT, day TEXT, count INTEGER, PRIMARY KEY(project,day));
                CREATE TABLE IF NOT EXISTS review_attempts(
                    project TEXT, day TEXT, fingerprint TEXT, PRIMARY KEY(project,day,fingerprint));
                CREATE TABLE IF NOT EXISTS feedback_notes(
                    project TEXT, id TEXT, note TEXT, PRIMARY KEY(project,id));
                CREATE TABLE IF NOT EXISTS decisions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, proposal TEXT,
                    at INTEGER, state TEXT, body TEXT, event INTEGER);
                CREATE INDEX IF NOT EXISTS chronological ON tasks(project,stamp);
            """)
            db.execute("INSERT OR IGNORE INTO settings(project) VALUES (?)", (self.scope,))

    @contextmanager
    def db(self):
        db = sqlite3.connect(long_path(learning_database(self.path).absolute()), timeout=2)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def settings(self):
        with self.db() as db:
            return dict(
                db.execute("SELECT * FROM settings WHERE project=?", (self.scope,)).fetchone()
            )

    def enable(self, enabled):
        with self.db() as db:
            db.execute(
                "UPDATE settings SET automatic=?,generation=generation+1 WHERE project=?",
                (enabled, self.scope),
            )
            if not enabled:
                db.execute("DELETE FROM review_settings WHERE project=?", (self.scope,))

    def clear(self):
        with self.db() as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute(
                """UPDATE settings SET automatic=0, checked=0, versions='{}', message='',
                       generation=generation+1 WHERE project=?""",
                (self.scope,),
            )
            for table in (
                "tasks",
                "task_details",
                "examined",
                "scan_state",
                "decisions",
                "observations",
                "feedback_notes",
                "review_settings",
                "reviews",
                "review_sources",
                "acceptance",
                "change_anchors",
                "review_budget",
                "review_attempts",
            ):
                db.execute(f"DELETE FROM {table} WHERE project=?", (self.scope,))
            db.execute("INSERT OR IGNORE INTO recording_paused VALUES (?)", (self.scope,))

    def recording_paused(self):
        with self.db() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM recording_paused WHERE project=?", (self.scope,)
                ).fetchone()
            )

    def resume_recording(self):
        with self.db() as db:
            db.execute("DELETE FROM recording_paused WHERE project=?", (self.scope,))

    def cursors(self):
        with self.db() as db:
            return {
                thread.removeprefix(CURSOR_PREFIX): stamp
                for thread, stamp in db.execute(
                    "SELECT thread,updated FROM examined WHERE project=?", (self.scope,)
                )
                if thread.startswith(CURSOR_PREFIX)
            }

    def attempts(self):
        with self.db() as db:
            return {
                thread.removeprefix(ATTEMPT_PREFIX): generation
                for thread, generation in db.execute(
                    "SELECT thread,updated FROM examined WHERE project=?", (self.scope,)
                )
                if thread.startswith(ATTEMPT_PREFIX)
            }

    def anchor_change(self, lib, decision):
        """Provide a one-pass baseline only for approved, installed files read back now."""
        try:
            if lib.folder != self.path.parent.resolve():
                return 0
            with self.db() as db:
                row = db.execute(
                    """SELECT body,at,event FROM decisions WHERE project=? AND id=?
                       AND state='已采用' AND event IS NOT NULL""",
                    (self.scope, decision),
                ).fetchone()
            if not row:
                return 0
            observed = _read_changes(lib, {**json.loads(row["body"]), "event": row["event"]})
            if not observed:
                return 0
            at = max(row["at"], int(time.time()))
            with self.db() as db:
                # Prevent a pass started with pre-commit inventory from consuming this baseline.
                changed = db.execute(
                    """UPDATE settings SET generation=generation+1 WHERE project=?
                       AND EXISTS (SELECT 1 FROM decisions WHERE project=? AND id=?
                                   AND state='已采用' AND event=?)""",
                    (self.scope, self.scope, decision, row["event"]),
                )
                if not changed.rowcount:
                    return 0
                db.executemany(
                    "INSERT OR REPLACE INTO change_anchors VALUES (?,?,?,?,?,?,?)",
                    [
                        (self.scope, key_for(path), slot, version, at, decision, row["event"])
                        for path, (slot, version) in observed.items()
                    ],
                )
            return len(observed)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, sqlite3.Error):
            # The actual decision and rollback record are independent of this optional baseline.
            return 0

    def _observed_sources(self, db, current, versions, previous, last_event):
        """Earliest admissible start per unchanged source or approved installation."""
        anchors = {
            r["source"]: r
            for r in db.execute(
                """SELECT a.*, d.state, d.event AS approved FROM change_anchors a
                   LEFT JOIN decisions d ON d.project=a.project AND d.id=a.decision
                   WHERE a.project=?""",
                (self.scope,),
            )
        }
        db.execute("DELETE FROM change_anchors WHERE project=?", (self.scope,))
        if not current:
            return None, {}
        try:
            since = [a["event"] - 1 for a in anchors.values()]
            if last_event is not None:
                since.append(last_event)
            event, writes = _library_writes(self.path.parent, min(since, default=None))
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, sqlite3.Error):
            return None, {}

        old = json.loads(previous["versions"])
        observed = {}
        for path, package in current.items():
            source = key_for(path)
            if source in anchors:
                # Never fall back to a pre-change scan for a revoked or superseded write.
                a = anchors[source]
                if (
                    a["state"] == "已采用"
                    and a["approved"] == a["event"] == writes.get(a["slot"])
                    and a["version"] == versions[source]
                ):
                    observed[source] = (a["at"] + 1, a["decision"])
                continue
            if last_event is not None and (
                event < last_event
                or (last_event == -1 and event != -1)
                or (writes and writes.get(_source_slot(path), -1) > last_event)
            ):
                # A write followed by a restore can leave the same digest at both ends.
                continue
            if previous["checked"] > 0 and (
                old.get(source) == versions[source] or old.get(path) == list(package)
            ):
                observed[source] = (previous["checked"], None)
        return event, observed

    def _scan_windows(self, db, sessions, attempted, current, previous, now, versions):
        """Keep the original, closed observation interval for unprocessed sessions only.

        A window stores only session/source keys and lower time bounds, not paths,
        versions or messages. Each later scan must independently confirm the source
        against the preceding catalog, so a broken observation cannot be revived.
        """
        row = db.execute("SELECT * FROM scan_state WHERE project=?", (self.scope,)).fetchone()
        event, observed = self._observed_sources(
            db, current, versions, previous, row["event"] if row else None
        )
        if event is None:
            db.execute("DELETE FROM scan_state WHERE project=?", (self.scope,))
            return {}, {}
        pending = {key for tid, key in sessions.items() if tid not in attempted}
        retained, available = [], {}
        if (
            row
            and row["generation"] == previous["generation"]
            and row["windows"] != "[]"
            and observed
            and sessions
            and previous["checked"] <= now
        ):
            active = {
                r[0]
                for r in db.execute(
                    "SELECT id FROM decisions WHERE project=? AND state='已采用'", (self.scope,)
                )
            }
            for keys, end, bounds in json.loads(row["windows"]):
                # Intersect, never expand, a group's original scope and time range.
                bounds = {
                    source: (start, decision)
                    for source, (start, decision) in bounds.items()
                    if source in observed and (not decision or decision in active)
                }
                remaining = pending.intersection(keys)
                pending.difference_update(keys)
                if bounds and remaining:
                    retained.append((sorted(remaining), end, bounds))
                for key in keys:
                    available[key] = (end, bounds)
        if pending and observed and previous["checked"] <= now:
            retained.append((sorted(pending), now, observed))
        db.execute(
            "INSERT OR REPLACE INTO scan_state VALUES (?,?,?,?)",
            (self.scope, previous["generation"] + 1, event, json.dumps(retained)),
        )
        return observed, available

    def ingest(
        self,
        tasks,
        cursors,
        current,
        previous,
        message,
        now=None,
        *,
        limited=(),
        attempted=(),
        sessions=None,
    ):
        now = int(now or time.time())
        if previous["project"] != self.scope:
            raise LibraryError("学习设置或记录已变化，已放弃本次读取")
        # A before/after fingerprint does not need a catalog of every local path and name.
        versions = {key_for(path): key_for(*source) for path, source in current.items()}
        with self.db() as db:
            updated = db.execute(
                """UPDATE settings SET checked=?, versions=?, message=?,generation=generation+1
                   WHERE project=? AND generation=?""",
                (now, json.dumps(versions), message, self.scope, previous["generation"]),
            )
            if not updated.rowcount:
                raise LibraryError("学习设置或记录已变化，已放弃本次读取")
            sessions = sessions or {}
            observed, deferred = self._scan_windows(
                db, sessions, attempted, current, previous, now, versions
            )
            for t in tasks:
                prior = db.execute(
                    "SELECT body FROM tasks WHERE project=? AND id=?", (self.scope, t.key)
                ).fetchone()
                if prior:
                    if t.key in limited:
                        # Missing/truncated supplemental data cannot erase a prior complete read.
                        continue
                    before = Task.load(json.loads(prior[0]), UNKNOWN)
                    known = {(e.path, e.kind): e for e in before.evidence}
                    for e in t.evidence:
                        old_e = known.pop((e.path, e.kind), None)
                        if old_e and old_e.name == e.name:
                            e.version, e.digest = old_e.version, old_e.digest
                    # Recompute evidence for available sources. A legacy header inspection
                    # must not remain a skill use forever. Keep unavailable historical paths.
                    t.evidence.extend(e for e in known.values() if e.path and e.path not in current)
                # A current install alone cannot establish a historical version.
                for e in t.evidence:
                    package = current.get(e.path)
                    if (
                        not package
                        or e.digest
                        or (e.version and e.version != package[1])
                        or package[0] != e.name
                        or not 0 < t.started <= t.stamp <= now
                    ):
                        continue
                    source = key_for(e.path)
                    if source not in observed:
                        continue
                    start, decision = observed[source]
                    if start <= t.started and not decision:
                        e.version, e.digest = package[1:]
                        continue
                    if e.kind not in STRONG or t.incomplete or t.status != "completed":
                        continue
                    if start > t.started:
                        end, bounds = deferred.get(sessions.get(t.thread), (0, {}))
                        if (
                            t.thread not in cursors
                            or source not in bounds
                            or not bounds[source][0] <= t.started <= t.stamp <= end
                            or any(
                                other.kind in STRONG
                                and other.path != e.path
                                and other.name.casefold() == e.name.casefold()
                                for other in t.evidence
                            )
                        ):
                            continue
                    e.version, e.digest = package[1:]
                # Preserve the 1.0 task body while an older portable version may still run.
                content = asdict(t)
                content.pop("note")
                content["followup"] = ""
                cached = content.pop("cached_input")
                verified = content.pop("checks_verified")
                body = json.dumps(content, ensure_ascii=False)
                db.execute(
                    """INSERT INTO tasks VALUES (?,?,?,?,?) ON CONFLICT(project,id) DO UPDATE
                    SET body=excluded.body, stamp=excluded.stamp""",
                    (
                        self.scope,
                        t.key,
                        t.stamp,
                        body,
                        UNKNOWN,
                    ),
                )
                db.execute(
                    "INSERT OR REPLACE INTO task_details VALUES (?,?,?,?)",
                    (self.scope, t.key, key_for(body) if verified else "", cached),
                )
            db.executemany(
                "INSERT OR REPLACE INTO examined VALUES (?,?,?)",
                [(self.scope, CURSOR_PREFIX + k, v) for k, v in cursors.items()],
            )
            db.executemany(
                "INSERT OR REPLACE INTO examined VALUES (?,?,?)",
                [
                    (self.scope, ATTEMPT_PREFIX + k, previous["generation"] + 1)
                    for k in attempted
                    if k not in cursors
                ],
            )
            db.executemany(
                "DELETE FROM examined WHERE project=? AND thread=?",
                [(self.scope, ATTEMPT_PREFIX + k) for k in cursors],
            )
            db.execute(
                """DELETE FROM tasks WHERE project=? AND id NOT IN (
                    SELECT id FROM tasks WHERE project=? ORDER BY stamp DESC,id LIMIT 1000)""",
                (self.scope, self.scope),
            )
            db.execute(
                """DELETE FROM task_details WHERE project=? AND id NOT IN (
                   SELECT id FROM tasks WHERE project=?)""",
                (self.scope, self.scope),
            )
            db.execute(
                """DELETE FROM feedback_notes WHERE project=? AND id NOT IN (
                   SELECT id FROM tasks WHERE project=?)""",
                (self.scope, self.scope),
            )

    def tasks(self):
        with self.db() as db:
            observations = {
                r["turn"]: r
                for r in db.execute(
                    "SELECT turn,hits,tokens FROM observations WHERE project=?", (self.scope,)
                )
            }
            tasks = []
            for row in db.execute(
                """SELECT body,feedback,revision,cached_input,note FROM tasks
                   LEFT JOIN task_details USING(project,id)
                   LEFT JOIN feedback_notes USING(project,id)
                   WHERE project=? ORDER BY stamp DESC,id""",
                (self.scope,),
            ):
                t = Task.load(json.loads(row["body"]), row["feedback"])
                t.note = brief(row["note"] or "")
                t.checks_verified = row["revision"] == key_for(row["body"])
                if t.checks_verified:
                    t.cached_input = row["cached_input"]
                if t.turn in observations:
                    row = observations[t.turn]
                    t.hits = json.loads(row["hits"] or "[]")
                    # A partial Hook count must not replace or be added to the rollout.
                    if t.usage is None:
                        t.usage = row["tokens"]
                tasks.append(t)
            return link_corrections(tasks)

    def rate(self, key, feedback):
        if feedback not in FEEDBACK:
            raise LibraryError("请重新选择验收结果")
        with self.db() as db:
            if not db.execute(
                "UPDATE tasks SET feedback=? WHERE project=? AND id=?", (feedback, self.scope, key)
            ).rowcount:
                raise LibraryError("任务已移除")
            if feedback == SKIP:
                db.execute("DELETE FROM feedback_notes WHERE project=? AND id=?", (self.scope, key))

    def annotate(self, key, note):
        note = note.strip()
        if len(note) > 128 or brief(note) != note:
            raise LibraryError("请移除敏感信息、路径和多余空白，限一行 128 字。")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM tasks WHERE project=? AND id=? AND feedback!=?",
                (self.scope, key, SKIP),
            ).fetchone():
                raise LibraryError("任务已排除或移除")
            db.execute(
                "INSERT OR REPLACE INTO feedback_notes VALUES (?,?,?)", (self.scope, key, note)
            )

    def decide(self, proposal, state, event=None, key=None):
        body = asdict(proposal)
        if state == "已采用" and proposal.kind == ROUTE:
            body["source_stamp"] = source_stamp(proposal.path)
            if not body["source_stamp"]:
                raise LibraryError("无法核实推荐来源，请刷新后重选")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            identity = key or proposal.key
            if db.execute(
                """SELECT id FROM decisions WHERE project=? AND proposal=?
                          AND state IN ('已忽略','已采用')""",
                (self.scope, identity),
            ).fetchone():
                raise LibraryError("这条建议已处理，请刷新")
            cur = db.execute(
                "INSERT INTO decisions(project,proposal,at,state,body,event) VALUES(?,?,?,?,?,?)",
                (
                    self.scope,
                    identity,
                    int(time.time()),
                    state,
                    json.dumps(body, ensure_ascii=False),
                    event,
                ),
            )
            return cur.lastrowid

    def history(self):
        with self.db() as db:
            return [
                {**json.loads(r["body"]), **{k: r[k] for k in r.keys() if k != "body"}}
                for r in db.execute(
                    "SELECT * FROM decisions WHERE project=? ORDER BY id DESC", (self.scope,)
                )
            ]

    def active_prompts(self):
        with self.db() as db:
            return [
                {**json.loads(row["body"]), "state": "已采用", "id": row["id"]}
                for row in db.execute(
                    """SELECT body,id FROM decisions WHERE project=? AND state='已采用' AND event IS NULL
                       ORDER BY id DESC LIMIT 200""",
                    (self.scope,),
                )
            ]

    def retire(self, identity):
        with self.db() as db:
            if not db.execute(
                """UPDATE decisions SET state='已撤回' WHERE id=? AND project=?
                              AND state!='已撤回'""",
                (identity, self.scope),
            ).rowcount:
                raise LibraryError("记录已改变，请刷新")

    def refresh_history(self, events):
        undone = effective_undos(events)
        known = {e["id"] for e in events}
        rows = self.history()
        updates = []
        for row in rows:
            if row["event"] not in known:
                continue
            state = "已撤回" if row["event"] in undone else "已采用"
            if row["state"] != state:
                updates.append((state, self.scope, row["id"], row["state"]))
                row["state"] = state
        if updates:
            with self.db() as db:
                db.executemany(
                    "UPDATE decisions SET state=? WHERE project=? AND id=? AND state=?", updates
                )
        return rows
