"""Bounded, data-only team archives. Never import or run submitted code."""

from __future__ import annotations

import hashlib
import io
import os
import re
import stat
import struct
import tempfile
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from ..library.diagnostics import Report, Unit, markdown_targets, prose, safe_relative, simulate
from ..library.packages import (
    Package,
    component,
    executable_bits,
    files,
    inspect,
    linked,
    permission_digest,
)
from ..library.paths import io_path
from .protocol import MAX_BUNDLE, TeamError

MAX_EXPANDED = 16 * 1024 * 1024
MAX_ENTRIES = 512
MAX_CASES = 50
CASE_NAMES = {
    "contains": "包含文本",
    "excludes": "排除文本",
    "file": "文件存在",
    "trigger": "应触发",
    "avoid": "应避开",
    "manual": "人工验收",
}
_CONTROL = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)
_LOCAL = re.compile(
    r"(?i)(?<![a-z0-9])(?:[a-z]:[\\/]|file:/|~[\\/]|\\\\[^\s\\/]+[\\/])"
    r"|(?<![\w./:\\-])/[^/\s]+/"
    r"|(?<![a-z0-9_./:\\-])/(?:home|tmp|root|Users|mnt|opt|etc|var)\b"
)
_SHEBANG = re.compile(r"\A#![ \t]*/(?:usr/bin/(?:env|python[0-9.]*|bash)|bin/(?:ba)?sh)\b")
_CREDENTIAL = re.compile(
    r"(?i)-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|://[^/\s:@]+:[^/\s@]+@"
    r"|(?<![a-z0-9_-])(?:sk-|gh[pousr]_|github_pat_|AKIA|ASIA|xox[baprs]-|AIza)"
    r"(?!(?:your|example|sample|replace|dummy)[_-]|x{3,}\b)[a-z0-9_.-]{12,}"
    r"|(?<![\w-])eyJ[\w_-]{8,}\.[\w_-]+\.[\w_-]+"
)
_ASSIGNMENT = re.compile(
    r"""(?ix)(?<![a-z0-9])(?:(?:password|passwd|pwd|api[_ -]?key|(?:client[_ -]?)?secret|
           (?:aws[_ -]?)?secret[_ -]?access[_ -]?key|
           (?:access[_ -]?|refresh[_ -]?|auth[_ -]?)?token|authorization|cookie|credential|
           口令|私钥|密码|密钥|令牌)["']?[ \t]*(?::\s*(?:str|bytes|Optional\[str\])\s*)?
           (?::|：|=(?!=))[ \t]*["']?(?:bearer[ \t]+)?|bearer[ \t]+)
           (<[^>\r\n]{1,100}>|[^\s"'#,;]{1,512})"""
)
_PLACEHOLDER = re.compile(
    r"(?i)(?:<[^>]*>|[$%{*]+\S*|(?:your|example|sample|placeholder|replace|insert|dummy)[_-]\S*"
    r"|(?:os\.|process\.|env\.|getenv\(|config\.|settings\.|getpass[.(]|input\(|secrets\.token_)\S*"
    r"|(?:none|null|true|false|str|string|bytes|int|optional\[str\]|token|api_key|example|placeholder|"
    r"redacted|xxx+|\.{3,}|请填写\S*)[.):]*)"
)
_OPAQUE = re.compile(r"[A-Za-z0-9_-]{43,}")
_PRIVATE_FILE = re.compile(
    r"(?i)(?:(?:credentials?|secrets?|passwords?|kubeconfig|service[-_]account|auth|tokens?)"
    r"(?:\.(?!md$|rst$|py$|js$|ts$|sh$).*)?|(?:id_rsa|id_ed25519|id_dsa|id_ecdsa)(?:\..*)?"
    r"|.*\.(?:pem|pfx|p12|key|ppk|jks|kdbx|sqlite3?|db|log|bak|pyc))"
)
_BLOCKED_DIRS = {"__pycache__", "__macosx", "node_modules", "venv", "build", "dist"}
_ARCHIVES = {".zip", ".7z", ".rar", ".tar", ".tgz", ".gz", ".exe", ".dll", ".msi"}


