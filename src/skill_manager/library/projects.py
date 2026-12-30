"""Project-scoped, reversible preferences. Never edit a Codex configuration file."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .availability import Snapshot, listing_path
from .packages import LibraryError
from .paths import io_path


def project_key(project: Path) -> str:
    return os.path.normcase(str(project.resolve()))


def overrides(rules: dict[Path, bool]) -> list[str]:
    """Codex CLI and app-server accept the same TOML command-line override."""
    if not rules:
        return []
    items = []
    for folder, enabled in sorted(rules.items()):
        if not folder.is_absolute() or type(enabled) is not bool:
            raise LibraryError("项目规则必须指定完整的技能目录与启用状态")
        path = json.dumps(str(folder / "SKILL.md"), ensure_ascii=False)
        items.append(f"{{path={path},enabled={str(enabled).lower()}}}")
    args = ["-c", "skills.config=[" + ",".join(items) + "]"]
    if len(subprocess.list2cmdline(args)) > 28000:
        raise LibraryError("方案超过命令行长度限制，请将部分技能改为继承")
    return args


def verify(
    before: Snapshot,
    after: Snapshot,
    rules: dict[Path, bool],
    exclusive: dict[str, Path] | None = None,
) -> list[str]:
    if before.warning or after.warning:
        return [after.warning or before.warning]
    if before.project != after.project:
        return ["两次 Codex 清单所属项目不一致，请重新核对。"]
    failures = []
    if exclusive:
        for snapshot in (before, after):
            if unknown := snapshot.entries.keys() - snapshot.names.keys():
                return [
                    f"有 {len(unknown)} 份来源名称未核实，无法确认唯一启用。请刷新或查看项目清单。"
                ]
        for name, selected in exclusive.items():
            members = after.named(name)
            active = {p for p in members if after.entries[p]}
            if selected not in members or before.named(name) != members:
                failures.append(f"{name} 的同名来源已变化，请重新选择。")
            elif active != {selected}:
                failures.append(
                    f"{name} 仍有 {len(active)} 份启用，请停用其他来源。"
                    if len(active) > 1
                    else f"{name} 未单独启用所选来源，请检查项目设置。"
                )
    for folder in sorted(before.entries.keys() | after.entries.keys() | rules.keys()):
        if folder not in before.entries or folder not in after.entries:
            failures.append(f"清单已变化或有未发现的技能  {folder}")
        elif (
            folder in before.names
            and folder in after.names
            and before.names[folder].casefold() != after.names[folder].casefold()
        ):
            failures.append(f"核对期间技能名称已变化  {folder}")
        elif after.entries[folder] != rules.get(folder, before.entries[folder]):
            failures.append(f"启用状态与预期不符  {folder}")
    return failures


class Journal:
    """Keep diagnostic results, decisions and project-specific CLI rules out of skill packages."""

    def __init__(self, folder: Path, project: Path, *, profile=False):
        self.project = project.resolve()
        self.key = project_key(project) + ("\0profile" if profile else "")
        self.file = folder / "governance.db"
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS versions(
                    id INTEGER PRIMARY KEY, project TEXT, kind TEXT, created TEXT, body TEXT);
                CREATE INDEX IF NOT EXISTS by_project ON versions(project,kind,id);
                CREATE TABLE IF NOT EXISTS ignored(
                    project TEXT, signature TEXT, PRIMARY KEY(project,signature));
                CREATE TABLE IF NOT EXISTS exclusive_rules(
                    version INTEGER PRIMARY KEY, body TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(io_path(self.file))
        try:
            with db:
                yield db
        finally:
            db.close()

    def _append(self, db, kind, value):
        return db.execute(
            "INSERT INTO versions(project,kind,created,body) VALUES(?,?,?,?)",
            (
                self.key,
                kind,
                datetime.now().isoformat(timespec="seconds"),
                json.dumps(value, ensure_ascii=False),
            ),
        ).lastrowid

    def history(self, kind="report", limit=30):
        with self.connection() as db:
            return [
                (stamp, json.loads(body))
                for stamp, body in db.execute(
                    "SELECT created,body FROM versions WHERE project=? AND kind=? ORDER BY id DESC LIMIT ?",
                    (self.key, kind, limit),
                )
            ]

    def plan(self, offset=0):
        """Read rules and user goals from the same revision, including pre-0.4 plans."""
        with self.connection() as db:
            row = db.execute(
                """SELECT v.body, e.body FROM versions v
                   LEFT JOIN exclusive_rules e ON v.id=e.version
                   WHERE v.project=? AND v.kind='rules' ORDER BY v.id DESC LIMIT 1 OFFSET ?""",
                (self.key, offset),
            ).fetchone()
        if not row:
            return {}, {}
        return (
            {Path(k): v for k, v in json.loads(row[0]).items()},
            {k: Path(v) for k, v in json.loads(row[1] or "{}").items()},
        )

    def rules(self):
        return self.plan()[0]

    def projects(self):
        """Return saved projects, including those with a rolled-back profile."""
        with self.connection() as db:
            return [
                Path(key)
                for (key,) in db.execute(
                    "SELECT project FROM versions WHERE kind='rules' GROUP BY project ORDER BY MAX(id) DESC"
                )
            ]

    def save_rules(self, rules, previous, exclusive=None, previous_exclusive=None):
        overrides(rules)
        exclusive = exclusive or {}
        previous_exclusive = previous_exclusive or {}
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.plan() != (previous, previous_exclusive):
                raise LibraryError("方案已在其他窗口修改，请重新打开")
            if rules != previous or exclusive != previous_exclusive:
                revision = self._append(db, "rules", {str(p): flag for p, flag in rules.items()})
                if exclusive:
                    db.execute(
                        "INSERT INTO exclusive_rules(version,body) VALUES(?,?)",
                        (revision, json.dumps({k: str(v) for k, v in exclusive.items()})),
                    )

    def _check_project(self, report):
        if report.get("project") and listing_path(report["project"]) != self.project:
            raise LibraryError("检查记录与当前项目不符，请重新核对")

    def record(self, report):
        self._check_project(report)
        with self.connection() as db:
            record_id = self._append(db, "report", report)
            db.execute(
                """DELETE FROM versions WHERE project=? AND kind='report' AND id NOT IN
                        (SELECT id FROM versions WHERE project=? AND kind='report' ORDER BY id DESC LIMIT 50)""",
                (self.key, self.key),
            )
            return record_id

    def finalize(self, record_id, report):
        self._check_project(report)
        with self.connection() as db:
            db.execute(
                "UPDATE versions SET body=? WHERE id=? AND project=? AND kind='report'",
                (json.dumps(report, ensure_ascii=False), record_id, self.key),
            )

    def ignored(self):
        with self.connection() as db:
            return {
                row[0]
                for row in db.execute("SELECT signature FROM ignored WHERE project=?", (self.key,))
            }

    def ignore(self, signature, value):
        self.ignore_many([signature], value)

    def ignore_many(self, signatures, value):
        with self.connection() as db:
            db.executemany(
                "INSERT OR IGNORE INTO ignored VALUES(?,?)"
                if value
                else "DELETE FROM ignored WHERE project=? AND signature=?",
                ((self.key, signature) for signature in set(signatures)),
            )
