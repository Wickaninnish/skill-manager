"""Local-only HTTPS exercise with temporary teams. No user trust store or firewall changes."""

import multiprocessing
import os
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.packages import inspect
from skill_manager.team import lan, lan_tls
from skill_manager.team.bundle import pack, safe_text
from skill_manager.team.client import Client
from skill_manager.team.integration import prepare_install
from skill_manager.team.lan import LanClient, LanService, local_addresses, parse_invite
from skill_manager.team.protocol import (
    TeamError,
    decode_bundle,
    encode_bundle,
    json_bytes,
    read_json,
)
from skill_manager.team.registry import Registry

HOST = "127.0.0.1"


@pytest.fixture
def team(tmp_path):
    registry = Registry(tmp_path / "私有 团队")
    owner = registry.create("研发组", "管理员")
    member = registry.call(owner["token"], "add_member", name="张三", role="reader")
    return registry, owner, member


@pytest.fixture
def running(team):
    registry, _, member = team
    service = LanService(registry, HOST, 0).start()
    try:
        yield service, service.invite(member["token"], "研发组", "张三")
    finally:
        service.stop()


def test_member_invite_and_restart_with_no_global_trust(team, running, monkeypatch):
    registry, owner, member = team
    service, text = running
    assert service.running and service.endpoint == f"https://127.0.0.1:{service.port}"
    assert text.startswith("SM-LAN1.") and len(text) <= 2048
    with monkeypatch.context() as m:
        m.setattr(socket, "create_connection", lambda *_: pytest.fail("解析不得连接主机"))
        parsed = parse_invite(" \n" + text + "\n")
        assert parsed.team_name == "研发组" and parsed.member_name == "张三"
        assert parsed.endpoint == service.endpoint
        assert parsed.fingerprint == service.fingerprint and len(parsed.fingerprint.split()) == 16
        assert member["token"] not in repr(parsed)
        client = parsed.client()
        assert isinstance(client, LanClient)
    # A client with system trust alone must not send credentials to this service.
    with pytest.raises(TeamError, match="HTTPS 证书"):
        Client(service.endpoint, member["token"]).call("snapshot")
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.invalid")
    assert client.call("snapshot")["me"] == member["member"]
    with pytest.raises(TeamError) as err:
        client.call("add_member", name="不允许", role="admin")
    assert err.value.status == 403
    with pytest.raises(TeamError):
        service.invite(member["token"], "研发组", "管理员")
    with pytest.raises(TeamError):
        service.invite(owner["token"], "另一个组", "管理员")
    with pytest.raises(TeamError):
        safe_text(text, 2048)
    client.close()
    assert not client._token and member["token"] not in repr(vars(client))
    with pytest.raises(TeamError, match="已退出"):
        client.call("snapshot")
    with pytest.raises(TeamError):
        service.start()
    service.stop()
    service.stop()
    assert not service.running
    with pytest.raises(TeamError):
        service.invite(member["token"], "研发组", "张三")
    with pytest.raises(OSError):
        socket.create_connection((HOST, service.port), timeout=0.3)
    service.start()
    assert parsed.fingerprint == service.fingerprint
    assert parsed.client().call("snapshot")["team_id"] == owner["team_id"]
    audit = registry.call(owner["token"], "audit")
    assert "SM-LAN1." not in str(audit) and member["token"] not in str(audit)
    assert not any(
        member["token"].encode("ascii") in p.read_bytes() for p in registry.folder.iterdir()
    )


def test_renewal_and_revocation_take_effect_immediately(team, running):
    registry, owner, member = team
    service, invitation = running
    old = parse_invite(invitation).client()
    previous = old.call("snapshot")["me"]
    rotated = registry.call(
        owner["token"], "rotate", id=previous["id"], revision=previous["revision"]
    )
    for stale in (old, parse_invite(invitation).client()):
        with pytest.raises(TeamError) as err:
            stale.call("snapshot")
        assert err.value.status == 401
    with pytest.raises(TeamError):
        service.invite(member["token"], "研发组", "张三")
    renewed = parse_invite(service.invite(rotated["token"], "研发组", "张三")).client()
    current = renewed.call("snapshot")["me"]
    registry.call(
        owner["token"],
        "member",
        id=current["id"],
        revision=current["revision"],
        role="reader",
        active=False,
    )
    with pytest.raises(TeamError) as err:
        renewed.call("snapshot")
    assert err.value.status == 401


