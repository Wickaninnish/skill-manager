"""The desktop must use only explicitly selected, authenticated team services."""

import asyncio
import http.client
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from email.message import Message
from io import BytesIO

import pytest

from skill_manager.library.packages import inspect
from skill_manager.team import client, server
from skill_manager.team.bundle import pack
from skill_manager.team.client import Client, LocalClient, address
from skill_manager.team.protocol import (
    MAX_REQUEST,
    MAX_RESPONSE,
    OPERATIONS,
    PREFIX,
    TeamError,
    decode_bundle,
    encode_bundle,
    json_bytes,
    read_json,
)
from skill_manager.team.registry import OPERATIONS as ACTIONS
from skill_manager.team.registry import Registry

TOKEN = "A" * 43


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://Team.Example.COM:8765/", "https://team.example.com:8765"),
        ("https://team.example.com/apps/team/", "https://team.example.com/apps/team"),
        ("http://localhost", "http://127.0.0.1"),
        ("http://[::1]:8765/", "http://[::1]:8765"),
        ("http://127.0.0.1:8765", "http://127.0.0.1:8765"),
    ],
)
def test_address_normalizes_only_explicit_endpoints(value, expected):
    assert address(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "localhost",
        "htps://example.com",
        "ftp://127.0.0.1",
        "https://team.example.com#secret",
        "https://team.example.com?key=secret",
        "https://a@b",
        "https://a:pw@b",
        "http://127.0.0.1.example.com",
        "http://localhost.example.com",
        "http://[::]",
        "http://example.com",
        "http://192.168.1.7:5555",
        "http://127.1",
        "http://0.0.0.0",
        "https://[::1]another",
        "https://a:0",
        "https://a:65536",
        "https://a:",
        "https://a:-1",
        "https://a../",
        "https://-a/",
        "https://a/../x",
        "https://a///x",
        "https://a/%2e/x",
        "https://a/\\b",
        "https://a/ x",
        "https://a\r\nAuthorization:X",
        "https://a." + "x" * 64,
    ],
)
def test_address_rejects_ambiguous_destinations_before_sending_credentials(value):
    with pytest.raises(TeamError):
        Client(value, TOKEN)


@pytest.mark.parametrize("token", [None, 123, "a", "a" * 44, TOKEN + "\n", "-" * 42 + " "])
def test_token_shape_checked_before_contacting_any_service(token):
    with pytest.raises(TeamError) as error:
        Client("https://team.example", token)
    assert error.value.status == 401


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"null",
        b"[]",
        b"{}",
        b"abc",
        b'{"a":0,"a":1}',
        b'{"d":{"x":0,"x":1}}',
        b'{"n":NaN}',
        b'{"n":1e999}',
        b'{"n":-Infinity}',
        b'{"x":"\xff"}',
        b'{"x":"\\ud800"}',
    ],
)
def test_only_unambiguous_json_objects(body):
    if body == b"{}":
        assert read_json(body) == {}
    else:
        with pytest.raises(TeamError):
            read_json(body)


@pytest.mark.parametrize("bad", [None, "", 1, "**", "abc", "AA==\n"])
def test_invalid_base64_payload(bad):
    with pytest.raises(TeamError):
        decode_bundle(bad)


@pytest.fixture
def initialized(tmp_path):
    registry = Registry(tmp_path / "服务")
    owner = registry.create("研发团队", "管理员")
    return registry, owner


def rpc(registry, op="snapshot", *, token=TOKEN, body=b"{}", extra=(), **changes):
    headers = [(b"content-type", b"application/json")]
    if token:
        headers.append((b"authorization", b"Bearer " + token.encode()))
    scope = dict(type="http", method="POST", path=PREFIX + op, headers=headers + list(extra))
    scope.update(changes)
    requests = iter(
        [
            {"type": "http.request", "body": body[:1], "more_body": True},
            {"type": "http.request", "body": body[1:], "more_body": False},
        ]
    )
    sent = []

    async def receive():
        return next(requests)

    async def send(message):
        sent.append(message)

    asyncio.run(server.TeamAPI(registry)(scope, receive, send))
    head, content = sent
    headers = dict(head["headers"])
    assert int(headers[b"content-length"]) == len(content["body"])
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert not any(key.startswith(b"access-control-allow") for key in headers)
    assert not token or token.encode() not in content["body"]
    return head["status"], read_json(content["body"])


