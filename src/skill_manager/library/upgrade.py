"""Read historical byte-only POSIX packages without changing old snapshots or undo records."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from .packages import LibraryError, digest_info, linked, permission_digest

_SHA = re.compile("[0-9a-f]{64}")


def _rebase_item(item, aliases):
    if not item:
        return
    package = item["package"]
    if package["digest"] in aliases:
        package["digest"] = aliases[package["digest"]]
    if item.get("upstream_digest") in aliases:
        item["upstream_digest"] = aliases[item["upstream_digest"]]


@dataclass(frozen=True)
class LegacyObjects:
    aliases: dict[str, str]
    names: dict[str, str]
    through: int

    def translate(self, events):
        # Do not translate new, non-executable installations of the same bytes.
        for event in events:
            if event["id"] > self.through:
                continue
            for pair in event["items"].values():
                for item in pair:
                    _rebase_item(item, self.aliases)
            for change in event["files"]:
                for key in ("old", "new"):
                    if change[key] in self.aliases:
                        change[key] = self.aliases[change[key]]


def legacy_objects(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='legacy_executables'"
    ).fetchone():
        return None
    aliases, names = {}, {}
    through = None
    for old, new, last in db.execute("SELECT old,new,through FROM legacy_executables"):
        if (
            not _SHA.fullmatch(old)
            or not _SHA.fullmatch(new)
            or old == new
            or old in names
            or new in names
            or type(last) is not int
            or last < 0
            or through not in (None, last)
        ):
            raise LibraryError("旧版执行权限与快照标识不一致，请核对仓库")
        through = last
        aliases[old] = new
        # Never move or modify the old directory. Reserve a distinct location
        # for the same bytes with zero execute bits after the upgrade.
        names[new] = old
        names[old] = old + ".plain"
    return LegacyObjects(aliases, names, through) if aliases else None


def upgrade_executables(store):
    """Bind observed POSIX execute bits once, only after verifying the original byte digest."""
    with closing(sqlite3.connect(store.db)) as db, db:
        if db.execute("PRAGMA user_version").fetchone()[0]:
            return
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0]:
            return
        store._check_storage()
        if any(store.folder.glob(".sm-pending-*")):
            # Preserve all references needed by recovery until the user resolves the note.
            return
        aliases = {}
        for folder in store.objects.iterdir():
            code = folder.name
            if not _SHA.fullmatch(code) or linked(folder) or not folder.is_dir():
                continue
            try:
                original, modes = digest_info(folder)
            except (OSError, LibraryError):
                # A missing, invalid or changed object remains untrusted.
                continue
            if modes and original == code:
                aliases[code] = permission_digest(original, modes)
        if aliases:
            through = db.execute("SELECT COALESCE(MAX(id),0) FROM history").fetchone()[0]
            db.execute(
                """CREATE TABLE legacy_executables(
                       old TEXT PRIMARY KEY, new TEXT UNIQUE NOT NULL, through INTEGER NOT NULL)"""
            )
            db.executemany(
                "INSERT INTO legacy_executables VALUES (?,?,?)",
                [(old, new, through) for old, new in aliases.items()],
            )
            state = json.loads(db.execute("SELECT body FROM state WHERE id=1").fetchone()[0])
            for item in state["items"].values():
                _rebase_item(item, aliases)
            db.execute("UPDATE state SET rev=rev+1, body=? WHERE id=1", (json.dumps(state),))
        db.execute("PRAGMA user_version=1")
