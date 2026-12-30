"""Immutable package objects and revision-checked, reversible filesystem transactions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .packages import LibraryError, component, copy_package, digest, linked, transaction_folder
from .paths import children, io_path, long_path

RECOVERY_HINT = (
    "请先等其他窗口完成并刷新。若仍有提示，先备份所有版本，核对操作历史、原件和目标。"
    "目标存在时不要覆盖。核实后把残留目录与对应清单移到平台和仓库以外，再刷新。"
)
MARKER_LIMIT = 16 * 1024 * 1024


def protected(path: Path) -> bool:
    parts = [p.casefold() for p in path.parts]
    return ".system" in parts or ("plugins" in parts and "cache" in parts)


def destination(root: dict, leaf: str) -> Path:
    base = Path(root["path"])
    if (
        root["readonly"]
        or not root["active"]
        or linked(base)
        or io_path(base).resolve() != io_path(base)
        or protected(base)
        or any(transaction_folder(p) for p in base.parts)
        or not io_path(base).is_dir()
        or leaf.startswith(".")
    ):
        raise LibraryError(f"此目录只读、离线或已重定向 {base}")
    path = base / component(leaf)
    if linked(path) or io_path(path).resolve() != io_path(path):
        raise LibraryError(f"目标是链接或已重定向 {path}")
    return path


def signature(path: Path) -> str | None:
    if linked(path):
        raise LibraryError(f"无法覆盖链接 {path}")
    return digest(path) if long_path(path).exists() else None


def change(root: str, leaf: str, old: str | None, new: str | None) -> dict:
    return {"root": root, "leaf": leaf, "old": old, "new": new}


class _State(dict):
    """Carry the read revision through deepcopy without changing the database format."""

    def __init__(self, rev: int, body: str):
        super().__init__(json.loads(body))
        self.rev = rev


class Store:
    def __init__(self, folder: Path):
        self.folder = folder.resolve()
        self.objects = io_path(self.folder / "objects")
        self.db = io_path(self.folder / "library.db")
        self._check_storage()
        self.objects.mkdir(parents=True, exist_ok=True)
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
        if os.name == "posix":
            from .upgrade import upgrade_executables

            upgrade_executables(self)
        self.reload()

    def _check_storage(self) -> None:
        if (
            linked(self.folder)
            or io_path(self.folder).resolve() != io_path(self.folder)
            or linked(self.objects)
            or linked(self.db)
        ):
            raise LibraryError("技能仓库目录或数据库已重定向，请核对实际位置")

    def _recovery_blocks(self) -> dict[Path | None, str]:
        """Read-only discovery. Never follow a path supplied by a recovery note."""
        blocked = {}
        known = set()
        roots = {Path(root["path"]): root for root in self.state["roots"].values()}
        for note in io_path(self.folder).iterdir():
            if not re.fullmatch(r"\.sm-pending-.*\.json", note.name, re.I):
                continue
            try:
                if linked(note) or not note.is_file() or note.stat().st_size > MARKER_LIMIT:
                    raise ValueError
                raw = note.read_bytes()
                if note.name != f".sm-pending-{hashlib.sha256(raw).hexdigest()}.json":
                    raise ValueError
                record = json.loads(raw)
                if record["format"] != 1 or not record["files"]:
                    raise ValueError
                locations = []
                paths = []
                for entry in record["files"]:
                    path = Path(entry["target"])
                    if path.parent not in roots or component(path.name).startswith("."):
                        raise ValueError
                    locations.append(path)
                    for kind in ("old", "new"):
                        if entry[kind] is None:
                            continue
                        artifact = Path(entry[kind + "_path"])
                        if (
                            artifact.parent != path.parent
                            or not re.fullmatch(rf"\.sm-{kind}-[0-9a-f]{{32}}", artifact.name)
                            or not re.fullmatch(r"[0-9a-f]{64}", entry[kind])
                        ):
                            raise ValueError
                        paths.append(artifact)
                message = (
                    f"文件操作待核对，相关写入已暂停 · {record['title']}\n清单  {note}\n"
                    + "\n".join(f"目标  {path}" for path in locations)
                    + "\n"
                    + "\n".join(
                        (
                            "原件位置（如有）"
                            if path.name.startswith(".sm-old-")
                            else "暂存位置（如有）"
                        )
                        + f"  {path}"
                        for path in paths
                    )
                    + "\n"
                    + RECOVERY_HINT
                )
                known.update(paths)
                blocked.update(dict.fromkeys(locations, message))
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                blocked[None] = (
                    blocked.get(None, "")
                    + f"文件操作清单损坏或无法读取，技能写入已暂停。\n清单  {note}\n"
                    + RECOVERY_HINT
                    + "\n"
                )
        # Older versions did not record a target. A leftover can belong to
        # any skill in its parent directory, so limit the hold to that platform.
        for base, root in roots.items():
            if not root["active"] or protected(base):
                continue
            try:
                if (
                    linked(base)
                    or io_path(base).resolve() != io_path(base)
                    or not io_path(base).is_dir()
                ):
                    continue
                orphans = [
                    str(p)
                    for p in children(base)
                    if transaction_folder(p.name)
                    and p not in known
                    and (linked(io_path(p)) or io_path(p).is_dir())
                ]
                if orphans:
                    blocked[base] = (
                        f"发现未核对的原件或暂存目录，已暂停该平台写入。\n平台  {base}\n"
                        + "\n".join(orphans)
                        + "\n"
                        + RECOVERY_HINT
                    )
            except OSError as exc:
                blocked[base] = f"无法检查平台内的残留文件，写入已暂停。\n{base}\n{exc}"
        return blocked

    def _check_pending(self, state: dict, writes: list[dict]) -> None:
        blocks = self._recovery_blocks()
        if not blocks:
            return
        if None in blocks:
            raise LibraryError(blocks[None])
        targets = {(w["root"], w["leaf"]) for w in writes}
        before, after = self.state["items"], state["items"]
        for key in before.keys() | after.keys():
            if before.get(key) != after.get(key):
                for item in (before.get(key), after.get(key)):
                    if item:
                        targets.update(item["targets"].items())
        for rid, leaf in targets:
            base = Path(state["roots"][rid]["path"])
            if warning := blocks.get(base) or blocks.get(base / leaf):
                raise LibraryError(warning)

    def _start_record(self, title, staged):
        # SQLite rolls back on process death, filesystem renames do not. Keep a
        # separate, durable note even for a first install with no old directory.
        changes = [
            dict(
                target=str(target),
                old=w["old"],
                new=w["new"],
                old_path=str(target.with_name(prev.name)) if w["old"] else None,
                new_path=str(target.with_name(temp.name)) if w["new"] else None,
            )
            for w, target, temp, prev in staged
            if w["old"] or w["new"]
        ]
        if not changes:
            return None
        self._check_storage()
        data = dict(
            format=1,
            title=title,
            time=datetime.now().isoformat(timespec="seconds"),
            base_revision=self.rev,
            files=changes,
        )
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
        if len(raw) > MARKER_LIMIT:
            raise LibraryError("待核对清单过大，请分批操作")
        path = io_path(self.folder) / f".sm-pending-{hashlib.sha256(raw).hexdigest()}.json"
        info = None
        try:
            with path.open("xb") as stream:
                info = os.fstat(stream.fileno())
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if path.read_bytes() != raw:
                raise LibraryError("待核对清单写入不完整，已停止操作")
            return path, info, raw
        except BaseException:
            if info:
                self._drop_record(path, info, raw, partial=True)
            raise

    def _verify_record(self, note):
        if note is None:
            return
        path, info, raw = note
        self._check_storage()
        if (
            linked(path)
            or not path.is_file()
            or not os.path.samestat(path.lstat(), info)
            or path.stat().st_size != len(raw)
            or path.read_bytes() != raw
        ):
            raise LibraryError(f"操作清单已变化，已停止写入。请核对 {path}")

    def _drop_record(self, path, info, raw, *, partial=False):
        try:
            self._check_storage()
            if not linked(path) and os.path.samestat(path.lstat(), info):
                actual = path.read_bytes()
                if actual == raw or (partial and raw.startswith(actual)):
                    path.unlink()
        except (OSError, ValueError):
            pass  # Leave the note visible for manual verification.

    @property
    def rev(self) -> int:
        return self.state.rev

    def reload(self) -> None:
        self._check_storage()
        with closing(sqlite3.connect(self.db)) as db:
            self._legacy = None
            if os.name == "posix":
                from .upgrade import legacy_objects

                db.execute("BEGIN")
                self._legacy = legacy_objects(db)
            self.state = _State(*db.execute("SELECT rev, body FROM state WHERE id=1").fetchone())

    def history(self) -> list[dict]:
        self._check_storage()
        with closing(sqlite3.connect(self.db)) as db:
            events = [
                {"id": n, **json.loads(raw)}
                for n, raw in db.execute("SELECT id, body FROM history ORDER BY id DESC")
            ]
            if self._legacy:
                self._legacy.translate(events)
            return events

    def object(self, code: str) -> Path:
        if not re.fullmatch("[a-f0-9]{64}", code):
            raise LibraryError("无效的版本标识")
        return self.objects / (self._legacy.names.get(code, code) if self._legacy else code)

    def preserve(self, path: Path, code: str, *, source: bool = False) -> None:
        self._check_storage()
        final = self.object(code)

        def verify_existing() -> None:
            if digest(final) != code or digest(path, source=source) != code:
                raise LibraryError("快照损坏或来源已改变，请刷新")

        if final.exists():
            verify_existing()
            return
        temp = self.objects / (".stage-" + uuid.uuid4().hex)
        try:
            copy_package(path, temp, code, source=source)
            self._check_storage()
            try:
                temp.rename(final)
            except OSError:
                # Another preview may have published this same content meanwhile.
                if not final.exists():
                    raise
                verify_existing()
        finally:
            if temp.exists():
                shutil.rmtree(temp)

    def _verify_adoptions(self, state: dict, written: set[Path]) -> None:
        """An in-place source is retained, so it misses the normal write checks."""
        for key, item in state["items"].items():
            previous = self.state["items"].get(key)
            expected = item["package"]["digest"]
            if previous and previous["package"]["digest"] == expected:
                # A team can approve existing local bytes under a new version.
                # Recheck retained copies even when no physical swap is needed.
                if not item.get("team_release_id") or (
                    previous.get("team_release_id") == item["team_release_id"]
                    and item["targets"].items() <= previous["targets"].items()
                ):
                    continue
            for rid, leaf in item["targets"].items():
                path = destination(state["roots"][rid], leaf)
                if path not in written and signature(path) != expected:
                    raise LibraryError(f"本地来源已变化，请重新预览。\n{path}")

    def commit(
        self,
        state: dict,
        title: str = "",
        writes: list[dict] | None = None,
        undo: int | None = None,
    ) -> None:
        """Verify every destination, save originals, stage, swap, then commit metadata."""
        self._check_storage()
        base_rev = getattr(state, "rev", self.rev)
        writes = writes or []
        staged: list[tuple[dict, Path, Path, Path]] = []
        touched: list[tuple[dict, Path, Path, Path]] = []
        seen: set[Path] = set()
        note = None
        committed = settled = False
        copying = None
        owned = set()
        with closing(sqlite3.connect(self.db)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                if (
                    base_rev != self.rev
                    or db.execute("SELECT rev FROM state WHERE id=1").fetchone()[0] != base_rev
                ):
                    raise LibraryError("技能库已在另一窗口更新，请刷新")
                if title or writes:
                    self._check_pending(state, writes)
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
                    temp = io_path(target.with_name(".sm-new-" + uid))
                    prev = io_path(target.with_name(".sm-old-" + uid))
                    staged.append((w, target, temp, prev))
                note = self._start_record(title, staged)
                for w, target, temp, prev in staged:
                    if destination(state["roots"][w["root"]], w["leaf"]) != target:
                        raise LibraryError(f"暂存前目录已变化 {target}")
                    if any(linked(p) or p.exists() for p in (temp, prev)):
                        raise LibraryError(f"暂存位置已被占用，请核对 {target}")
                    if w["new"]:
                        copying = temp
                        owned.add(temp)
                        copy_package(self.object(w["new"]), temp, w["new"])
                        copying = None
                self._verify_record(note)
                # Undo intentionally leaves the original local edits in place.
                if title and undo is None:
                    self._verify_adoptions(state, seen)
                for entry in staged:
                    w, target, temp, prev = entry
                    if (
                        destination(state["roots"][w["root"]], w["leaf"]) != target
                        or signature(target) != w["old"]
                    ):
                        raise LibraryError(f"写入前目录已变化 {target}")
                    if not w["old"] and not w["new"]:
                        continue  # Only the registration of a missing target changed.
                    if w["old"]:
                        long_path(target).rename(prev)
                        owned.add(prev)
                    touched.append(entry)
                    if w["new"]:
                        temp.rename(long_path(target))
                        owned.discard(temp)
                if title:
                    before = self.state["items"]
                    after = state["items"]
                    items = {
                        k: [before.get(k), after.get(k)]
                        for k in before.keys() | after.keys()
                        if before.get(k) != after.get(k)
                    }
                    # Warehouse-only plans have no staged directory to verify.
                    # Both sides of a change must still be recoverable on undo.
                    codes = {
                        item["package"]["digest"]
                        for pair in items.values()
                        for item in pair
                        if item
                    }
                    for code in codes:
                        if signature(self.object(code)) != code:
                            raise LibraryError("仓库快照缺失或内容已改变，请刷新")
                    if touched and undo is None:
                        self._verify_adoptions(state, seen)
                    record = dict(
                        title=title,
                        time=datetime.now().isoformat(timespec="seconds"),
                        files=writes,
                        items=items,
                        undo=undo,
                    )
                    event_id = db.execute(
                        "INSERT INTO history(body) VALUES(?)", (json.dumps(record),)
                    ).lastrowid
                body = json.dumps(state)
                saved = _State(base_rev + 1, body)
                db.execute("UPDATE state SET rev=rev+1, body=? WHERE id=1", (body,))
                self._check_storage()
                # A later swap may have raced an edit to an earlier target or
                # its displaced original. Check the whole batch before release.
                for w, target, _, prev in staged:
                    if (
                        destination(state["roots"][w["root"]], w["leaf"]) != target
                        or signature(target) != w["new"]
                        or (w["old"] and signature(prev) != w["old"])
                    ):
                        raise LibraryError(f"写入后校验失败，目录已变化 {target}")
                self._verify_record(note)
                db.commit()
                committed = settled = True
                self.state = saved
                self.last_event_id = event_id if title else None
            except BaseException as exc:
                failures = []
                for w, target, temp, prev in reversed(touched):
                    try:
                        if destination(state["roots"][w["root"]], w["leaf"]) != target:
                            raise LibraryError(f"回退目录已变化 {target}")
                        if long_path(target).exists():
                            if temp.exists() or signature(target) != w["new"]:
                                raise LibraryError(f"目标已被外部修改 {target}")
                            long_path(target).rename(temp)
                            owned.add(temp)
                        if w["old"]:
                            prev.rename(long_path(target))
                            owned.discard(prev)
                    except (OSError, ValueError) as rollback:
                        failures.append(f"{prev} · {rollback}")
                # Do not let a second writer observe a half-restored batch.
                db.rollback()
                settled = not failures
                if failures:
                    raise LibraryError(
                        "回退需要人工检查，已保留原件\n" + "\n".join(failures)
                    ) from exc
                raise
            finally:
                if note:
                    for w, _, temp, prev in staged:
                        path, expected = (prev, w["old"]) if committed else (temp, w["new"])
                        try:
                            if (
                                path in owned
                                and not linked(path)
                                and path.resolve() == path
                                and (path == copying or signature(path) == expected)
                            ):
                                shutil.rmtree(path, ignore_errors=True)
                            if any(linked(p) or p.exists() for p in (temp, prev)):
                                settled = False
                        except (OSError, ValueError, RuntimeError):
                            settled = False
                    if settled:
                        self._drop_record(*note)
