"""Permission-only changes and cross-platform team transfers. Never execute fixture files."""

import io
import json
import os
import sqlite3
import stat
import zipfile
from contextlib import closing

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, difference, inspect, permission_digest
from skill_manager.library.sources import Candidate
from skill_manager.team.bundle import open_bundle, pack, read_archive
from skill_manager.team.client import LocalClient
from skill_manager.team.integration import installed, prepare_install
from skill_manager.team.maintenance import backup, restore
from skill_manager.team.protocol import TeamError, decode_bundle, encode_bundle
from skill_manager.team.registry import Registry

DOC = b"---\nname: scripts-test\ndescription: test permissions\n---\nVerify the sample.\n"
SCRIPT = b"#!/bin/sh\nexit 0\n"
NAME = "scripts/check.sh"


def bundle(mode=0o100755, system=3):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        out.writestr("SKILL.md", DOC)
        out.writestr("scripts/ordinary.sh", SCRIPT)
        entry = zipfile.ZipInfo(NAME)
        entry.create_system = system
        entry.external_attr = mode << 16
        out.writestr(entry, SCRIPT)
    return buffer.getvalue()


def metadata(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        return z.getinfo(NAME).external_attr >> 16


def chmod_bits(path):
    return stat.S_IMODE(path.stat().st_mode) & 0o111 if os.name == "posix" else 0


@pytest.mark.parametrize(
    "mode,system,expected",
    [
        (0o100644, 3, 0),
        (0o100700, 3, 0o100),
        (0o100750, 3, 0o110),
        (0o100755, 3, 0o111),
        (0o100777, 0, 0),
        (0o755, 3, 0),
    ],
)
def test_only_declared_unix_regular_files_gain_their_exact_execute_bits(mode, system, expected):
    raw = bundle(mode, system)
    with read_archive(raw) as item:
        # Readers and registry operations can inspect, repack and hash without granting +x.
        assert chmod_bits(item.folder / NAME) == 0
        assert not chmod_bits(item.folder / "scripts/ordinary.sh")
        assert item.executable == ({NAME: expected} if expected else {})
        assert item.package.digest == permission_digest(item.local.digest, item.executable)
        repacked = item.canonical()
        assert metadata(repacked) == 0o100644 | expected
    with open_bundle(repacked) as (folder, pkg):
        assert pkg == item.package
        assert chmod_bits(folder / NAME) == (expected if os.name == "posix" else 0)
        assert chmod_bits(folder / "scripts/ordinary.sh") == 0
        if os.name == "posix":
            assert pack(folder, pkg.digest) == repacked
    assert not folder.exists()


@pytest.mark.parametrize("mode", [0o104755, 0o102755, 0o101755, 0o120777, 0o010755])
def test_team_archive_refuses_special_permission_and_file_types(mode):
    with pytest.raises(TeamError):
        with read_archive(bundle(mode)):
            pytest.fail("privileged or special entry accepted")


def test_permissions_survive_approval_switch_restore_and_local_undo(tmp_path):
    db = Registry(tmp_path / "db")
    owner = db.create("验证", "管理员")
    admin = LocalClient(db.folder, owner["token"])
    team_id = admin.call("snapshot")["team_id"]
    writer = LocalClient(
        db.folder, admin.call("add_member", name="作者", role="publisher")["token"]
    )
    writer.call("snapshot")
    lib = Library(tmp_path / "store")
    target = tmp_path / "skills"
    target.mkdir()
    rid = lib.register("验收", target)
    published = []
    for number, mode in enumerate([0o100644, 0o100755, 0o100744, 0o100644], 1):
        upload = bundle(mode)
        with read_archive(upload) as checked:
            digest = checked.package.digest
        if number == 2:
            with pytest.raises(TeamError, match="指纹"):
                writer.call(
                    "submit",
                    bundle=encode_bundle(upload),
                    digest=published[0]["digest"],
                    base=published[0]["id"],
                    notes="仅改变执行位",
                    version="2",
                )
        request = writer.call(
            "submit",
            bundle=encode_bundle(upload),
            digest=digest,
            base=published[-1]["id"] if published else 0,
            notes="核对执行位",
            version=str(number),
        )["release"]
        release = admin.call(
            "review",
            id=request["id"],
            revision=request["revision"],
            approve=True,
            comment="已核对执行授权",
        )["release"]
        published.append(release)
        detail = admin.call("detail", id=release["id"])
        files = {f["path"]: f.get("execute", 0) for f in detail["files"]}
        assert files[NAME] == mode & 0o111 and not files["scripts/ordinary.sh"]
        raw = decode_bundle(admin.call("download", id=release["id"], digest=digest)["bundle"])
        assert metadata(raw) == mode
        if number == 2:
            with pytest.raises(TeamError, match="指纹"):
                prepare_install(lib, Snapshot(), None, team_id, release, bundle(0o100644), [rid])
        preview = prepare_install(lib, Snapshot(), None, team_id, release, raw, [rid])
        assert preview
        if mode & 0o111:
            assert "执行位" in "\n".join(preview.details)
        preview.apply(lib, Snapshot(), None)
        lib = Library(lib.folder)
        row = installed(lib, team_id, release)
        assert not row.needs_sync()
        actual = target / "scripts-test"
        assert (actual / NAME).read_bytes() == SCRIPT
        assert inspect(actual).digest == row.pkg.digest
        assert chmod_bits(actual / NAME) == (mode & 0o111 if os.name == "posix" else 0)
        if os.name == "nt" and mode & 0o111:
            from skill_manager.desktop.team_transfer import _pack_selected

            assert row.pkg.digest == published[0]["digest"] != digest
            assert _pack_selected(row, lib) == raw
            with pytest.raises(TeamError, match="同一团队"):
                prepare_install(
                    lib,
                    Snapshot(),
                    None,
                    team_id,
                    dict(release, digest=published[0]["digest"]),
                    bundle(0o100644),
                    [],
                )
        else:
            assert row.pkg.digest == digest
        assert prepare_install(lib, Snapshot(), None, team_id, release, raw, [rid]) is None
    assert len({r["digest"] for r in published}) == 3
    assert published[0]["digest"] == published[-1]["digest"]
    previous = lib.history()
    for event, bits in zip(previous[:3], (0o100, 0o111, 0)):
        lib.restore(event["id"])
        assert chmod_bits(actual / NAME) == (bits if os.name == "posix" else 0)
    assert backup(db, tmp_path / "safe")["packages"] == 3
    fresh = Registry(tmp_path / "fresh")
    restore(fresh, tmp_path / "safe")
    access = fresh.recover_admin("管理员")
    script = published[1]
    fetched = fresh.call(access["token"], "download", id=script["id"], digest=script["digest"])
    assert metadata(decode_bundle(fetched["bundle"])) == 0o100755


def test_permission_only_change_is_detected_without_script_execution(tmp_path):
    path = tmp_path / "original"
    path.mkdir()
    (path / "SKILL.md").write_bytes(DOC)
    (path / "demo.sh").write_bytes(SCRIPT)
    start = inspect(path)
    with open_bundle(pack(path)) as (copy, _):
        if os.name == "posix":
            (path / "demo.sh").chmod(0o755)
            assert inspect(path).digest != start.digest
            assert "仅执行位改变" in difference(copy, path)
            with pytest.raises(TeamError, match="变化"):
                pack(path, start.digest)
            (path / "demo.sh").chmod(0o644)
        else:
            assert metadata(bundle(0o100755)) == 0o100755
            assert not chmod_bits(copy / "demo.sh")
        assert inspect(path) == start


def test_existing_posix_store_upgrades_only_verified_objects_and_keeps_undo_records(tmp_path):
    lib = Library(tmp_path / "library")
    source = tmp_path / "source"
    source.mkdir()
    (source / "SKILL.md").write_bytes(DOC)
    (source / "check.sh").write_bytes(SCRIPT)
    dest = tmp_path / "target"
    dest.mkdir()
    rid = lib.register("测试", dest)
    old = inspect(source)
    lib.install([Candidate(str(source), "", source, old)], [rid])
    event = lib.history()[0]["id"]
    script = dest / "scripts-test/check.sh"
    obj = lib.object(old.digest)
    with closing(sqlite3.connect(lib.db)) as db, db:
        db.execute("PRAGMA user_version=0")
        raw_history = db.execute("SELECT * FROM history").fetchall()
    if os.name == "posix":
        for folder in (source, obj, script.parent):
            (folder / "check.sh").chmod(0o755)
    refreshed = Library(lib.folder)
    record = refreshed.inventory()[0]
    assert not record.needs_sync()
    assert record.pkg.digest == inspect(source).digest
    assert refreshed.object(record.pkg.digest) == obj
    with closing(sqlite3.connect(refreshed.db)) as db:
        assert db.execute("SELECT * FROM history").fetchall() == raw_history
        assert db.execute("PRAGMA user_version").fetchone()[0] == int(os.name == "posix")
    assert refreshed.history()[0]["files"][0]["new"] == record.pkg.digest
    assert json.loads(raw_history[0][1])["files"][0]["new"] == old.digest
    if os.name == "posix":
        assert record.pkg.digest != old.digest
        assert refreshed.object(old.digest) != obj
        (source / "check.sh").chmod(0o644)
        refreshed.update([(record, Candidate(str(source), "", source, inspect(source)))])
        assert not chmod_bits(script) and chmod_bits(obj / "check.sh") == 0o111
        refreshed = Library(refreshed.folder)
        new = refreshed.history()[0]
        assert new["files"][0]["new"] == old.digest
        refreshed.restore(new["id"])
        assert chmod_bits(script) == 0o111
        script.chmod(0o644)
        assert refreshed.inventory()[0].needs_sync()
        with pytest.raises(LibraryError):
            refreshed.restore(event)
        script.chmod(0o755)
    stable = refreshed.db.read_bytes()
    refreshed = Library(refreshed.folder)
    assert refreshed.db.read_bytes() == stable
    refreshed.restore(event)
    assert not script.exists() and not refreshed.inventory()
