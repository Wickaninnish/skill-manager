"""Read complete skill packages without rewriting the author's files."""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import shutil
import stat
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from .paths import io_path, long_path

MAX_BYTES = 128 * 1024 * 1024
MAX_FILES = 6000


class LibraryError(ValueError):
    """Operation rejected before it would overwrite an unexpected file."""


def key_for(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]


def linked(path: Path) -> bool:
    # A dangling NTFS junction is neither exists() nor is_symlink().
    try:
        info = long_path(path).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def transaction_folder(name: str) -> bool:
    return name.casefold().startswith((".sm-old-", ".sm-new-"))


def component(value: str) -> str:
    if (
        not value
        or value in {".", ".."}
        or value != value.rstrip(" .")
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
        or re.fullmatch(
            r"(CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|(?:COM|LPT)[\d¹²³]) *(\..*)?",
            value,
            re.I,
        )
        or value.casefold() == ".git"
    ):
        raise LibraryError(f"不支持的文件名 {value!r}")
    return value


@dataclass(frozen=True)
class Package:
    name: str
    description: str
    version: str
    slug: str
    digest: str


def plugin_path(folder: Path) -> Path | None:
    """Path below a plugins/cache directory, including marketplace and release."""
    for base in folder.parents:
        if base.name.casefold() == "cache" and base.parent.name.casefold() == "plugins":
            return folder.relative_to(base)
    return None


def metadata(
    folder: Path, *, plugin_preview: bool = False, require_name: bool = False
) -> tuple[str, str, str]:
    doc = io_path(folder) / "SKILL.md"
    if doc.stat().st_size > 1024 * 1024:
        raise LibraryError("SKILL.md 超过 1 MB")
    raw = doc.read_text(encoding="utf-8-sig")
    head = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", raw, re.S)
    if not head:
        # Only cached plugin documentation can use this read-only fallback.
        # A malformed YAML header must still surface as a scan error.
        if plugin_preview and re.match(r"\A#\s+\S", raw.lstrip()):
            lines = raw.strip().splitlines()
            desc = next((s.strip() for s in lines[1:] if s.strip()), "")
            return folder.name, desc[:400], ""
        raise LibraryError("缺少 YAML 文件头")
    try:
        fields = yaml.safe_load(head[1])
    except (yaml.YAMLError, RecursionError) as exc:
        raise LibraryError("无法解析 YAML 文件头") from exc
    if not isinstance(fields, dict):
        raise LibraryError("无效的 SKILL.md")
    name = fields.get("name", "" if require_name else folder.name)
    desc = fields.get("description", "")
    if (
        not isinstance(name, str)
        or not name.strip()
        or any(c in name for c in "/\\")
        or len(name) > 160
        or any(ord(c) < 32 for c in name)
        or not isinstance(desc, str)
    ):
        raise LibraryError("名称或描述无效")
    nested = fields.get("metadata")
    version = fields.get("version", nested.get("version", "") if isinstance(nested, dict) else "")
    if isinstance(version, bool) or not isinstance(version, (str, int, float)):
        version = ""
    return name.strip(), " ".join(desc.split()), " ".join(str(version).split())


def files(folder: Path, *, source: bool = False) -> list[Path]:
    folder = io_path(folder)
    if linked(folder) or not folder.is_dir():
        raise LibraryError(f"只支持普通技能目录 {folder}")
    result = []
    total = 0

    def fail(exc: OSError) -> None:
        raise exc

    for base, dirs, names in os.walk(folder, onerror=fail):
        if source and ".git" in dirs:
            dirs.remove(".git")
        for name in dirs + names:
            child = Path(base) / component(name)
            if linked(child):
                raise LibraryError(f"包含链接，只可查看 {child}")
            result.append(child.relative_to(folder))
            if len(result) > MAX_FILES:
                raise LibraryError("单个技能超过 6000 项")
            if child.is_dir():
                continue
            if not child.is_file():
                raise LibraryError(f"不支持的文件 {child}")
            if name.lower() == "skill.md" and child.parent != folder:
                raise LibraryError(f"包内嵌套其他技能，请分别安装 {child}")
            total += child.stat().st_size
            if total > MAX_BYTES:
                raise LibraryError("单个技能超过 128 MB")
    return sorted(result, key=lambda p: p.as_posix())


def executable_bits(mode: int) -> int:
    """Windows file suffixes never imply an author-granted POSIX permission."""
    return mode & 0o111 if os.name == "posix" and stat.S_ISREG(mode) else 0


