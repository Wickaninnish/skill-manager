"""Optional standalone team service. No Qt, Codex client or ambient credentials."""

import argparse
import asyncio
import io
import ipaddress
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

from skill_manager import __version__
from skill_manager.library.packages import LibraryError, component, linked
from skill_manager.library.paths import io_path

from .protocol import (
    DETAIL_HEADER,
    MAX_REQUEST,
    MAX_RESPONSE,
    OPERATIONS,
    PREFIX,
    TOKEN,
    TeamError,
    json_bytes,
    read_json,
)
from .registry import Registry


class TeamAPI:
    """A deliberately small, versioned ASGI endpoint for desktop clients."""

    def __init__(self, registry):
        self.registry = registry

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        try:
            data = await self.request(scope, receive)
            body = json_bytes(data)
            if len(body) > MAX_RESPONSE:
                raise TeamError("结果过长，请缩小范围", 413)
            status = 200
        except TeamError as exc:
            status = exc.status
            body = json_bytes({"error": str(exc)[:350]})
        except (asyncio.TimeoutError, TimeoutError):
            status, body = 408, json_bytes({"error": "接收超时，请检查网络"})
        except Exception:
            # Do not expose database paths, credentials, tracebacks or skill contents.
            status, body = 500, json_bytes({"error": "团队服务未能完成操作，请刷新后核对"})
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def request(self, scope, receive):
        path = scope.get("path", "")
        op = path.removeprefix(PREFIX)
        if not path.startswith(PREFIX) or scope.get("query_string") or op not in OPERATIONS:
            raise TeamError("未知团队接口", 404)
        if scope.get("method") != "POST":
            raise TeamError("团队接口仅支持 POST", 405)
        headers = {}
        for key, value in scope["headers"]:
            key = key.lower()
            if key in (b"authorization", b"content-type", b"content-length") and key in headers:
                raise TeamError("请求头重复")
            headers[key] = value
        auth = headers.get(b"authorization", b"")
        token = auth[7:].decode("latin1") if auth.startswith(b"Bearer ") else ""
        if not TOKEN.fullmatch(token):
            raise TeamError("需要有效的团队令牌", 401)
        if (
            headers.get(b"content-type", b"").split(b";")[0].strip().lower() != b"application/json"
            or b"content-encoding" in headers
        ):
            raise TeamError("请使用未经压缩的 JSON 请求", 415)
        length = headers.get(b"content-length", b"")
        limit = MAX_REQUEST if op == "submit" else 128 * 1024
        if length and (not length.isdigit() or len(length) > 10 or int(length) > limit):
            raise TeamError("请求内容过长", 413)
        raw = bytearray()
        async with asyncio.timeout(25):
            while True:
                part = await receive()
                if part["type"] != "http.request":
                    raise TeamError("请求已中断")
                raw.extend(part.get("body", b""))
                if len(raw) > limit:
                    raise TeamError("请求内容过长", 413)
                if not part.get("more_body"):
                    break
        if length and len(raw) != int(length):
            raise TeamError("请求内容不完整")
        fields = read_json(raw)
        if set(fields).intersection({"op", "token", "self"}) or any(
            k.startswith("_") and k != "_team" for k in fields
        ):
            raise TeamError("请求字段无效")
        if op != "snapshot" and (not isinstance(fields.get("_team"), str) or not fields["_team"]):
            raise TeamError("请先核对团队身份", 409)
        result = await asyncio.to_thread(self.registry.call, token, op, **fields)
        if op == "detail" and headers.get(DETAIL_HEADER.lower().encode("ascii")) != b"1":
            result.pop("approval", None)
            result.pop("reevaluation", None)
            for item in result["files"]:
                item.pop("execute", None)
        return result