def _sensitive(text: str) -> bool:
    # Avoid several full regex scans per large, ordinary reference document.
    if "SM-LAN1." in text:
        return True
    lowered = text.lower()
    markers = ("-----begin", "://", "sk-", "gh", "akia", "asia", "xox", "aiza", "eyj")
    if any(key in lowered for key in markers) and _CREDENTIAL.search(text):
        return True
    assignments = (
        "password",
        "passwd",
        "pwd",
        "api",
        "secret",
        "token",
        "authorization",
        "cookie",
        "credential",
        "口令",
        "私钥",
        "密码",
        "密钥",
        "令牌",
    )
    if "bearer" in lowered or (
        (":" in text or "=" in text or "：" in text) and any(k in lowered for k in assignments)
    ):
        for match in _ASSIGNMENT.finditer(text):
            if not _PLACEHOLDER.fullmatch(match[1]):
                return True
    # Team bearer tokens have 43 URL-safe characters. Avoid treating ordinary
    # hyphenated prose or Python identifiers as tokens in code examples.
    for match in _OPAQUE.finditer(text):
        if match.end() - match.start() != 43:
            continue
        token = match[0]
        if any(c.isupper() for c in token) and any(c.islower() for c in token):
            return True
    return False


def safe_text(value, limit, *, required=True) -> str:
    """Validate public metadata without quoting rejected data in errors."""
    if not isinstance(value, str) or len(value) > limit or _CONTROL.search(value):
        raise TeamError(f"文本格式无效或超过 {limit} 个字符")
    value = value.strip()
    if not value and required:
        raise TeamError("请填写必需的文本")
    normalized = unicodedata.normalize("NFKC", value)
    if normalized.startswith(("/", "\\")) or _LOCAL.search(normalized) or _sensitive(normalized):
        raise TeamError("文本疑似包含本机绝对路径或凭据，请移除后重试")
    return value


@contextmanager
def _checked():
    # The local library includes paths and YAML diagnostics in its exceptions.
    # They are not suitable for a team API response.
    try:
        yield
    except TeamError:
        raise
    except (
        OSError,
        ValueError,
        TypeError,
        LookupError,
        RuntimeError,
        yaml.YAMLError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
        struct.error,
        OverflowError,
    ):
        raise TeamError("技能包无效、不可读取或内容已变化，请核对文件结构和格式") from None


def _path(name, directory=False):
    if (
        not isinstance(name, str)
        or not name
        or len(name) > 240
        or "\\" in name
        or _CONTROL.search(name)
    ):
        raise TeamError("技能包含不安全的路径或文件名")
    normalized = unicodedata.normalize("NFKC", name)
    if _sensitive(normalized) or normalized.startswith(("~/", "/")):
        raise TeamError("目录或文件名疑似包含凭据或本机路径，请先重命名")
    parts = name.split("/")
    if len(parts) > 16:
        raise TeamError("技能包的目录层级超过 16 层")
    for i, part in enumerate(parts):
        canonical = unicodedata.normalize("NFKC", part).casefold()
        if (
            canonical.startswith(".")
            or part != part.strip()
            or re.fullmatch(r"[^. ]{1,6}~[0-9]+(?:\..*)?", canonical)
            or _PRIVATE_FILE.fullmatch(canonical)
            or canonical in _BLOCKED_DIRS
            or Path(canonical).suffix in _ARCHIVES
        ):
            raise TeamError("包含隐藏文件、凭据、缓存、归档或不应分发的目录，请整理后重试")
        component(part)
        component(canonical)
        if canonical == "skill.md" and (name != "SKILL.md" or directory or i):
            raise TeamError("请仅在技能包根目录保留一个名为 SKILL.md 的主文件")
    return parts


def _check_path(nodes, name, directory):
    parts = _path(name, directory)
    key = ()
    for i, part in enumerate(parts):
        key += (unicodedata.normalize("NFKC", part).casefold(),)
        node = (part, directory or i < len(parts) - 1)
        if nodes.setdefault(key, node) != node:
            raise TeamError("技能包存在大小写、Unicode 或文件与目录别名冲突")
    if len(nodes) > MAX_ENTRIES:
        raise TeamError(f"技能包解压后超过 {MAX_ENTRIES} 项")


