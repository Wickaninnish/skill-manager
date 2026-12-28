"""A team can move to new storage without reviving previously revoked credentials."""

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from skill_manager.library.packages import inspect
from skill_manager.team import maintenance as ops
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.protocol import TeamError, encode_bundle
from skill_manager.team.registry import Registry
from skill_manager.team.server import main


@pytest.fixture
def team(tmp_path):
    registry = Registry(tmp_path / "live")
    token = registry.create("验收组", "王甲")["token"]
    admin = LocalClient(registry.folder, token)
    admin.call("snapshot")
    publisher = admin.call("add_member", name="孙乙", role="publisher")
    author = LocalClient(registry.folder, publisher["token"])
    author.call("snapshot")
    folder = tmp_path / "test"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        "---\nname: demo\ndescription: 演示\n---\n内容。", encoding="utf8"
    )
    admin.call(
        "suite",
        slug="demo",
        cases=[dict(kind="manual", value="是否包含正文")],
        revision=admin.call("snapshot")["team"]["revision"],
    )
    common = dict(bundle=encode_bundle(pack(folder)), notes="说明", digest=inspect(folder).digest)
    draft = author.call("submit", version="1.0", base=0, **common)["release"]
    done = admin.call(
        "attest",
        id=draft["id"],
        index=0,
        passed=True,
        comment="手工核对了正文",
        revision=draft["revision"],
    )["release"]
    release = admin.call(
        "review", id=done["id"], revision=done["revision"], approve=True, comment="同意"
    )["release"]
    author.call("submit", version="1.1", base=release["id"], **common)
    return registry, admin, author


def test_restore_checks_all_releases_and_clears_login_state(team, tmp_path, capsys):
    live, admin, author = team
    previous = admin.call("snapshot")
    saved = tmp_path / "daily 备份"
    recovery = Registry(tmp_path / "new")
    options = ["--backup-dir", str(saved)]
    assert main(["backup", "--data-dir", str(live.folder), *options]) == 0
    receipt = json.loads((saved / ops.RECEIPT).read_bytes())
    assert receipt["packages"] == 1 and receipt["releases"] == 2
    with closing(sqlite3.connect(saved / ops.SNAPSHOT)) as copy:
        assert copy.execute("SELECT COUNT(token_hash) FROM members").fetchone()[0] == 0
    assert receipt["sha256"] == hashlib.sha256((saved / ops.SNAPSHOT).read_bytes()).hexdigest()
    assert admin.call("snapshot") == previous
    user = author.call("snapshot")["me"]
    admin.call("member", id=user["id"], revision=user["revision"], role="reader", active=False)
    assert main(["restore", "--data-dir", str(recovery.folder), *options]) == 0
    output = capsys.readouterr().out
    for session in (admin, author):
        assert session._token not in output
        with pytest.raises(TeamError) as exc:
            recovery.call(session._token, "snapshot")
        assert exc.value.status == 401
    new = LocalClient(recovery.folder, recovery.recover_admin("王甲")["token"])
    now = new.call("snapshot")
    assert now["releases"] == previous["releases"]
    assert now["suites"] == previous["suites"]
    assert now["team_id"] == previous["team_id"]
    assert [e["action"] for e in now["audit"][:2]] == ["recover_admin", "restore"]
    assert now["audit"][2:] == previous["audit"]
    assert not next(m for m in now["members"] if m["id"] == user["id"])["has_token"]
    for release in now["releases"]:
        assert new.call("detail", id=release["id"]) == admin.call("detail", id=release["id"])
    assert admin.call("snapshot")["members"][0]["active"] is False
    assert ops.restore(Registry(tmp_path / "another"), saved) == receipt


@pytest.mark.parametrize("failure", ["file", "meta", "version", "format", "missing", "type"])
def test_recovery_rejects_incomplete_and_inconsistent_sources(team, tmp_path, failure):
    live, admin, _ = team
    initial = admin.call("snapshot")
    saved = tmp_path / "backup"
    receipt = ops.backup(live, saved)
    if failure == "file":
        with (saved / ops.SNAPSHOT).open("ab") as stream:
            stream.write(b"x")
    elif failure == "missing":
        (saved / ops.RECEIPT).unlink()
    elif failure == "format":
        (saved / ops.RECEIPT).write_bytes(b"[1]")
    else:
        receipt[{"version": "format", "meta": "releases", "type": "packages"}[failure]] = (
            True if failure == "type" else 99
        )
        (saved / ops.RECEIPT).write_text(json.dumps(receipt))
    destination = Registry(tmp_path / "new team")
    with pytest.raises(TeamError):
        ops.restore(destination, saved)
    assert not destination.folder.exists() and admin.call("snapshot") == initial


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE artifacts SET data=zeroblob(10)",
        "UPDATE artifacts SET files='invalid'",
        "UPDATE artifacts SET files='[]'",
        "UPDATE releases SET name='different'",
        "UPDATE skills SET current_id=999",
        "UPDATE members SET active=0",
        "UPDATE releases SET results='[null]'",
        "UPDATE releases SET author_id=0",
    ],
)
def test_snapshot_verifier_refuses_inconsistent_data(team, tmp_path, change):
    live, _, _ = team
    with closing(sqlite3.connect(live.db)) as db, db:
        db.execute(change)
    saved = tmp_path / "backup"
    with pytest.raises(TeamError):
        ops.backup(live, saved)
    assert not saved.exists()


def test_never_replaces_an_existing_directory_or_the_live_team(team, tmp_path):
    live, admin, _ = team
    a = admin.call("snapshot")
    saved = tmp_path / "backup"
    ops.backup(live, saved)
    for destination in (live.folder, live.folder / "nested", saved):
        with pytest.raises(TeamError):
            ops.backup(live, destination)
    for destination in (live.folder, saved, saved / "nested"):
        with pytest.raises(TeamError):
            ops.restore(Registry(destination), saved)
    assert admin.call("snapshot") == a
    assert sorted(f.name for f in saved.iterdir()) == [ops.RECEIPT, ops.SNAPSHOT]


def test_backup_takes_a_consistent_committed_snapshot_with_write_in_flight(team, tmp_path):
    live, admin, _ = team
    saved = tmp_path / "before"
    a = admin.call("snapshot")
    with closing(sqlite3.connect(live.db)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE team SET revision=revision+1")
        receipt = ops.backup(live, saved)
        writer.rollback()
    assert receipt["revision"] == a["team"]["revision"]
    assert admin.call("snapshot") == a


def test_failed_backup_validation_never_exposes_a_half_written_snapshot(
    team, tmp_path, monkeypatch
):
    live, admin, _ = team
    initial = admin.call("snapshot")
    target = tmp_path / "incomplete"

    def failed(_):
        raise OSError("insufficient space")

    monkeypatch.setattr(ops.os, "fsync", failed)
    with pytest.raises(OSError):
        ops.backup(live, target)
    assert not target.exists() and not list(tmp_path.glob(".sm-team-*"))
    assert admin.call("snapshot") == initial