def test_service_requires_member_and_explicit_team_per_action(initialized):
    registry, owner = initialized
    assert set(ACTIONS) == OPERATIONS
    assert rpc(registry, token=None)[0] == 401
    assert rpc(registry, token="a" * 42)[0] == 401
    assert rpc(registry)[0] == 401
    token = owner["token"]
    status, data = rpc(registry, token=token)
    assert status == 200 and data["team"]["id"] == owner["team_id"]
    assert rpc(registry, "audit", token=token)[0] == 409
    assert rpc(registry, "audit", token=token, body=b'{"_team":"other"}')[0] == 409
    assert (
        rpc(registry, "audit", token=token, body=json_bytes({"_team": owner["team_id"]}))[0] == 200
    )
    for action in ("init", "recover-admin", "create", "recover_admin", "login", "exec"):
        assert rpc(registry, action, token=token)[0] == 404


@pytest.mark.parametrize(
    ("args", "status"),
    [
        ({"query_string": b"token=1"}, 404),
        ({"method": "GET"}, 405),
        ({"method": "OPTIONS"}, 405),
        ({"extra": [(b"Authorization", b"x")]}, 400),
        ({"extra": [(b"content-type", b"text/plain")]}, 400),
        ({"extra": [(b"content-encoding", b"gzip")]}, 415),
        ({"extra": [(b"content-length", b"3")]}, 400),
        ({"extra": [(b"content-length", b"-1")]}, 413),
        ({"extra": [(b"content-length", str(MAX_REQUEST + 1).encode())], "op": "submit"}, 413),
        ({"extra": [(b"content-length", b"131073")]}, 413),
        ({"body": b'{"self":123}'}, 400),
        ({"body": b'{"_op":"audit"}'}, 400),
        ({"body": b'{"token":"other"}'}, 400),
        ({"body": b'{"op":"add_member"}'}, 400),
        ({"body": b'{"a":1,"a":2}'}, 400),
    ],
)
def test_service_rejects_invalid_protocol_envelopes(args, status):
    assert rpc(None, **args)[0] == status


def test_service_caps_streamed_requests_and_redacts_internal_failures(initialized, monkeypatch):
    registry, owner = initialized
    assert rpc(registry, body=b"x" * 131073)[0] == 413
    monkeypatch.setattr(server, "MAX_REQUEST", 32)
    assert rpc(registry, "submit", body=b"x" * 33)[0] == 413
    monkeypatch.setattr(server, "MAX_RESPONSE", 32)
    assert rpc(registry, token=owner["token"])[0] == 413

    def fail(token, *_a, **_kw):
        raise RuntimeError(f"do not echo {token} {registry.db}")

    monkeypatch.setattr(registry, "call", fail)
    status, data = rpc(registry, token=owner["token"])
    assert status == 500 and str(registry.db) not in str(data)


def test_session_is_bound_to_original_team_member_and_logs_out(initialized, monkeypatch):
    registry, owner = initialized
    session = LocalClient(registry.folder, owner["token"])
    with pytest.raises(TeamError, match="核对团队"):
        session.call("audit")
    snapshot = session.call("snapshot")
    for invalid in ({"_team": "other"}, {"token": "other"}, {"_x": True}):
        with pytest.raises(TeamError):
            session.call("snapshot", **invalid)
    with pytest.raises(TeamError):
        session.call("recover_admin")
    other = Registry(registry.folder.parent / "second")
    token = other.create("另一组", "另一个用户")["token"]
    monkeypatch.setattr(session, "_send", lambda *_: other.call(token, "snapshot"))
    with pytest.raises(TeamError, match="团队身份"):
        session.call("snapshot")
    member = registry.call(owner["token"], "add_member", name="另一位", role="reader")
    monkeypatch.setattr(session, "_send", lambda *_: registry.call(member["token"], "snapshot"))
    with pytest.raises(TeamError, match="登录身份"):
        session.call("snapshot")
    session.close()
    assert not session._token and session.team_id == snapshot["team_id"]
    with pytest.raises(TeamError, match="已退出"):
        session.call("snapshot")