def _document(data):
    if not data or len(data) > 1024 * 1024:
        raise TeamError("请提供不超过 1 MiB 的根目录 SKILL.md")
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    header = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", text, re.S)
    if not header or len(header[1]) > 16384 or "\0" in text:
        raise TeamError("SKILL.md 需要有效的 YAML 文件头，最多 16384 个字符")
    # Bound structure before safe_load. Aliases and merge keys can otherwise
    # make a small mapping unexpectedly expensive to materialize.
    depth = 0
    for n, event in enumerate(yaml.parse(header[1], Loader=yaml.SafeLoader)):
        if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
            depth += 1
        elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
            depth -= 1
        if depth > 12 or n > 1024 or getattr(event, "anchor", None) or getattr(event, "tag", None):
            raise TeamError("YAML 结构过大、过深或含锚点、别名、标签")

    def keys(node):
        if isinstance(node, yaml.MappingNode):
            seen = set()
            for key, value in node.value:
                if key.tag != "tag:yaml.org,2002:str" or key.value in seen:
                    raise TeamError("YAML 需要互不重复的文本字段名")
                seen.add(key.value)
                keys(value)
            return seen
        if isinstance(node, yaml.SequenceNode):
            for item in node.value:
                keys(item)
        return set()

    if "name" not in keys(yaml.compose(header[1], Loader=yaml.SafeLoader)):
        raise TeamError("团队技能必须在文件头中明确填写 name")
    return text, text[header.end() :]


def _read(folder: Path):
    folder = io_path(Path(folder).absolute())
    if linked(folder) or folder.resolve() != folder:
        raise TeamError("请选用未重定向的普通技能目录")
    data = {}
    executable = {}
    nodes = {}
    size = 0
    fingerprint = hashlib.sha256()
    for rel in files(folder):
        name = rel.as_posix()
        path = folder / rel
        directory = path.is_dir()
        _check_path(nodes, name, directory)
        if linked(path) or path.resolve() != path:
            raise TeamError("技能包中不允许链接或重定向")
        fingerprint.update(name.encode() + b"\0")
        if directory:
            data[name] = None
            fingerprint.update(b"D")
            continue
        info = path.lstat()
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            raise TeamError("技能包中不允许特殊文件或硬链接")
        with path.open("rb") as f:
            opened = os.fstat(f.fileno())
            if not os.path.samestat(info, opened):
                raise TeamError("技能文件在读取时已变化")
            if bits := executable_bits(opened.st_mode):
                executable[name] = bits
            raw = f.read(MAX_EXPANDED - size + 1)
        size += len(raw)
        if size > MAX_EXPANDED:
            raise TeamError("技能包解压后超过 16 MiB")
        text = raw.replace(b"\0", b"").decode("utf-8", errors="ignore")
        if _sensitive(text) or (
            b"\0" not in raw
            and ("/" in text or "\\" in text)
            and _LOCAL.search(_SHEBANG.sub("", text))
        ):
            raise TeamError("技能文件疑似含凭据或本机绝对路径，请检查并手动移除")
        data[name] = raw
        fingerprint.update(b"F" + hashlib.sha256(raw).digest())
    text, body = _document(data.get("SKILL.md"))
    pkg = inspect(folder)
    if pkg.digest != permission_digest(fingerprint.hexdigest(), executable):
        raise TeamError("技能内容在读取期间发生变化，请刷新重试")
    safe_text(pkg.name, 160)
    safe_text(pkg.description, 1024, required=False)
    safe_text(pkg.version, 80, required=False)
    return data, pkg, text, body, executable


def _pack(data, executable):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, raw in data.items():
            directory = raw is None
            entry = zipfile.ZipInfo(name + ("/" if directory else ""))
            entry.create_system = 3
            if directory:
                entry.external_attr = 0o40755 << 16 | 16
            else:
                entry.external_attr = (0o100644 | executable.get(name, 0)) << 16
            archive.writestr(entry, raw or b"", compress_type=zipfile.ZIP_DEFLATED)
    if output.tell() > MAX_BUNDLE:
        raise TeamError("压缩后的团队技能包超过 8 MiB")
    return output.getvalue()


def pack(folder: Path, expected: str = "", *, retained=None) -> bytes:
    with _checked():
        data, pkg, _, _, executable = _read(folder)
        if expected != "" and expected != pkg.digest:
            raise TeamError("待发布的技能已变化，请刷新后重新选择")
        if retained is not None:
            # A Windows member can re-share identical, approved bytes without
            # inventing permissions for a locally edited or newly added file.
            remote, modes = retained
            if (
                os.name != "nt"
                or not isinstance(modes, dict)
                or any(data.get(name) is None for name in modes)
                or permission_digest(pkg.digest, modes) != remote
            ):
                raise TeamError("已保存的团队执行位与版本不一致，请重新核对")
            executable = modes
        return _pack(data, executable)


