"""A member keeps a local install while the team moves to a restored host."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.packages import inspect
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.integration import installed, prepare_install
from skill_manager.team.lan import LanService, parse_invite
from skill_manager.team.maintenance import backup, restore
from skill_manager.team.protocol import TeamError, decode_bundle, encode_bundle
from skill_manager.team.registry import Registry


def _publish(author, reviewer, folder, version, base):
    (folder / "SKILL.md").write_text(
        f"---\nname: handoff\ndescription: 核对交接结果\nversion: '{version}'\n---\n"
        f"核对文件和版本 {version}。\n",
        encoding="utf8",
    )
    draft = author.call(
        "submit",
        bundle=encode_bundle(pack(folder)),
        digest=inspect(folder).digest,
        base=base,
        version=version,
        notes="更新交接步骤",
    )["release"]
    return reviewer.call(
        "review", id=draft["id"], revision=draft["revision"], approve=True, comment="核对通过"
    )["release"]


def _install(invitation, lib, expected, targets):
    with closing(parse_invite(invitation).client()) as member:
        data = member.call("snapshot")
        assert [row for row in data["releases"] if row["current"]] == [expected]
        downloaded = member.call("download", id=expected["id"], digest=expected["digest"])
        plan = prepare_install(
            lib,
            Snapshot(),
            None,
            member.team_id,
            expected,
            decode_bundle(downloaded["bundle"]),
            targets,
        )
        assert plan is not None
        plan.apply(lib, Snapshot(), None)
        assert installed(lib, member.team_id, expected).team_version == expected["version"]


def test_reinvited_member_can_update_and_undo_in_place_after_restore():
    # Discard both teams' ephemeral keys and leave space for digest paths on Windows.
    with TemporaryDirectory(prefix="team-") as scratch:
        root = Path(scratch)
        live = Registry(root / "原主机")
        created = live.create("交接组", "管理员")
        admin = LocalClient(live.folder, created["token"])
        admin.call("snapshot")
        author = LocalClient(
            live.folder, admin.call("add_member", name="作者", role="publisher")["token"]
        )
        author.call("snapshot")
        reader = admin.call("add_member", name="使用者", role="reader")
        source = root / "source"
        source.mkdir()
        old = _publish(author, admin, source, "1.0", 0)
        lib = Library(root / "仓库")
        target = root / "skills"
        target.mkdir()
        rid = lib.register("演练平台", target)
        service = LanService(live, "127.0.0.1", 0).start()
        try:
            invitation = service.invite(reader["token"], "交接组", "使用者")
            _install(invitation, lib, old, [rid])
            new = _publish(author, admin, source, "2.0", old["id"])
            backup(live, root / "备份")
        finally:
            service.stop()
            admin.close()
            author.close()
        copy = target / "handoff"
        assert inspect(copy).digest == old["digest"]

        recovered = Registry(root / "新主机")
        restore(recovered, root / "备份")
        owner = LocalClient(recovered.folder, recovered.recover_admin("管理员")["token"])
        data = owner.call("snapshot")
        assert data["team_id"] == created["team_id"]
        row = next(m for m in data["members"] if m["id"] == reader["member"]["id"])
        assert row["active"] and not row["has_token"]
        with pytest.raises(TeamError) as error:
            LocalClient(recovered.folder, reader["token"]).call("snapshot")
        assert error.value.status == 401
        renewed = owner.call("rotate", id=row["id"], revision=row["revision"])
        owner.close()
        service = LanService(recovered, "127.0.0.1", 0).start()
        try:
            assert service.fingerprint != parse_invite(invitation).fingerprint
            invitation = service.invite(renewed["token"], "交接组", "使用者")
            _install(invitation, lib, new, [])
        finally:
            service.stop()
        assert inspect(copy).digest == new["digest"]
        assert len(lib.inventory()) == 1
        lib.restore(lib.history()[0]["id"])
        assert inspect(copy).digest == old["digest"]
        assert installed(lib, created["team_id"], old).team_version == "1.0"