class Response(BytesIO):
    def __init__(self, status=200, raw=b"{}", media="application/json", length=None):
        super().__init__(raw)
        self.status, self.length = status, length
        self.headers = Message()
        self.headers["Content-Type"] = media
        self.headers["Location"] = "https://other.example"

    def read1(self, n):
        data = super().read1(n)
        if self.length is not None:
            self.length -= len(data)
        return data


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (Response(302), "重定向"),
        (Response(200, b"html", "text/html"), "团队数据"),
        (Response(length=MAX_RESPONSE + 1), "超过大小"),
        (Response(length=3), "不完整"),
        (Response(400, json_bytes({"error": "错 " + TOKEN})), "错 …"),
        (Response(401, b"invalid", "text/html"), "令牌已失效"),
        (Response(403, b"no access", "text/html"), "无权执行"),
        (Response(404, b"not found"), "未找到团队"),
        (Response(502, b'{"error":1}'), "无法完成操作"),
        (Response(), "格式无效"),
        (TimeoutError(), "超时"),
        (ssl.SSLCertVerificationError(), "HTTPS 证书"),
        (http.client.BadStatusLine("err"), "中断"),
    ],
)
def test_no_redirect_secret_echo_or_implicit_proxy(monkeypatch, response, expected):
    calls = []

    class Connection:
        def __init__(self, host, port, timeout):
            calls.append((host, port, timeout))

        def request(self, method, path, body, headers):
            assert path == "/gateway" + PREFIX + "snapshot"
            assert method == "POST" and body == b"{}"
            assert headers["Authorization"] == "Bearer " + TOKEN

        def getresponse(self):
            if isinstance(response, Exception):
                raise response
            return response

        def close(self):
            calls.append("closed")

    monkeypatch.setenv("HTTPS_PROXY", "https://other.example")
    monkeypatch.setattr(client.http.client, "HTTPSConnection", Connection)
    with pytest.raises(TeamError, match=expected) as exc:
        Client("https://team.example:1234/gateway/", TOKEN, timeout=2).call("snapshot")
    assert TOKEN not in str(exc.value) and calls == [("team.example", 1234, 2), "closed"]
    if getattr(response, "status", None) in (401, 403, 404):
        assert exc.value.status == response.status


def test_refuse_oversized_or_unpinned_requests(monkeypatch):
    session = Client("https://team.example", TOKEN)
    monkeypatch.setattr(client, "MAX_REQUEST", 10)
    with pytest.raises(TeamError, match="超过"):
        session.call("snapshot", unexpected="x" * 10)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"host": "0.0.0.0"},
        {"host": "::"},
        {"host": "192.168.1.10"},
        {"host": "team.example"},
        {"host": "127.0.0.1", "key": "private.key"},
        {"cert": "server.pem"},
        {"port": 65536},
    ],
)
def test_service_refuses_unprotected_remote_bindings(initialized, kwargs):
    with pytest.raises(TeamError):
        server.make_server(initialized[0], **kwargs)


def test_operator_commands_are_local_and_do_not_overwrite_secrets(tmp_path, capsys):
    folder = tmp_path / "private data"
    path = folder / "first.team-token"
    args = ["--data-dir", str(folder), "--admin", "本机管理员"]
    create = ["init", *args, "--name", "研发"]
    assert server.main(create) == 1
    assert not folder.exists()
    assert server.main([*create, "--token-file", str(path)]) == 0
    first = path.read_text().strip()
    registry = Registry(folder)
    assert registry.call(first, "snapshot")["me"]["role"] == "admin"
    recover = ["recover-admin", *args, "--token-file"]
    assert server.main([*recover, str(path)]) == 1 and path.read_text().strip() == first
    assert server.main([*recover, str(folder / "team.db-wal")]) == 1
    assert server.main([*recover, str(tmp_path / "other.team-token")]) == 0
    second = (tmp_path / "other.team-token").read_text().strip()
    assert second != first and registry.call(second, "snapshot")["me"]["name"] == "本机管理员"
    with pytest.raises(TeamError):
        registry.call(first, "snapshot")
    out = capsys.readouterr()
    assert all(t not in out.out + out.err for t in (first, second))