def _entry_content(raw, entry, start):
    """Do not let a declared ZIP length silently truncate a larger compressed stream."""
    offset = entry.header_offset
    magic, _, flags, method, _, _, crc, compressed, size, length, extra = struct.unpack_from(
        "<4s5H3L2H", raw, offset
    )
    filename = entry.filename.encode("utf8" if entry.flag_bits & 0x800 else "cp437")
    begin = offset + 30 + length
    end = begin + compressed
    if (
        magic != b"PK\x03\x04"
        or extra
        or end > start
        or raw[offset + 30 : begin] != filename
        or (flags, method, crc, compressed, size)
        != (entry.flag_bits, entry.compress_type, entry.CRC, entry.compress_size, entry.file_size)
    ):
        raise TeamError("ZIP 文件头与清单不一致")
    content = raw[begin:end]
    if method == zipfile.ZIP_DEFLATED:
        decoder = zlib.decompressobj(-15)
        content = decoder.decompress(content, size + 1)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise TeamError("ZIP 数据长度与清单不一致")
    if len(content) != size or zlib.crc32(content) != crc:
        raise TeamError("ZIP 文件不完整或校验失败")
    return content, end


def _extract(raw, folder):
    if not isinstance(raw, bytes) or not 22 <= len(raw) <= MAX_BUNDLE:
        raise TeamError("团队技能包为空、格式不正确或超过 8 MiB")
    end, disk, disk2, count, total, size, start, comment = struct.unpack("<4s4H2LH", raw[-22:])
    if (
        end != b"PK\x05\x06"
        or disk
        or disk2
        or comment
        or count != total
        or not 0 < total <= MAX_ENTRIES
        or start + size != len(raw) - 22
        or size > MAX_ENTRIES * 1024
    ):
        raise TeamError("团队包需要单个标准 ZIP，最多 512 项，不能附带隐藏数据")
    expanded = offset = 0
    seen, nodes, executable = set(), {}, {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) != total:
            raise TeamError("ZIP 文件清单不一致")
        for entry in entries:
            directory = entry.is_dir()
            name = entry.filename.removesuffix("/")
            unix_mode = entry.external_attr >> 16
            mode = stat.S_IFMT(unix_mode)
            expanded += entry.file_size
            if (
                entry.filename != entry.orig_filename
                or entry.header_offset != offset
                or entry.extra
                or entry.comment
                or entry.flag_bits & ~0x800
                or mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                or (entry.create_system == 3 and unix_mode & 0o7000)
                or entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (directory and entry.file_size)
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or name in seen
                or expanded > MAX_EXPANDED
            ):
                raise TeamError("ZIP 有重复、链接、特殊条目或解压后超过 16 MiB")
            _check_path(nodes, name, directory)
            seen.add(name)
            content, offset = _entry_content(raw, entry, start)
            dest = folder / name
            if dest.resolve() != dest or not dest.is_relative_to(folder):
                raise TeamError("ZIP 目录越界或重定向")
            if directory:
                dest.mkdir(exist_ok=True, parents=True)
            else:
                dest.parent.mkdir(exist_ok=True, parents=True)
                with dest.open("xb") as f:
                    f.write(content)
                if entry.create_system == 3 and mode == stat.S_IFREG and unix_mode & 0o111:
                    executable[name] = unix_mode & 0o111
        if offset != start:
            raise TeamError("ZIP 包含未登记数据")
    return executable


