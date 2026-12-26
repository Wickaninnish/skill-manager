"""Immutable package objects and revision-checked, reversible filesystem transactions."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .packages import LibraryError, component, copy_package, digest, linked


def protected(path: Path) -> bool:
    parts = [p.casefold() for p in path.parts]
    return ".system" in parts or ("plugins" in parts and "cache" in parts)


def destination(root: dict, leaf: str) -> Path:
    base = Path(root["path"])
    if (
        root["readonly"]
        or not root["active"]
        or linked(base)
        or base.resolve() != base
        or protected(base)
        or not base.is_dir()
        or leaf.startswith(".")
    ):
        raise LibraryError(f"此目录只读、离线或已重定向 {base}")
    path = base / component(leaf)
    if linked(path) or path.resolve().parent != base:
        raise LibraryError(f"目标是链接或已重定向 {path}")
    return path


def signature(path: Path) -> str | None:
    if linked(path):
        raise LibraryError(f"无法覆盖链接 {path}")
    return digest(path) if path.exists() else None


def change(root: str, leaf: str, old: str | None, new: str | None) -> dict:
    return {"root": root, "leaf": leaf, "old": old, "new": new}


class Store:
    def __init__(self, folder: Path):
        self.folder = folder.resolve()
        self.objects = self.folder / "objects"
        self.objects.mkdir(parents=True, exist_ok=True)
        self.db = self.folder / "library.db"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY, rev INT, body TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, body TEXT)")
            db.execute(
                "INSERT OR IGNORE INTO state VALUES(1,0,?)",
                (
                    json.dumps(
                        {
                            "roots": {},
                            "items": {},
                            "labels": {},
                            "categories": [],
                            "discovered": False,
                        }
                    ),
                ),
            )
        self.reload()

    def reload(self) -> None:
        with closing(sqlite3.connect(self.db)) as db:
            self.rev, raw = db.execute("SELECT rev, body FROM state WHERE id=1").fetchone()
        self.state = json.loads(raw)

    def history(self) -> list[dict]:
        with closing(sqlite3.connect(self.db)) as db:
            return [
                {"id": n, **json.loads(raw)}
                for n, raw in db.execute("SELECT id, body FROM history ORDER BY id DESC")
            ]

    def object(self, code: str) -> Path:
        if not re.fullmatch("[a-f0-9]{64}", code):
            raise LibraryError("无效的版本标识")
        return self.objects / code

    def preserve(self, path: Path, code: str, *, source: bool = False) -> None:
        final = self.object(code)
        if final.exists():
            if digest(final) != code or digest(path, source=source) != code:
                raise LibraryError("快照损坏或来源已改变，请刷新")
            return
        temp = self.objects / (".stage-" + uuid.uuid4().hex)
        try:
            copy_package(path, temp, code, source=source)
            temp.rename(final)
        finally:
            if temp.exists():
                shutil.rmtree(temp)

    def commit(
        self,
        state: dict,
        title: str = "",
        writes: list[dict] | None = None,
        undo: int | None = None,
    ) -> None:
        """Verify every destination, save originals, stage, swap, then commit metadata."""
        writes = writes or []
        staged: list[tuple[dict, Path, Path, Path]] = []
        touched: list[tuple[dict, Path, Path, Path]] = []
        seen: set[Path] = set()
        with closing(sqlite3.connect(self.db)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT rev FROM state WHERE id=1").fetchone()[0] != self.rev:
                    raise LibraryError("技能库已在另一窗口更新，请刷新")
                for w in writes:
                    target = destination(state["roots"][w["root"]], w["leaf"])
                    if target in seen:
                        raise LibraryError(f"多个操作指向同一目录 {target}")
                    seen.add(target)
                    if signature(target) != w["old"]:
                        raise LibraryError(f"目标有本地修改或同名文件，已保留原内容。\n{target}")
                    if w["old"]:
                        self.preserve(target, w["old"])
                    uid = uuid.uuid4().hex
                    temp = target.with_name(".sm-new-" + uid)
                    prev = target.with_name(".sm-old-" + uid)
                    staged.append((w, target, temp, prev))
                    if w["new"]:
                        copy_package(self.object(w["new"]), temp, w["new"])
                for entry in staged:
                    w, target, temp, prev = entry
                    if (
                        destination(state["roots"][w["root"]], w["leaf"]) != target
                        or signature(target) != w["old"]
                    ):
                        raise LibraryError(f"写入前目录已变化 {target}")
                    if w["old"]:
                        target.rename(prev)
                    touched.append(entry)
                    if w["new"]:
                        temp.rename(target)
                    if signature(target) != w["new"]:
                        raise LibraryError(f"写入后校验失败 {target}")
                if title:
                    before = self.state["items"]
                    after = state["items"]
                    items = {
                        k: [before.get(k), after.get(k)]
                        for k in before.keys() | after.keys()
                        if before.get(k) != after.get(k)
                    }
                    record = dict(
                        title=title,
                        time=datetime.now().isoformat(timespec="seconds"),
                        files=writes,
                        items=items,
                        undo=undo,
                    )
                    db.execute("INSERT INTO history(body) VALUES(?)", (json.dumps(record),))
                db.execute("UPDATE state SET rev=rev+1, body=? WHERE id=1", (json.dumps(state),))
                db.commit()
            except BaseException as exc:
                db.rollback()
                failures = []
                for w, target, temp, prev in reversed(touched):
                    try:
                        if target.exists():
                            if temp.exists() or signature(target) != w["new"]:
                                raise LibraryError(f"目标已被外部修改 {target}")
                            target.rename(temp)
                        if w["old"]:
                            prev.rename(target)
                    except (OSError, ValueError) as rollback:
                        failures.append(f"{prev} · {rollback}")
                if failures:
                    raise LibraryError(
                        "回退需要人工检查，已保留原件\n" + "\n".join(failures)
                    ) from exc
                raise
            finally:
                for _, _, temp, _ in staged:
                    if temp.exists():
                        shutil.rmtree(temp, ignore_errors=True)
            self.rev += 1
            self.state = state
            for w, _, _, prev in touched:
                if prev.exists() and signature(prev) == w["old"]:
                    shutil.rmtree(prev, ignore_errors=True)