def make_server(registry, host="127.0.0.1", port=8765, *, cert=None, key=None):
    """Only loopback listeners may omit TLS. TLS may also terminate at a local reverse proxy."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as exc:
        raise TeamError("监听地址须为本机的 IPv4 或 IPv6 地址") from exc
    if bool(cert) != bool(key) or (not cert and not ip.is_loopback):
        raise TeamError("对外监听必须同时提供证书 --cert 和私钥 --key")
    if not 0 <= port <= 65535:
        raise TeamError("端口超出有效范围")
    if not registry.initialized():
        raise TeamError("未初始化团队，请先使用 init 创建团队")
    try:
        import uvicorn
    except ImportError as exc:
        raise TeamError("请先安装服务组件 python -m pip install -e .") from exc
    config = uvicorn.Config(
        TeamAPI(registry),
        host=str(ip),
        port=port,
        http="h11",
        loop="asyncio",
        lifespan="off",
        interface="asgi3",
        ws="none",
        log_config=None,
        access_log=False,
        log_level="error",
        proxy_headers=False,
        server_header=False,
        workers=1,
        backlog=32,
        h11_max_incomplete_event_size=16384,
        limit_concurrency=24,
        timeout_keep_alive=4,
        timeout_graceful_shutdown=30,
        ssl_certfile=str(io_path(Path(cert).absolute())) if cert else None,
        ssl_keyfile=str(io_path(Path(key).absolute())) if key else None,
    )
    return uvicorn.Server(config)


def self_check():
    """Connect through a real loopback socket and a temporary registry."""
    from .client import Client

    with (
        tempfile.TemporaryDirectory(
            prefix="team-check-", dir=io_path(Path(tempfile.gettempdir()).resolve())
        ) as tmp,
        socket.socket() as sock,
    ):
        registry = Registry(Path(tmp))
        initial = registry.create("自检空间", "管理员")
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = make_server(registry, port=0)
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while worker.is_alive() and not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            if not server.started:
                return 1
            owner = Client(endpoint, initial["token"])
            team = owner.call("snapshot")["team"]
            reader = Client(endpoint, owner.call("add_member", name="只读", role="reader")["token"])
            if reader.call("snapshot")["team_id"] != team["id"]:
                return 1
            try:
                reader.call("add_member", name="越权", role="admin")
            except TeamError as exc:
                return 0 if exc.status == 403 else 1
            return 1
        finally:
            server.should_exit = True
            worker.join(10)
            if worker.is_alive():
                raise TeamError("自检服务未能及时退出")


def _issue(registry, args):
    """Local administrator operations never pass through the network API."""

    def issue(deliver):
        if args.action == "init":
            registry.create(args.name, args.admin, deliver=deliver)
        else:
            registry.recover_admin(args.admin, deliver=deliver)

    if not args.token_file:
        if not sys.stdout or not sys.stdout.isatty():
            raise TeamError("非交互运行须指定 --token-file，避免令牌写入日志")
        print("请妥善保存管理员令牌，仅显示一次。")
        issue(lambda token: print(token, flush=True))
        return
    path = io_path(args.token_file.absolute())
    component(path.name)
    if path.resolve() != path or linked(path) or path.exists():
        raise TeamError("请选择尚不存在且未重定向的令牌文件")
    if path.name.casefold() in {"team.db", "team.db-wal", "team.db-shm", "team.db-journal"}:
        raise TeamError("令牌不能写入数据库位置")
    if args.action == "init" and path.parent == io_path(args.data_dir.absolute()):
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not path.parent.is_dir():
        raise TeamError("请选择已有目录保存令牌文件")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    info = os.fstat(fd)

    def deliver(token):
        content = (token + "\n").encode("ascii")
        try:
            if os.write(fd, content) != len(content):
                raise TeamError("令牌文件写入不完整，未更换令牌")
            os.fsync(fd)
        except OSError as exc:
            raise TeamError("令牌未能保存，已取消操作。请检查文件权限与可用空间") from exc

    try:
        issue(deliver)
    except Exception:
        os.close(fd)
        if not linked(path) and path.exists() and os.path.samestat(info, path.stat()):
            path.unlink()
        raise
    os.close(fd)
    print("令牌已写入指定文件，请转存至受保护的位置。")


def main(argv=None):
    # The Windows console handles Unicode natively. Redirected PyInstaller
    # streams otherwise inherit the machine code page, even in UTF-8 shells.
    if os.name == "nt":
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Skill Manager 团队服务")
    parser.add_argument("--version", action="version", version=f"Skill Manager Team {__version__}")
    parser.add_argument("--self-check", action="store_true", help="在本机临时目录自检")
    commands = parser.add_subparsers(dest="action")
    for action, title in (
        ("init", "初始化独立团队"),
        ("recover-admin", "仅本地重置已启用的管理员令牌，旧令牌立即失效"),
        ("backup", "在新目录备份团队数据和全部技能版本，排除登录凭据"),
        ("restore", "将可信备份恢复到新目录，全部成员须重新签发令牌"),
        ("serve", "启动团队服务"),
    ):
        sub = commands.add_parser(action, help=title)
        sub.add_argument("--data-dir", required=True, type=Path, help="本机团队数据目录")
        if action == "serve":
            sub.add_argument("--host", default="127.0.0.1", help="监听 IP，默认为本机回环地址")
            sub.add_argument("--port", type=int, default=8765)
            sub.add_argument("--cert", type=Path, help="HTTPS 证书文件")
            sub.add_argument("--key", type=Path, help="HTTPS 私钥文件")
        elif action in ("backup", "restore"):
            sub.add_argument("--backup-dir", required=True, type=Path, help="独立的团队备份目录")
        else:
            if action == "init":
                sub.add_argument("--name", required=True, help="团队名称")
            sub.add_argument("--admin", required=True, help="管理员姓名")
            sub.add_argument("--token-file", type=Path, help="独占创建一次性令牌交接文件")
    args = parser.parse_args(argv)
    try:
        if args.self_check:
            return self_check()
        if not args.action:
            parser.print_help()
            return 0
        folder = io_path(args.data_dir.absolute())
        if folder.resolve() != folder or linked(folder):
            raise TeamError("请选择未重定向的本地团队目录")
        if args.action not in ("init", "restore") and not (folder / "team.db").is_file():
            raise TeamError("此目录中没有团队数据库")
        registry = Registry(folder)
        if args.action in ("backup", "restore"):
            from .maintenance import backup, restore

            operation = backup if args.action == "backup" else restore
            receipt = operation(registry, args.backup_dir)
            action = "备份" if args.action == "backup" else "恢复"
            print(
                f"已{action}并核对 {receipt['releases']} 个版本，{receipt['packages']} 个独立技能包。"
            )
            print("备份 SHA-256", receipt["sha256"])
            if args.action == "restore":
                print(
                    "原令牌全部失效。请先在新目录执行 recover-admin，核对成员权限后再签发个人令牌。"
                )
        elif args.action != "serve":
            _issue(registry, args)
        else:
            if not 1 <= args.port <= 65535:
                raise TeamError("请指定 1 到 65535 之间的服务端口")
            server = make_server(registry, args.host, args.port, cert=args.cert, key=args.key)
            print(f"正在启动团队服务 · {args.host} · 端口 {args.port}", flush=True)
            server.run()
        return 0
    except (LibraryError, OSError, sqlite3.Error) as exc:
        print(f"团队操作未完成 · {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
