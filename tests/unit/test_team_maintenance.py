"""A team can move to new storage without reviving previously revoked credentials."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from skill_manager.library.packages import inspect
from skill_manager.library.paths import clean_path, io_path
from skill_manager.team import maintenance as ops
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.lan import LanService, parse_invite
from skill_manager.team.protocol import TeamError, encode_bundle
from skill_manager.team.registry import Registry
from skill_manager.team.server import main


@pytest.fixture
def deep_folder(tmp_path):
    with tempfile.TemporaryDirectory(dir=io_path(tmp_path)) as temp:
        path = clean_path(temp) / "团队 %23 #测试"
        # Keep > 260 characters without also crossing SQLite's POSIX byte limit.
        segment = "验收目录 中文空格-0123456789" if os.name == "nt" else "verification 0123456789"
        while len(str(path)) < 290:
            path /= segment
        io_path(path).mkdir(parents=True)
        yield path


def test_deep_team_folder_keeps_sqlite_read_only_and_backup_boundaries(deep_folder, capsys):
    live = deep_folder / "旧团队"
    handoff = live / "首次交接"
    options = ["--data-dir", str(live), "--admin", "王甲", "--token-file", str(handoff)]
    assert main(["init", *options, "--name", "演示"]) == 0
    token = io_path(handoff).read_text(encoding="ascii").strip()
    assert main(["recover-admin", *options]) == 1
    assert io_path(handoff).read_text(encoding="ascii").strip() == token
    registry = Registry(live)
    before = registry.call(token, "snapshot")
    with registry._connection() as db, pytest.raises(sqlite3.OperationalError):
        db.execute("UPDATE team SET revision=revision+1")
    assert registry.call(token, "snapshot") == before
    with pytest.raises(TeamError):
        ops.backup(registry, live / "嵌套备份")
    backup_args = ["--backup-dir", str(deep_folder / "团队备份")]
    assert main(["backup", "--data-dir", str(live), *backup_args]) == 0
    restored = deep_folder / "恢复"
    assert main(["restore", "--data-dir", str(restored), *backup_args]) == 0
    other = Registry(restored)
    with pytest.raises(TeamError) as exc:
        other.call(token, "snapshot")
    assert exc.value.status == 401
    new = other.recover_admin("王甲")["token"]
    assert other.call(new, "snapshot")["team_id"] == before["team_id"]
    output = capsys.readouterr()
    assert all(secret not in output.out + output.err for secret in (token, new))


def test_deep_team_folder_supports_loopback_invitation_and_certificate(deep_folder):
    live = Registry(deep_folder / "团队")
    owner = live.create("演示", "管理员")
    guest = live.call(owner["token"], "add_member", name="使用者", role="reader")
    server = LanService(live, "127.0.0.1", 0).start()
    try:
        invitation = parse_invite(server.invite(guest["token"], "演示", "使用者"))
        with closing(invitation.client()) as client:
            assert client.call("snapshot")["me"] == guest["member"]
    finally:
        server.stop()
    assert not server.running


def test_team_self_check_leaves_deep_temp_empty(deep_folder, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(deep_folder))
    assert main(["--self-check"]) == 0
    assert not list(io_path(deep_folder).iterdir())


@pytest.mark.parametrize(
    "args,code,channel,expected",
    [
        (["--help"], 0, "stdout", "团队服务"),
        (["serve", "--help"], 0, "stdout", "监听 IP"),
        (["serve", "--data-dir", "missing"], 1, "stderr", "没有团队数据库"),
    ],
)
def test_team_cli_pipe_preserves_utf8_in_help_and_errors(tmp_path, args, code, channel, expected):
    src = Path(__file__).resolve().parents[2] / "src"
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        USERPROFILE=str(tmp_path),
        PYTHONPATH=str(src),
        PYTHONIOENCODING="cp936" if os.name == "nt" else "utf8",
    )
    result = subprocess.run(
        [sys.executable, "-B", "-m", "skill_manager.team.server", *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == code
    assert expected in getattr(result, channel).decode("utf-8")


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
        "UPDATE approved_evaluations SET results='[]'",
        "UPDATE approved_evaluations SET evaluation=42",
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