@pytest.mark.parametrize("failure", ["full", "partial"])
def test_operator_delivery_failure_preserves_admin_access(
    tmp_path, initialized, monkeypatch, failure
):
    registry, owner = initialized
    token_file = tmp_path / "new.team-token"
    before = registry.call(owner["token"], "snapshot")

    def full(*_):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        if failure == "full":
            patch.setattr(server.os, "fsync", full)
        else:
            write = server.os.write
            patch.setattr(server.os, "write", lambda fd, data: write(fd, data[:10]))
        status = server.main(
            [
                "recover-admin",
                "--admin",
                before["me"]["name"],
                "--data-dir",
                str(registry.folder),
                "--token-file",
                str(token_file),
            ]
        )
    assert status == 1 and not token_file.exists()
    assert registry.call(owner["token"], "snapshot") == before


@contextmanager
def serve(registry):
    pytest.importorskip("uvicorn")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        service = server.make_server(registry, port=0)
        worker = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while worker.is_alive() and not service.started and time.monotonic() < deadline:
                time.sleep(0.01)
            assert service.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            service.should_exit = True
            worker.join(10)
            assert not worker.is_alive()


def test_four_real_clients_publish_approve_install_and_revoke(initialized, tmp_path):
    registry, owner = initialized
    with serve(registry) as endpoint:
        admin = Client(endpoint, owner["token"])
        admin.call("snapshot")
        clients = {}
        for role in ("reviewer", "publisher", "reader"):
            account = admin.call("add_member", name=role, role=role)
            clients[role] = Client(endpoint, account["token"])
            assert clients[role].call("snapshot")["me"] == account["member"]
        author, checker, reader = (clients[r] for r in ("publisher", "reviewer", "reader"))
        cases = [{"kind": "manual", "value": "确认输出包括检查依据"}]
        checker.call(
            "suite",
            slug="check",
            cases=cases,
            revision=checker.call("snapshot")["team"]["revision"],
        )
        skill = tmp_path / "check"
        skill.mkdir()
        (skill / "SKILL.md").write_text(
            "---\nname: check\ndescription: 汇总结果\n---\n输出检查依据。", encoding="utf8"
        )
        packed = pack(skill)
        draft = author.call(
            "submit",
            bundle=encode_bundle(packed),
            version="1.0",
            notes="初稿",
            base=0,
            digest=inspect(skill).digest,
        )["release"]
        assert draft["waiting"] == 1 and not reader.call("snapshot")["releases"]
        ident = draft["id"]
        with pytest.raises(TeamError):
            checker.call(
                "review", id=ident, revision=draft["revision"], approve=True, comment="缺验收"
            )
        reviewed = checker.call(
            "attest",
            id=ident,
            revision=draft["revision"],
            index=0,
            passed=True,
            comment="包含检查依据",
        )["release"]
        published = checker.call(
            "review", id=ident, revision=reviewed["revision"], approve=True, comment="同意发布"
        )["release"]
        assert reader.call("snapshot")["releases"][0] == published
        detail = reader.call("detail", id=ident)
        assert detail["attestations"][0]["actor"] == "reviewer"
        assert detail["approval"]["report"]["attestations"] == detail["attestations"]
        # Legacy HTTP clients validate an exact v1 schema. Without opt-in they retain it.
        status, old = rpc(
            registry,
            "detail",
            token=owner["token"],
            body=json_bytes({"_team": owner["team_id"], "id": ident}),
        )
        assert status == 200 and old == {
            k: v for k, v in detail.items() if k not in ("approval", "reevaluation")
        }
        downloaded = reader.call("download", id=ident, digest=published["digest"])
        assert decode_bundle(downloaded["bundle"]) == packed
        person = reader.call("snapshot")["me"]
        admin.call(
            "member", id=person["id"], revision=person["revision"], active=False, role="reader"
        )
        with pytest.raises(TeamError) as exc:
            reader.call("download", id=ident, digest=published["digest"])
        assert exc.value.status == 401
        assert any(event["action"] == "download" for event in admin.call("audit")["audit"])