def permission_digest(content: str, executable: dict[str, int]) -> str:
    """Bind explicit execution bits to the byte digest. Plain packages keep their old ID."""
    if not executable:
        return content
    value = hashlib.sha256(b"skill-manager:exec:v1\0" + bytes.fromhex(content))
    for name, bits in sorted(executable.items()):
        if type(bits) is not int or not bits or bits & ~0o111:
            raise LibraryError("执行权限无效")
        value.update(name.encode() + b"\0" + bytes([bits]))
    return value.hexdigest()


def digest_info(folder: Path, *, source: bool = False) -> tuple[str, dict[str, int]]:
    folder = io_path(folder)
    h = hashlib.sha256()
    executable = {}
    for rel in files(folder, source=source):
        h.update(rel.as_posix().encode() + b"\0")
        if (folder / rel).is_dir():
            h.update(b"D")
            continue
        h.update(b"F")
        with (folder / rel).open("rb") as stream:
            if os.name == "posix":
                bits = executable_bits(os.fstat(stream.fileno()).st_mode)
                if bits:
                    executable[rel.as_posix()] = bits
            h.update(hashlib.file_digest(stream, "sha256").digest())
    return h.hexdigest(), executable


def digest(folder: Path, *, source: bool = False) -> str:
    return permission_digest(*digest_info(folder, source=source))


def inspect(folder: Path, *, source: bool = False, plugin_preview: bool = False) -> Package:
    signature = digest(folder, source=source)
    name, desc, version = metadata(folder, plugin_preview=plugin_preview)
    slug = re.sub(r"[^\w.-]+", "-", name.lower()).strip(".-")
    return Package(name, desc, version, component(slug), signature)


def inspect_copy(folder: Path, expected: Package, *, warehouse=False) -> tuple[Package, str]:
    """Keep repository metadata separate from evidence about an unverified copy."""
    try:
        if linked(folder) or io_path(folder).resolve() != io_path(folder):
            raise LibraryError("技能路径包含链接，跳过内容检查")
        actual = inspect(folder)
        if actual.digest == expected.digest:
            return expected, ""
        return actual, "仓库快照与登记指纹不符" if warehouse else "本地修改"
    except (ValueError, OSError, RuntimeError) as exc:
        return replace(expected, digest="", version="", description=""), str(exc)


def copy_package(src: Path, dst: Path, expected: str, *, source: bool = False) -> None:
    src, dst = io_path(src), io_path(dst)
    dst.mkdir()
    for rel in files(src, source=source):
        if (src / rel).is_dir():
            (dst / rel).mkdir(exist_ok=True)
            continue
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, dst / rel, follow_symlinks=False)
    if digest(dst) != expected or digest(src, source=source) != expected:
        raise LibraryError("来源在复制期间发生变化，请刷新重试")


def difference(old: Path, new: Path) -> str:
    """Bounded, text-only preview, including scripts and references."""
    old, new = io_path(old), io_path(new)
    a = {p for p in files(old) if (old / p).is_file()}
    b = {p for p in files(new, source=True) if (new / p).is_file()}
    sections = []
    for rel in sorted(a | b, key=lambda p: (p.name != "SKILL.md", p.as_posix())):
        left = (old / rel).read_bytes() if rel in a else None
        right = (new / rel).read_bytes() if rel in b else None
        old_bits = executable_bits((old / rel).stat().st_mode) if rel in a else 0
        new_bits = executable_bits((new / rel).stat().st_mode) if rel in b else 0
        if left == right and old_bits == new_bits:
            continue
        action = "新增" if left is None else "移除" if right is None else "修改"
        sections.append(f"{action}  {rel.as_posix()}")
        if old_bits != new_bits:
            sections.append(f"执行位  {old_bits:03o} → {new_bits:03o}")
        if left == right:
            sections.append("仅执行位改变")
        elif len(left or b"") + len(right or b"") > 80_000:
            sections.append("（大文件，省略内容）")
        else:
            try:
                changes = difflib.unified_diff(
                    (left or b"").decode().splitlines(),
                    (right or b"").decode().splitlines(),
                    "当前版本",
                    "候选版本",
                    lineterm="",
                    n=2,
                )
                sections.extend(changes)
            except UnicodeDecodeError:
                sections.append("（二进制文件）")
        if sum(map(len, sections)) >= 64_000:
            sections.append("… 差异过长，已截断预览")
            break
    return "\n".join(sections) or "文件内容一致，请检查目录结构或换行格式"
