"""Private IPv4 hosting and member-scoped, certificate-bound LAN invitations.

An invitation is a reusable secret. The administrator must hand it to its owner
over a trusted channel. Validate the displayed fingerprint out of band.
"""

import base64
import hashlib
import http.client
import ipaddress
import os
import re
import socket
import ssl
import stat
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..library.packages import linked
from .bundle import safe_text
from .client import Client
from .protocol import TOKEN, TeamError, json_bytes, read_json
from .server import make_server

_PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_INVITE = "SM-LAN1."
_INVALID = "邀请不完整、已变化或证书已过期，请核对设备时间并向管理员索取完整邀请"
_HOST = "请选择本机的局域网 IPv4 地址"
_KEYS = "无法核对本机团队证书和私钥，请检查主机时间、文件权限或恢复原文件"


def _crypto():
    try:
        from . import lan_tls
    except ImportError:
        raise TeamError("缺少局域网证书组件，请安装完整版 Skill Manager") from None
    return lan_tls


def _ip(value):
    if isinstance(value, str):
        try:
            ip = ipaddress.IPv4Address(value)
            if value == str(ip) and (value == "127.0.0.1" or any(ip in n for n in _PRIVATE)):
                return ip
        except ValueError:
            pass
    raise TeamError(_HOST)


def local_addresses():
    """Suggest addresses of this host. Binding still requires an explicit choice."""
    found = set()
    try:
        for *_, (address, _) in socket.getaddrinfo(
            socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM
        ):
            try:
                ip = _ip(address)
            except TeamError:
                continue
            if not ip.is_loopback:
                found.add(ip)
    except OSError:
        pass
    return [str(ip) for ip in sorted(found)]


def _fingerprint(der):
    return hashlib.sha256(der).digest().hex(" ", 2).upper()


def _encode(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]+", value, re.ASCII):
        raise TeamError(_INVALID)
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if _encode(raw) != value:
        raise TeamError(_INVALID)
    return raw


def _identity(folder, ip):
    """Keep one local-only PEM per address. Never replace an unrecognized file."""
    tls = _crypto()
    path = folder / f"lan-{ip}.pem"
    if linked(path):
        raise TeamError(_KEYS)
    if path.exists():
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > 4096
            or (os.name != "nt" and info.st_mode & 0o077)
        ):
            raise TeamError(_KEYS)
        key, cert = tls.load(path.read_bytes(), ip)
        if cert is not None:
            return path, key, cert
    else:
        info = None
    key, cert, pem = tls.create(ip)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".identity-") as tmp:
        staged = Path(tmp) / "tls.pem"
        with os.fdopen(os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(pem)
            f.flush()
            os.fsync(f.fileno())
        if info is None:
            # Exclusive publication avoids two hosts handing out different pins.
            if os.name == "nt":
                staged.rename(path)
            else:
                os.link(staged, path)
        else:
            if linked(path) or not os.path.samestat(info, path.lstat()):
                raise TeamError(_KEYS)
            staged.replace(path)
    return path, key, cert


class _PinnedConnection(http.client.HTTPSConnection):
    """Check on the very socket used for HTTP, before any headers can be sent."""

    def __init__(self, dest, der, timeout):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=der)
        super().__init__(dest.hostname, dest.port, timeout=timeout, context=context)
        self._der = der

    def connect(self):
        super().connect()
        if self.sock.getpeercert(binary_form=True) != self._der:
            self.close()
            raise TeamError("主机证书与邀请不符，未发送令牌，请联系管理员", 502)


class LanClient(Client):
    """Use only this invitation's endpoint and certificate, with no system roots."""

    def __init__(self, invitation):
        super().__init__(invitation.endpoint, invitation._token)
        self._endpoint = invitation.endpoint
        self._der = invitation._der
        self._expected = (
            invitation._team_id,
            invitation.team_name,
            invitation._member_id,
            invitation.member_name,
        )

    def _connection(self, dest):
        if dest.geturl() != self._endpoint or dest.scheme != "https":
            raise TeamError("团队地址与邀请不符，未发送令牌", 409)
        return _PinnedConnection(dest, self._der, self.timeout)

    def call(self, op, **fields):
        result = super().call(op, **fields)
        if op == "snapshot" and self._expected != (
            result["team_id"],
            result["team"]["name"],
            result["me"]["id"],
            result["me"]["name"],
        ):
            self.close()
            raise TeamError("团队或成员身份与邀请不符，请联系管理员", 409)
        return result


@dataclass(frozen=True)
class Invitation:
    team_name: str
    member_name: str
    endpoint: str
    _team_id: str
    _member_id: int
    _der: bytes = field(repr=False)
    _token: str = field(repr=False)

    @property
    def fingerprint(self):
        return _fingerprint(self._der)

    def client(self):
        return LanClient(self)