def test_wrong_server_cannot_receive_the_bearer_even_at_same_address(
    running, tmp_path, monkeypatch
):
    service, invitation = running
    client = parse_invite(invitation).client()
    client.call("snapshot")
    service.stop()
    other = Registry(tmp_path / "不同团队")
    other.create("研发组", "管理员")
    received = []
    monkeypatch.setattr(other, "call", lambda *a, **kw: received.append(True))
    substitute = LanService(other, HOST, service.port).start()
    try:
        assert substitute.endpoint == service.endpoint
        assert substitute.fingerprint != service.fingerprint
        with pytest.raises(TeamError, match="HTTPS 证书"):
            client.call("snapshot")
        client.endpoint = client.endpoint.replace("https://", "http://")
        with pytest.raises(TeamError, match="未发送令牌"):
            client.call("snapshot")
        assert not received
    finally:
        substitute.stop()


def test_recheck_invited_identity_before_accepting_login(team, running, monkeypatch):
    registry, owner, _ = team
    _, invitation = running
    wrong_member = registry.call(owner["token"], "snapshot")
    client = parse_invite(invitation).client()
    monkeypatch.setattr(client, "_send", lambda *args: wrong_member)
    with pytest.raises(TeamError, match="身份"):
        client.call("snapshot")
    assert not client._token


def test_reject_corrupted_invite_and_unsafe_fields_without_connecting(team, running, monkeypatch):
    _, _, member = team
    service, text = running
    prefix, payload, signature = text.split(".")
    parsed = read_json(lan._decode(payload))
    monkeypatch.setattr(socket, "create_connection", lambda *_: pytest.fail("不应联网"))
    inputs = [
        None,
        3,
        "",
        text[:48],
        text + ".",
        text + "x",
        "x" * 2049,
        "SM-LAN1.!.x",
        f"{prefix}.{payload}.bad",
        "SM-LAN2." + payload + "." + signature,
    ]
    # Check both signed and unsigned changes. A valid signature never authorizes a
    # public destination, mismatched certificate, invalid name or unknown field.
    for change in (
        {"team": "替换"},
        {"member": member["token"]},
        {"team": "\u202e欺骗"},
        {"host": "example.org"},
        {"host": "0.0.0.0"},
        {"host": "1.1.1.1"},
        {"host": "10.12.12.12"},
        {"port": 0},
        {"port": 2**16},
        {"port": True},
        {"mid": 0},
        {"tid": None},
        {"token": {"value": member["token"]}},
        {"cert": "not-a-cert"},
        {"url": "https://other.example"},
    ):
        msg = prefix + "." + lan._encode(json_bytes({**parsed, **change}))
        inputs.append(msg + "." + signature)
        if change != {"team": "替换"}:
            inputs.append(msg + "." + lan._encode(lan_tls.sign(service._key, msg.encode("ascii"))))
    for value in inputs:
        with pytest.raises(TeamError) as err:
            parse_invite(value)
        assert member["token"] not in str(err.value)


def test_long_unicode_names_fit_single_invitation(tmp_path):
    registry = Registry(tmp_path / "长名称")
    team_name = "🌱" * 64
    person = "📖" * 64
    owner = registry.create(team_name, "管理员")
    token = registry.call(owner["token"], "add_member", name=person, role="publisher")["token"]
    service = LanService(registry, HOST, 0).start()
    try:
        invitation = service.invite(token, team_name, person)
        assert len(invitation) <= 2048
        assert parse_invite(invitation).client().call("snapshot")["me"]["name"] == person
    finally:
        service.stop()


def test_local_addresses_without_loopback_public_or_duplicates(monkeypatch):
    entries = [
        "192.168.1.22",
        "172.16.8.5",
        "10.1.1.1",
        "192.168.1.22",
        HOST,
        "1.2.3.4",
        "169.254.5.4",
        "100.64.0.2",
        "0.0.0.0",
        "172.32.0.1",
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: [(None, (ip, 0)) for ip in entries])
    assert local_addresses() == ["10.1.1.1", "172.16.8.5", "192.168.1.22"]


@pytest.mark.parametrize(
    "host",
    [
        "::",
        "::1",
        "0.0.0.0",
        "8.8.8.8",
        "lan.example",
        "127.0.0.2",
        "127.1",
        "192.168.01.5",
        "172.32.0.1",
        "169.254.3.2",
        None,
        0,
    ],
)
def test_host_must_be_explicit_private_ipv4(host):
    with pytest.raises(TeamError):
        LanService(None, host)