@dataclass(frozen=True)
class Archive:
    folder: Path
    package: Package
    local: Package
    executable: dict[str, int]

    def canonical(self) -> bytes:
        # The server does not need to grant the uploaded files any permissions,
        # even when it is itself a POSIX host.
        with _checked():
            data, local, _, _, _ = _read(self.folder)
            if local != self.local:
                raise TeamError("团队包在检查期间已变化")
            return _pack(data, self.executable)

    def materialize(self) -> Package:
        """Apply only explicitly declared regular-file execution bits, never run a file."""
        if os.name != "posix" or not self.executable:
            return self.local
        with _checked():
            for name, bits in self.executable.items():
                target = self.folder / name
                if linked(target) or target.resolve() != target:
                    raise TeamError("技能目录已变化，无法还原执行位")
                with target.open("rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise TeamError("仅普通文件可以还原执行位")
                    os.fchmod(stream.fileno(), (info.st_mode & 0o666) | bits)
            actual = inspect(self.folder)
            if actual != self.package:
                raise TeamError("技能内容或执行位与团队包不一致")
            return actual


@contextmanager
def read_archive(raw: bytes):
    """Check a portable archive without granting execute permission on a review/server host."""
    with tempfile.TemporaryDirectory(
        prefix="sm-team-", dir=io_path(Path(tempfile.gettempdir()).resolve())
    ) as tmp:
        folder = Path(tmp).resolve()
        with _checked():
            executable = _extract(raw, folder)
            _, local, _, _, observed = _read(folder)
            if observed:
                raise TeamError("临时目录意外增加了执行位，请检查文件系统")
            package = replace(local, digest=permission_digest(local.digest, executable))
        yield Archive(folder, package, local, executable)


@contextmanager
def open_bundle(raw: bytes):
    with read_archive(raw) as archive:
        archive.materialize()
        yield archive.folder, archive.package


def verified_files(folder: Path, expected: str, *, directories=False) -> dict[str, bytes]:
    """Return the verified files, optionally including all directory names like the ZIP."""
    with _checked():
        data, pkg, _, _, _ = _read(folder)
        if expected != pkg.digest:
            raise TeamError("技能包在核对期间发生变化，请重新检查")
        return {
            name + "/" if content is None else name: content or b""
            for name, content in data.items()
            if directories or content is not None
        }


def manifest(folder: Path, *, executable=None):
    with _checked():
        data, _, _, _, actual = _read(folder)
        executable = actual if executable is None else executable
        return [
            {
                "path": name,
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                **({"execute": executable[name]} if name in executable else {}),
            }
            for name, content in data.items()
            if content is not None
        ]


def validate_cases(cases):
    if not isinstance(cases, list) or len(cases) > MAX_CASES:
        raise TeamError(f"请提交列表格式的用例，最多 {MAX_CASES} 条")
    result = []
    seen = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) != {"kind", "value"}:
            raise TeamError("每条评测用例必须包含类型和内容")
        kind = case["kind"]
        if not isinstance(kind, str) or kind not in CASE_NAMES:
            raise TeamError("不支持的评测用例类型")
        value = safe_text(case["value"], 300)
        if kind == "file":
            with _checked():
                _path(value)
        if (kind, value) in seen:
            raise TeamError("评测用例重复，请检查")
        seen.add((kind, value))
        result.append({"kind": kind, "value": value})
    return result


def evaluate(folder: Path, cases: list):
    cases = validate_cases(cases)
    with _checked():
        data, pkg, text, body, _ = _read(folder)
        unit = Unit(
            folder,
            folder,
            "",
            pkg.name,
            pkg.version,
            pkg.digest,
            "已启用",
            description=pkg.description,
            body=body,
        )
        report = Report({unit.uid: unit})
        results = []

        def add(name, passed, yes, no):
            results.append(dict(name=name, passed=bool(passed), detail=yes if passed else no))

        add("触发描述", pkg.description, "已填写技能描述", "请补充 description 字段")
        add("技能正文", body.strip(), "包含正文", "请在文件头后填写实际使用说明")
        missing = set()
        for _, line in prose(unit):
            for dest in markdown_targets(line):
                if dest and (not safe_relative(dest) or Path(dest).as_posix() not in data):
                    missing.add(dest)
        add(
            "包内引用",
            not missing,
            "未发现缺失的直接文件链接",
            f"有 {len(missing)} 处文件引用未通过核对",
        )
        for n, case in enumerate(cases, 1):
            kind, value = case["kind"], case["value"]
            name = f"用例 {n} · {CASE_NAMES[kind]}"
            if kind == "manual":
                # Static analysis never supplies evidence of a human test.
                add(name, False, "", "待人工验收，需按用例实际验证并记录结果")
                continue
            if kind in ("contains", "excludes"):
                passed = (value in text) == (kind == "contains")
                criteria = "主文件文本"
            elif kind == "file":
                passed = data.get(value) is not None
                criteria = "包内文件"
            else:
                passed = bool(simulate(report, value)) == (kind == "trigger")
                criteria = "技能名和描述的静态匹配"
            add(
                name,
                passed,
                criteria + "符合预期",
                criteria + "不符合预期",
            )
        return results
