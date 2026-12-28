"""Untrusted sources are read as data, never imported or executed."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .packages import (
    MAX_BYTES,
    MAX_FILES,
    LibraryError,
    Package,
    component,
    inspect,
    linked,
    transaction_folder,
)

CATALOGS = {
    "OpenAI Skills": "https://github.com/openai/skills/tree/main/skills/.curated",
    "Anthropic Skills": "https://github.com/anthropics/skills/tree/main/skills",
}


@dataclass(frozen=True)
class Candidate:
    origin: str
    subdir: str
    path: Path
    package: Package


def unpack(archive: Path, dest: Path) -> None:
    if archive.stat().st_size > MAX_BYTES:
        raise LibraryError("ZIP 超过 128 MB")
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_BYTES:
            raise LibraryError("ZIP 解压后超过 128 MB 或 6000 项")
        seen = set()
        nodes: dict[tuple[str, ...], tuple[str, bool]] = {}
        for entry in entries:
            parts = entry.filename.rstrip("/").split("/")
            # ZipFile can silently trim a NUL or rewrite a backslash on Windows.
            if (
                entry.filename != entry.orig_filename
                or "\\" in entry.filename
                or len(parts) > 32
                or entry.flag_bits & 1
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise LibraryError(f"ZIP 包含链接、加密或异常路径 {entry.filename}")
            path = dest.joinpath(*(component(p) for p in parts))
            key = tuple(p.casefold() for p in parts)
            if key in seen or not path.resolve().is_relative_to(dest.resolve()):
                raise LibraryError("ZIP 包含重复或越界路径")
            seen.add(key)
            # Windows coalesces case aliases of implicit parent directories too.
            for depth, part in enumerate(parts, 1):
                node = (part, depth < len(parts) or entry.is_dir())
                if nodes.setdefault(key[:depth], node) != node:
                    raise LibraryError("ZIP 包含大小写冲突或文件与目录重名")
                if len(nodes) > MAX_FILES:
                    raise LibraryError("ZIP 解压后超过 6000 项")
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as reader, path.open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
                if os.name != "nt" and (entry.external_attr >> 16) & 0o111:
                    path.chmod(0o755)


def fetch_remote(url: str, work: Path) -> Path:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.fragment
        or parsed.query
        or "\\" in url
        or any(c.isspace() for c in url)
    ):
        raise LibraryError("请使用不含凭据和查询参数的 HTTPS Git 地址")
    archive = work / "repo.zip"
    inside: list[str] = []
    if parsed.hostname == "github.com":
        parts = [component(unquote(p)) for p in parsed.path.strip("/").split("/")]
        if len(parts) < 2 or len(parts) > 2 and (len(parts) < 4 or parts[2] != "tree"):
            raise LibraryError("请填写 GitHub 仓库首页或 tree 子目录地址")
        owner, repo = parts[0], parts[1].removesuffix(".git")
        ref = parts[3] if len(parts) > 2 else "HEAD"
        if not all(re.fullmatch(r"[\w.-]+", v) for v in (owner, repo, ref)):
            raise LibraryError("GitHub 仓库名或分支无效")
        inside = parts[4:]
        endpoint = f"https://codeload.github.com/{owner}/{repo}/zip/{ref}"
        with urllib.request.urlopen(endpoint, timeout=30) as response, archive.open("xb") as f:
            while block := response.read(256 * 1024):
                if f.tell() + len(block) > MAX_BYTES:
                    raise LibraryError("下载超过 128 MB")
                f.write(block)
    else:
        # No checkout, shell, repo hooks, submodules, prompts or ambient URL rewrites.
        git = shutil.which("git")
        if not git:
            raise LibraryError("其他 Git 服务需要安装 Git。也可以使用 GitHub 或本地 ZIP")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SSH_"))}
        env.update(
            GIT_TERMINAL_PROMPT="0",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="https",
        )
        for args in (
            ["clone", "--depth=1", "--no-checkout", "--", url, "repo"],
            ["-C", "repo", "archive", "--format=zip", "-o", str(archive), "HEAD"],
        ):
            result = subprocess.run(
                [git, *args],
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode:
                raise LibraryError("Git 拉取失败，请确认仓库公开可访问且默认分支有效")
    root = work / "source"
    unpack(archive, root)
    if parsed.hostname == "github.com":
        folders = list(root.iterdir())
        if len(folders) != 1:
            raise LibraryError("GitHub 返回的目录结构异常")
        root = folders[0].joinpath(*inside)
    return root


class Catalog:
    """Keep temporary extracted packages alive only while the preview is open."""

    def __init__(self, location: str | Path, scratch: Path | None = None):
        if not str(location).strip():
            raise LibraryError("请选择文件夹、ZIP 或输入 HTTPS Git 地址")
        if scratch is not None and (linked(scratch) or scratch.resolve() != scratch.absolute()):
            raise LibraryError("预览目录已重定向，请检查技能仓库位置")
        self._temporary = tempfile.TemporaryDirectory(prefix="sm-source-", dir=scratch)
        work = Path(self._temporary.name).resolve()
        self.errors: list[str] = []
        self.rows: list[Candidate] = []
        try:
            if "://" in str(location):
                self.origin = str(location).strip().rstrip("/")
                root = fetch_remote(self.origin, work)
            else:
                path = Path(location).expanduser().absolute()
                if any(transaction_folder(p) for p in (*path.parts, *path.resolve().parts)):
                    raise LibraryError("操作原件或暂存目录不能作为安装来源，请先核对中断的操作")
                if linked(path):
                    raise LibraryError("请直接选择实际的来源目录或 ZIP")
                if path.name.lower() == "skill.md" and path.is_file():
                    path = path.parent
                self.origin = str(path.resolve())
                if path.is_file() and path.suffix.lower() == ".zip":
                    root = work / "source"
                    unpack(path, root)
                else:
                    root = path
            if not root.is_dir():
                raise LibraryError("找不到来源目录或 ZIP 文件")
            self.scan(root)
            if not self.rows:
                raise LibraryError("未找到有效的 SKILL.md 技能包。\n" + "\n".join(self.errors[:4]))
        except BaseException:
            self.close()
            raise

    def scan(self, root: Path) -> None:
        if any(transaction_folder(p) for p in root.resolve().parts):
            raise LibraryError("操作原件或暂存目录不能作为安装来源，请先核对中断的操作")
        for base, dirs, names in os.walk(root):
            folder = Path(base)
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in {".git", ".system", "node_modules", ".venv", "__MACOSX"}
                and not transaction_folder(d)
                and not linked(folder / d)
            )
            if "SKILL.md" not in names:
                continue
            try:
                pkg = inspect(folder, source=True)
                self.rows.append(
                    Candidate(self.origin, folder.relative_to(root).as_posix(), folder, pkg)
                )
                dirs.clear()
            except (ValueError, OSError) as exc:
                self.errors.append(f"{folder.name} · {exc}")

    def close(self) -> None:
        self._temporary.cleanup()

    def __enter__(self) -> Catalog:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
