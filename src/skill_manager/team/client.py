"""A session is bound to one endpoint, one team and a short-lived in-memory credential."""

import http.client
import re
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit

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
from .responses import validate

ACCESS_ERRORS = {
    401: "个人令牌已失效或成员已停用，请重新登录",
    403: "当前身份无权执行此操作，请核对团队权限",
    404: "未找到团队接口或所选版本，请核对地址和访问权限",
}


def address(value):
    """Explicit endpoints only. Never pass a token to proxies or follow a redirect."""
    message = "请输入完整的团队 HTTPS 地址。本机可使用 http://127.0.0.1:8765"
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 512
        or any(ord(c) < 33 or c in "\\?#@%" for c in value)
        or not value.isascii()
    ):
        raise TeamError(message)
    try:
        url = urlsplit(value)
        port = url.port
        host = url.hostname
    except ValueError as exc:
        raise TeamError(message) from exc
    if (
        not host
        or len(host) > 253
        or not re.fullmatch("[a-z0-9.:-]+", host)
        or url.netloc.endswith(":")
        or url.scheme not in ("http", "https")
        or port == 0
        or not re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)*/?", url.path)
        or set(url.path.split("/")) & {".", ".."}
    ):
        raise TeamError(message)
    authority = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    if url.netloc.lower() != authority or (
        ":" not in host
        and any(
            not part or len(part) > 63 or part.startswith("-") or part.endswith("-")
            for part in host.split(".")
        )
    ):
        raise TeamError(message)
    if url.scheme == "http":
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise TeamError("跨电脑连接须使用 HTTPS，未发送令牌")
        if host == "localhost":
            host = "127.0.0.1"
    name = f"[{host}]" if ":" in host else host
    return f"{url.scheme}://{name}" + (f":{port}" if port else "") + url.path.rstrip("/")


class Session:
    def __init__(self, token):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise TeamError("个人令牌格式不完整，请复制完整的 43 位令牌", 401)
        self._token = token
        self.team_id = ""
        self.member_id = None

    def close(self):
        self._token = ""

    def call(self, op, **fields):
        if not self._token:
            raise TeamError("已退出团队，请重新连接", 401)
        if (
            not isinstance(op, str)
            or op not in OPERATIONS
            or any(k.startswith("_") or k in {"token", "op", "self"} for k in fields)
        ):
            raise TeamError("未知团队操作")
        if self.team_id:
            fields["_team"] = self.team_id
        elif op != "snapshot":
            raise TeamError("请先核对团队身份")
        result = validate(self._send(op, fields), op)
        if self.team_id and self.team_id != result["team_id"]:
            raise TeamError("团队身份已变化，请断开后重新核对", 409)
        if not self._token:
            raise TeamError("已退出团队，请重新连接", 401)
        if op == "snapshot":
            if self.member_id is not None and self.member_id != result["me"]["id"]:
                raise TeamError("登录身份已变化，请断开后重新核对", 409)
            self.member_id = result["me"]["id"]
        self.team_id = result["team_id"]
        return result


class LocalClient(Session):
    endpoint = "本机团队"

    def __init__(self, folder, token):
        super().__init__(token)
        self.folder = Path(folder)

    def _send(self, op, fields):
        from .registry import Registry

        return Registry(self.folder).call(self._token, op, **fields)


class Client(Session):
    def __init__(self, endpoint, token, *, timeout=18):
        super().__init__(token)
        self.endpoint = address(endpoint)
        self.timeout = timeout

    def _connection(self, dest):
        connection = (
            http.client.HTTPSConnection if dest.scheme == "https" else http.client.HTTPConnection
        )
        return connection(dest.hostname, dest.port, timeout=self.timeout)

    def _send(self, op, fields):
        raw = json_bytes(fields)
        token = self._token
        if not token:
            raise TeamError("已退出团队，请重新连接", 401)
        if len(raw) > MAX_REQUEST:
            raise TeamError("请求内容超过团队服务上限")
        dest = urlsplit(self.endpoint)
        connection = self._connection(dest)
        deadline = time.monotonic() + self.timeout
        try:
            connection.request(
                "POST",
                dest.path + PREFIX + op,
                body=raw,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Authorization": "Bearer " + token,
                    "Connection": "close",
                    **({DETAIL_HEADER: "1"} if op == "detail" else {}),
                },
            )
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise TeamError("团队地址发生重定向，已停止。请填写最终服务地址", 502)
            # A reverse proxy can deny access before the request reaches our JSON
            # API. Preserve its status so an already open panel clears stale data.
            if response.status in ACCESS_ERRORS:
                raise TeamError(ACCESS_ERRORS[response.status], response.status)
            if response.headers.get_content_type() != "application/json":
                raise TeamError("此地址没有返回团队数据，请核对地址和服务版本", 502)
            if response.length is not None and response.length > MAX_RESPONSE:
                raise TeamError("团队响应超过大小上限，请联系管理员", 502)
            data = bytearray()
            while len(data) <= MAX_RESPONSE:
                if time.monotonic() >= deadline:
                    raise TimeoutError()
                part = response.read1(min(MAX_RESPONSE + 1 - len(data), 65536))
                if not part:
                    break
                data.extend(part)
            if len(data) > MAX_RESPONSE or response.length:
                raise TeamError("响应过长或不完整，请刷新后核对结果", 502)
            result = read_json(data)
            if not self._token:
                raise TeamError("已退出团队，请重新连接", 401)
            if response.status != 200:
                reason = result.get("error")
                if not isinstance(reason, str) or not reason:
                    reason = "团队服务无法完成操作"
                raise TeamError(reason.replace(token, "…")[:350], response.status)
            return result
        except ssl.SSLError as exc:
            raise TeamError("无法验证团队服务的 HTTPS 证书，请联系管理员", 502) from exc
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            raise TeamError(
                "团队连接中断或超时。请检查服务并刷新核对结果，避免重复提交。", 503
            ) from exc
        finally:
            connection.close()