def parse_invite(text):
    """Local inspection only. Nothing is sent until the member explicitly joins."""
    if not isinstance(text, str) or len(text) > 2048:
        raise TeamError(_INVALID)
    tls = _crypto()
    try:
        prefix, payload, signature = text.strip().split(".")
        if prefix + "." != _INVITE:
            raise TeamError(_INVALID)
        data = read_json(_decode(payload))
        if data.keys() != {"host", "port", "team", "tid", "member", "mid", "token", "cert"}:
            raise TeamError(_INVALID)
        ip, port = _ip(data["host"]), data["port"]
        if (
            type(port) is not int
            or not 1 <= port <= 65535
            or type(data["mid"]) is not int
            or not 0 < data["mid"] < 2**63
            or not re.fullmatch("[a-f0-9]{32}", data["tid"])
            or not TOKEN.fullmatch(data["token"])
        ):
            raise TeamError(_INVALID)
        for name in (data["team"], data["member"]):
            if safe_text(name, 64) != name or len(name.splitlines()) != 1:
                raise TeamError(_INVALID)
        der = _decode(data["cert"])
        tls.verify(der, ip, (_INVITE + payload).encode("ascii"), _decode(signature))
        return Invitation(
            data["team"],
            data["member"],
            f"https://{ip}:{port}",
            data["tid"],
            data["mid"],
            der,
            data["token"],
        )
    except (ValueError, TypeError, OverflowError, *tls.ERRORS):
        raise TeamError(_INVALID) from None


class LanService:
    """One opt-in listener. Starting and stopping may block, so run them off the GUI thread."""

    def __init__(self, registry, host, port=8765):
        self.registry = registry
        self.host = str(_ip(host))
        if type(port) is not int or not 0 <= port <= 65535:
            raise TeamError("请选择有效端口")
        self.port = port
        self._lock = threading.Lock()
        self._worker = self._server = self._key = None
        self.endpoint = self.fingerprint = ""

    @property
    def running(self):
        worker, server = self._worker, self._server
        return bool(worker and server and worker.is_alive() and server.started)

    def start(self):
        with self._lock:
            if self._worker and self._worker.is_alive():
                raise TeamError("本机已有团队服务运行中或正在关闭")
            ip = _ip(self.host)
            tls = _crypto()
            if not self.registry.initialized():
                raise TeamError("请先在本机创建团队")
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            except OSError:
                raise TeamError("无法创建本机网络连接，请检查网络权限") from None
            try:
                if os.name == "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((self.host, self.port))
                self.port = sock.getsockname()[1]
                # Do not touch credentials if the address is unavailable or the port is busy.
                try:
                    path, key, cert = _identity(self.registry.folder, ip)
                except (OSError, ValueError, TypeError, OverflowError, *tls.ERRORS):
                    raise TeamError(_KEYS) from None
                self._server = make_server(self.registry, self.host, self.port, cert=path, key=path)
                self._server.config.timeout_graceful_shutdown = 3
                self._worker = threading.Thread(
                    target=self._serve, args=(sock,), daemon=True, name="SkillManagerTeam"
                )
                self._worker.start()
            except Exception as exc:
                self._key = None
                sock.close()
                if isinstance(exc, TeamError):
                    raise
                raise TeamError("无法启动服务，请确认选择了本机地址且端口未被占用") from None
            deadline = time.monotonic() + 8
            while self._worker.is_alive() and not self.running and time.monotonic() < deadline:
                time.sleep(0.02)
            if not self.running:
                self._shutdown()
                raise TeamError("本机 HTTPS 服务未能启动，请检查服务组件和证书")
            self._key, self._cert = key, cert
            self.endpoint = f"https://{ip}:{self.port}"
            self.fingerprint = _fingerprint(self._cert)
            return self

    def _serve(self, sock):
        with sock:
            try:
                self._server.run(sockets=[sock])
            except (Exception, SystemExit):
                # Uvicorn can raise SystemExit on startup. No traceback to the desktop.
                pass

    def _shutdown(self):
        self._key = None
        if self._worker and self._worker.is_alive():
            self._server.should_exit = True
            self._worker.join(6)
            if self._worker.is_alive():
                raise TeamError("仍有请求正在处理，请稍后再停止服务")
        self._worker = self._server = None

    def stop(self):
        with self._lock:
            self._shutdown()

    def invite(self, token, team_name, member_name):
        key = self._key
        if not self.running or key is None:
            raise TeamError("请先在本机启动团队服务")
        with self.registry._access(token, "snapshot", None) as (_, team, member):
            if (team["name"], member["name"]) != (team_name, member_name):
                raise TeamError("请核对本机团队和成员身份")
            data = {
                "host": self.host,
                "port": self.port,
                "team": team_name,
                "tid": team["id"],
                "member": member_name,
                "mid": member["id"],
                "token": token,
                "cert": _encode(self._cert),
            }
        message = _INVITE + _encode(json_bytes(data))
        if not self.running or self._key is not key:
            raise TeamError("本机团队服务已停止")
        invitation = message + "." + _encode(_crypto().sign(key, message.encode("ascii")))
        parse_invite(invitation)
        return invitation
