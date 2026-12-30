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
from contextlib import contextmanager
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
from .paths import clean_path, io_path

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
            # Unix ZIPs sometimes set permissions without recording the file type.
            # DOS high attributes are not evidence of an execution grant.
            mode = entry.external_attr >> 16 if entry.create_system == 3 else 0
            expected = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
            # ZipFile can silently trim a NUL or rewrite a backslash on Windows.
            if (
                entry.filename != entry.orig_filename
                or "\\" in entry.filename
                or len(parts) > 32
                or entry.flag_bits & 1
                or stat.S_ISLNK(entry.external_attr >> 16)
                or stat.S_IFMT(mode) not in (0, expected)
                or mode & 0o7000
            ):
                raise LibraryError(f"ZIP 包含链接、加密、特殊权限或异常路径 {entry.filename}")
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
                    if os.name == "posix" and mode & 0o777:
                        # Keep the importing user's own access, restrict shared access
                        # by both the umask and the archive, and preserve each +x bit.
                        created = os.fstat(writer.fileno()).st_mode
                        access = created & 0o666 & (0o600 | mode)
                        os.fchmod(writer.fileno(), access | (mode & 0o111))


@contextmanager
def _git_workspace(work: Path):
    # Git for Windows' HTTPS helper can reject a long UTF-8 GIT_DIR even with
    # core.longpaths. Only stage the disposable clone elsewhere, never the preview.
    if os.name != "nt":
        yield work
        return
    local = clean_path(str(work))

    def fits(path):
        # Git's setup_explicit_git_dir reserves 40 bytes below PATH_MAX.
        # Object writers also need room for a full pack name in Win32 UTF-16 units.
        git_dir = path / "repo/.git"
        pack = git_dir / "objects/pack" / ("pack-" + "0" * 64 + ".pack")
        return (
            len(str(git_dir).encode("utf8")) <= 260 - 40
            and len(str(pack).encode("utf-16-le")) // 2 < 260
        )

    if fits(local):
        yield local
        return
    base = Path(tempfile.gettempdir())
    if linked(base) or base.resolve() != base.absolute():
        raise LibraryError("临时目录已重定向，无法安全拉取 Git 仓库")
    with tempfile.TemporaryDirectory(prefix="sm-git-", dir=io_path(base)) as folder:
        stage = clean_path(folder)
        if not fits(stage):
            raise LibraryError("Git 工作目录过长，请改用较短的仓库路径或从本地 ZIP 导入")
        yield stage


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
    root = work / "source"
    if parsed.hostname == "github.com":
        archive = work / "repo.zip"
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
        unpack(archive, root)
        folders = list(root.iterdir())
        if len(folders) != 1:
            raise LibraryError("GitHub 返回的目录结构异常")
        return folders[0].joinpath(*inside)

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
    options = ["-c", "core.longpaths=true"] if os.name == "nt" else []
    with _git_workspace(work) as stage:
        archive = stage / "repo.zip"
        for args in (
            ["clone", "--depth=1", "--no-checkout", "--", url, "repo"],
            ["-C", "repo", "archive", "--format=zip", "-o", str(archive), "HEAD"],
        ):
            result = subprocess.run(
                [git, *options, *args],
                cwd=stage,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode:
                raise LibraryError("Git 拉取失败，请确认仓库公开可访问且默认分支有效")
        unpack(io_path(archive), root)
    return root


class Catalog:
    """Keep temporary extracted packages alive only while the preview is open."""

    def __init__(self, location: str | Path, scratch: Path | None = None):
        if not str(location).strip():
            raise LibraryError("请选择文件夹、ZIP 或输入 HTTPS Git 地址")
        if scratch is not None and (linked(scratch) or scratch.resolve() != scratch.absolute()):
            raise LibraryError("预览目录已重定向，请检查技能仓库位置")
        base = scratch if scratch is not None else Path(tempfile.gettempdir())
        self._temporary = tempfile.TemporaryDirectory(
            prefix="sm-source-", dir=io_path(base.resolve())
        )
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
                if path.name.lower() == "skill.md" and io_path(path).is_file():
                    path = path.parent
                self.origin = str(clean_path(str(io_path(path).resolve())))
                if io_path(path).is_file() and path.suffix.lower() == ".zip":
                    root = work / "source"
                    unpack(io_path(path), root)
                else:
                    root = path
            if not io_path(root).is_dir():
                raise LibraryError("找不到来源目录或 ZIP 文件")
            self.scan(root)
            if not self.rows:
                raise LibraryError("未找到有效的 SKILL.md 技能包。\n" + "\n".join(self.errors[:4]))
        except BaseException:
            self.close()
            raise

    def scan(self, root: Path) -> None:
        physical = io_path(root)
        if any(transaction_folder(p) for p in physical.resolve().parts):
            raise LibraryError("操作原件或暂存目录不能作为安装来源，请先核对中断的操作")
        for base, dirs, names in os.walk(physical):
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
                relative = folder.relative_to(physical)
                self.rows.append(Candidate(self.origin, relative.as_posix(), root / relative, pkg))
                dirs.clear()
            except (ValueError, OSError) as exc:
                self.errors.append(f"{folder.name} · {exc}")

    def close(self) -> None:
        self._temporary.cleanup()

    def __enter__(self) -> Catalog:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
