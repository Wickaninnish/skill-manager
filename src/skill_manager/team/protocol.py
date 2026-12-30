"""Shared team operations. Tokens are transmitted only in the authorization header."""

import base64
import binascii
import json
import re

from ..library.packages import LibraryError

MAX_BUNDLE = 8 * 1024 * 1024
MAX_REQUEST = 12 * 1024 * 1024
MAX_RESPONSE = 16 * 1024 * 1024
PREFIX = "/api/team/v1/"
# Older clients reject any extra JSON keys. Request expanded version details explicitly.
DETAIL_HEADER = "X-Skill-Manager-Evidence"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
OPERATIONS = frozenset(
    "snapshot add_member member rotate audit history detail inspect download "
    "submit suite evaluate attest review withdraw retire promote".split()
)
ROLES = {"reader": "使用者", "publisher": "发布者", "reviewer": "审批者", "admin": "管理员"}
STATES = {
    "pending": "待审批",
    "published": "已发布",
    "rejected": "已驳回",
    "withdrawn": "已撤回",
    "retired": "已下架",
}


class TeamError(LibraryError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def encode_bundle(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BUNDLE:
        raise TeamError("技能包为空或超过 8 MiB")
    return base64.b64encode(raw).decode("ascii")


def decode_bundle(value):
    try:
        raw = base64.b64decode(value, validate=True) if isinstance(value, str) else b""
    except (ValueError, binascii.Error) as exc:
        raise TeamError("无法读取团队技能包") from exc
    if not 0 < len(raw) <= MAX_BUNDLE:
        raise TeamError("技能包为空或超过 8 MiB")
    return raw


def json_bytes(data):
    try:
        return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, RecursionError) as exc:
        raise TeamError("请求数据格式无效") from exc


def _strict_keys(entries):
    result = dict(entries)
    if len(result) != len(entries):
        raise ValueError("Ambiguous fields")
    return result


def read_json(raw):
    try:
        document = json.loads(raw.decode("utf8"), object_pairs_hook=_strict_keys)
        if not isinstance(document, dict):
            raise ValueError("Expected an object")
        # Also reject unpaired Unicode surrogates and non-finite floats.
        json_bytes(document)
    except (ValueError, RecursionError) as exc:
        raise TeamError("团队数据格式无效") from exc
    return document