def test_refuse_occupied_port_missing_team_and_unrecognized_pem(team, running, tmp_path):
    registry, _, _ = team
    service, _ = running
    with pytest.raises(TeamError):
        LanService(Registry(tmp_path / "不存在"), HOST).start()
    for port in (-1, True, 65536, "8765"):
        with pytest.raises(TeamError):
            LanService(registry, HOST, port)
    duplicate = LanService(registry, HOST, service.port)
    with pytest.raises(TeamError, match="端口"):
        duplicate.start()
    assert not duplicate.running
    service.stop()
    path = registry.folder / "lan-127.0.0.1.pem"
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
    path.write_bytes(b"preserve this data")
    with pytest.raises(TeamError, match="证书"):
        service.start()
    assert not service.running and path.read_bytes() == b"preserve this data"


def test_reject_hard_link_to_private_key(team, running, tmp_path, monkeypatch):
    registry, _, _ = team
    service, _ = running
    service.stop()
    path = registry.folder / "lan-127.0.0.1.pem"
    try:
        (tmp_path / "alias.pem").hardlink_to(path)
    except PermissionError:
        # Restricted Windows profiles can observe link counts but not create links.
        original = Path.lstat

        def linked(target):
            info = original(target)
            if target == path:
                return SimpleNamespace(st_mode=info.st_mode, st_nlink=2, st_file_attributes=0)
            return info

        monkeypatch.setattr(Path, "lstat", linked)
    with pytest.raises(TeamError, match="证书"):
        service.start()
    assert not service.running


def test_expired_identity_is_rotated_on_next_start(running, monkeypatch):
    service, invitation = running
    old = service.fingerprint
    service.stop()

    class Later(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime.now(tz) + timedelta(days=370)

    monkeypatch.setattr(lan_tls, "datetime", Later)
    with pytest.raises(TeamError):
        parse_invite(invitation)
    service.start()
    assert service.fingerprint != old


def _install_from_invite(folder, text):
    """Fresh member process. Only the invite and an empty local workspace cross the boundary."""
    client = parse_invite(text).client()
    snapshot = client.call("snapshot")
    (release,) = snapshot["releases"]
    contents = client.call("download", id=release["id"], digest=release["digest"])
    client.close()
    lib = Library(folder / "warehouse")
    target = folder / "skills"
    target.mkdir()
    root = lib.register("临时目标", target)
    plan = prepare_install(
        lib,
        Snapshot(),
        None,
        snapshot["team_id"],
        release,
        decode_bundle(contents["bundle"]),
        [root],
    )
    plan.apply(lib, Snapshot(), None)


def test_member_in_separate_process_joins_and_installs_approved_skill(team, running, tmp_path):
    registry, owner, _ = team
    service, invitation = running
    author = registry.call(owner["token"], "add_member", name="作者", role="publisher")
    publisher = parse_invite(service.invite(author["token"], "研发组", "作者")).client()
    publisher.call("snapshot")
    skill = tmp_path / "delivery"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: delivery\ndescription: 核验交付文件\n---\n核验版本和文件。\n", encoding="utf8"
    )
    pending = publisher.call(
        "submit",
        bundle=encode_bundle(pack(skill)),
        digest=inspect(skill).digest,
        base=0,
        version="1.0",
        notes="首版",
    )["release"]
    publisher.close()
    assert not parse_invite(invitation).client().call("snapshot")["releases"]
    approved = registry.call(
        owner["token"],
        "review",
        id=pending["id"],
        revision=pending["revision"],
        approve=True,
        comment="完成验收",
    )["release"]
    destination = tmp_path / "成员空间"
    destination.mkdir()
    child = multiprocessing.get_context("spawn").Process(
        target=_install_from_invite, args=(destination, invitation)
    )
    child.start()
    child.join(30)
    if child.is_alive():
        child.terminate()
        child.join(5)
        pytest.fail("独立成员进程超时")
    assert child.exitcode == 0
    assert inspect(destination / "skills" / "delivery").digest == approved["digest"]
    event = registry.call(owner["token"], "audit")["audit"][0]
    assert event["action"] == "download" and event["actor"] == "张三"
