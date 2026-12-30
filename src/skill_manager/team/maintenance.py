"""Machine-local recovery of a team into a brand new location. No RPC access."""

import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from ..library.packages import component, linked
from ..library.paths import io_path
from . import bundle
from .protocol import TeamError, json_bytes, read_json
from .registry import Registry, _artifact, _log, _read_release
from .responses import validate

SNAPSHOT = "team-snapshot.sqlite3"
RECEIPT = "team-snapshot.json"
FORMAT = 1


def _location(path):
    path = io_path(Path(path).absolute())
    component(path.name)
    if path.resolve() != path or any(linked(entry) for entry in (path, *path.parents)):
        raise TeamError("团队备份与恢复目录不能是链接或重定向位置")
    return path


@contextmanager
def _stage(target, source):
    """Publish only a complete, verified directory. Never replace a live database."""
    target = _location(target)
    source = _location(source)
    if target.exists() or target.is_relative_to(source):
        raise TeamError("请选择源目录之外、尚不存在的新目录")
    if not target.parent.is_dir():
        raise TeamError("请先创建用于存放数据的受保护父目录")
    with tempfile.TemporaryDirectory(prefix=".sm-team-", dir=target.parent) as tmp:
        stage = Path(tmp) / "ready"
        stage.mkdir(mode=0o700)
        yield stage
        if linked(target) or target.exists():
            raise TeamError("目标目录已被占用，未覆盖已有内容")
        stage.rename(target)


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _verify(db):
    """Check the private copy, not the live store. Read each distinct artifact once."""
    try:
        return _inspect_copy(db)
    except TeamError:
        raise
    except (sqlite3.Error, LookupError, TypeError, ValueError, OverflowError) as exc:
        raise TeamError("团队备份的数据格式或完整性核对失败") from exc


def _inspect_copy(db):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise TeamError("团队数据库完整性核对失败")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():
        raise TeamError("备份含有不支持的数据库对象")
    team = db.execute("SELECT id,revision FROM team WHERE singleton=1").fetchone()
    actor = db.execute("SELECT * FROM members WHERE role='admin' AND active=1 LIMIT 1").fetchone()
    if not team or not actor or not re.fullmatch("[0-9a-f]{32}", team["id"]):
        raise TeamError("备份缺少团队或可恢复的管理员")
    inconsistent = db.execute("""SELECT 1 FROM skills s WHERE s.current_id!=0 AND NOT EXISTS(
        SELECT 1 FROM releases r WHERE r.id=s.current_id AND r.slug=s.slug AND r.state='published'
    ) LIMIT 1""").fetchone()
    if inconsistent:
        raise TeamError("团队当前版本与发布记录不一致")
    packages = {}
    files = {}
    for row in db.execute("SELECT digest FROM artifacts"):
        digest = row["digest"]
        with bundle.read_archive(_artifact(db, digest)) as archive:
            pkg = archive.package
            if pkg.digest != digest:
                raise TeamError("技能快照与登记指纹不一致")
            packages[digest] = (pkg.name, pkg.slug, pkg.version, pkg.description)
            manifest = bundle.manifest(archive.folder, executable=archive.executable)
            files[digest] = hashlib.sha256(json_bytes(manifest)).digest()
    count = 0
    for row in db.execute("SELECT id FROM releases"):
        detail = _read_release(db, actor, "detail", {"id": row["id"]})
        validate({"team_id": team["id"], **detail}, "detail")
        release = detail["release"]
        digest = release["digest"]
        reference = (
            release["name"],
            release["slug"],
            release["package_version"],
            release["description"],
        )
        if (
            packages[digest] != reference
            or files[digest] != hashlib.sha256(json_bytes(detail["files"])).digest()
        ):
            raise TeamError("团队版本的包内容或清单核对失败")
        count += 1
    return {
        "format": FORMAT,
        "team_id": team["id"],
        "revision": team["revision"],
        "packages": len(packages),
        "releases": count,
    }


def backup(registry: Registry, destination):
    """Use the SQLite online backup API; never copy just the main file of a live DB."""
    deadline = time.monotonic() + 30
    previous = None

    def progress(_status, remaining, _total):
        nonlocal previous, deadline
        if previous is None or remaining < previous:
            previous = remaining
            deadline = time.monotonic() + 30
        elif time.monotonic() >= deadline:
            raise TeamError("团队数据持续繁忙，请稍后重试备份")

    with _stage(destination, registry.folder) as stage:
        image = stage / SNAPSHOT
        with closing(sqlite3.connect(image)) as copy:
            with registry._connection() as live:
                live.backup(copy, pages=128, progress=progress)
            receipt = _verify(copy)
            # No reusable login state in the backup. Revocations after this point
            # must not be undone if operations ever need to restore this copy.
            copy.execute("PRAGMA journal_mode=DELETE")
            copy.execute("PRAGMA secure_delete=ON")
            with copy:
                copy.execute("UPDATE members SET token_hash=NULL")
        receipt["sha256"] = _sha(image)
        with (stage / RECEIPT).open("xb") as stream:
            stream.write(json_bytes(receipt) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    return receipt


def restore(registry: Registry, source):
    """Restore only a trusted snapshot. All prior credentials remain invalid."""
    source = _location(source)
    for path in (source / RECEIPT, source / SNAPSHOT):
        if linked(path) or not path.is_file() or path.stat().st_nlink != 1:
            raise TeamError("备份不完整或包含文件链接")
    with (source / RECEIPT).open("rb") as stream:
        data = stream.read(4097)
    if len(data) > 4096:
        raise TeamError("团队备份清单过长")
    receipt = read_json(data)
    if (
        type(receipt.get("format")) is not int
        or receipt["format"] != FORMAT
        or not all(type(receipt.get(name)) is int for name in ("revision", "packages", "releases"))
    ):
        raise TeamError("不支持的团队备份格式")
    with _stage(registry.folder, source) as stage:
        result = stage / "team.db"
        shutil.copyfile(source / SNAPSHOT, result)
        checksum = _sha(result)
        if receipt.get("sha256") != checksum:
            raise TeamError("备份文件与清单摘要不一致，已停止恢复")
        with closing(sqlite3.connect(result)) as copy:
            if {**_verify(copy), "sha256": checksum} != receipt:
                raise TeamError("团队或发布记录与备份清单不一致")
            with copy:
                copy.execute("UPDATE members SET token_hash=NULL, revision=revision+1")
                _log(
                    copy,
                    {"name": "服务器本机"},
                    "restore",
                    "团队",
                    f"恢复备份，全部成员须重新签发令牌 · 原修订 {receipt['revision']}",
                )
    return receipt
