"""Build a relocatable Windows folder and ZIP. Run in a desktop-enabled environment."""

import hashlib
import marshal
import os
import platform
import shutil
import sqlite3
import ssl
import subprocess
import sys
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def version_file(work, version, binary, description):
    """Make the desktop and its opt-in helpers identifiable in Windows Explorer."""
    from PyInstaller.utils.win32 import versioninfo as vi

    number = tuple(map(int, version.split("."))) + (0,)
    properties = {
        "FileDescription": description,
        "ProductName": "Skill Manager",
        "FileVersion": version,
        "ProductVersion": version,
        "InternalName": binary,
        "OriginalFilename": binary + ".exe",
    }
    strings = vi.StringTable("080404B0", [vi.StringStruct(k, v) for k, v in properties.items()])
    info = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=number, prodvers=number),
        kids=[
            vi.StringFileInfo([strings]),
            vi.VarFileInfo([vi.VarStruct("Translation", [2052, 1200])]),
        ],
    )
    out = work / (binary + "-version.txt")
    out.write_text(str(info), encoding="utf8")
    if vi.load_version_info_from_text_file(str(out)).toRaw() != info.toRaw():
        raise RuntimeError("Invalid Windows version resource")
    return str(out)


def component_notices(target, version):
    """Use local build metadata and unmodified notices. Never query a package index."""
    from PySide6.QtCore import qVersion

    dest = target / "licenses"
    dest.mkdir(exist_ok=True)
    for name in ("GPL-2.0", "GPL-3.0", "LGPL-3.0", "Apache-2.0"):
        shutil.copyfile(ROOT / "docs" / "licenses" / f"{name}.txt", dest / f"{name}.txt")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", dest / "Python.txt")
    qt = qVersion()
    rows = [
        f"# Skill Manager {version} · 主要组件",
        "",
        "下表取自本次打包环境。许可文件保存在本目录及对应的组件子目录。",
        "Qt 以动态库方式随程序提供。PyInstaller 用于打包，程序包含其启动器。",
        "",
        "| 组件 | 版本 | 项目或源码 |",
        "| --- | --- | --- |",
        f"| CPython | {platform.python_version()} | [Python](https://www.python.org/downloads/source/) |",
        f"| Qt | {qt} | [Qt 源码](https://download.qt.io/archive/qt/{qt.rsplit('.', 1)[0]}/{qt}/submodules/) |",
        f"| SQLite | {sqlite3.sqlite_version} | [SQLite](https://www.sqlite.org/) |",
        f"| OpenSSL | {ssl.OPENSSL_VERSION} | [OpenSSL](https://github.com/openssl/openssl) |",
    ]
    for package, project in {
        "PySide6-Essentials": "https://code.qt.io/cgit/pyside/pyside-setup.git/",
        "shiboken6": "https://code.qt.io/cgit/pyside/pyside-setup.git/",
        "PyYAML": "https://github.com/yaml/pyyaml",
        "PyInstaller": "https://github.com/pyinstaller/pyinstaller",
        "uvicorn": "https://github.com/encode/uvicorn",
        "cryptography": "https://github.com/pyca/cryptography",
        "cffi": "https://github.com/python-cffi/cffi",
        "pycparser": "https://github.com/eliben/pycparser",
        "h11": "https://github.com/python-hyper/h11",
        "click": "https://github.com/pallets/click",
        "colorama": "https://github.com/tartley/colorama",
    }.items():
        dist = metadata.distribution(package)
        notice = dist.metadata.get("License-Expression") or dist.metadata.get("License", "")
        rows.append(f"| {package} | {dist.version} | [源码]({project}) |")
        for file in dist.files or []:
            if "/licenses/" in str(file) or file.name.startswith(("LICENSE", "COPYING")):
                out = dest / package / Path(*file.parts[1:])
                out.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(dist.locate_file(file), out)
        if notice:
            (dest / package).mkdir(exist_ok=True)
            (dest / package / "metadata.txt").write_text(notice.strip() + "\n", encoding="utf8")
    (dest / "README.md").write_text("\n".join(rows) + "\n", encoding="utf8")


def verify_code(target):
    """Verify shared modules separately in each executable that contains them."""
    from PyInstaller.archive.readers import CArchiveReader

    app = CArchiveReader(str(target / "SkillManager.exe"))
    helper = CArchiveReader(str(target / "SkillManagerHook" / "SkillManagerHook.exe"))
    server = CArchiveReader(str(target / "SkillManagerTeam" / "SkillManagerTeam.exe"))
    modules = app.open_embedded_archive("PYZ.pyz")
    service = server.open_embedded_archive("PYZ.pyz")
    if "PySide6" in service.toc or not {"uvicorn", "cryptography"}.issubset(modules.toc):
        raise RuntimeError("Check desktop LAN dependencies and the standalone service")
    source = ROOT / "src" / "skill_manager"
    for path in source.rglob("*.py"):
        if path == source / "__main__.py":
            continue  # The desktop entry point is packaged instead of the source CLI.
        name = ".".join(path.relative_to(source.parent).with_suffix("").parts)
        if name == "skill_manager.desktop.__main__":
            verify_module(path, marshal.loads(app.extract("__main__")))
            continue
        module = name.removesuffix(".__init__")
        verify_module(path, modules.extract(module))
        if module in service.toc:
            verify_module(path, service.extract(module))
    verify_module(source / "context_hook.py", marshal.loads(helper.extract("context_hook")))
    verify_module(ROOT / "scripts" / "team_server.py", marshal.loads(server.extract("team_server")))


def verify_module(path, code):
    if code is None or code != compile(
        path.read_bytes(), code.co_filename, "exec", dont_inherit=True, optimize=0
    ):
        raise RuntimeError(f"Packaged module does not match the source: {path}")


def copy_manuals(target):
    """Keep package-local help usable without a checkout of the repository."""
    docs = ROOT / "docs"
    site = "https://wickaninnish.github.io/skill-manager/"
    guide = (docs / "desktop.md").read_text(encoding="utf8")
    for old, new in {
        "../README.md#下载与启动": site,
        "codex-skills.md": site + "guides/codex-skills/",
        "../README.en.md": site + "en/",
        "team.md#": "团队部署.md#",
    }.items():
        guide = guide.replace(f"]({old}", f"]({new}")
    (target / "使用说明.md").write_text(guide, encoding="utf8")
    shutil.copyfile(docs / "team.md", target / "团队部署.md")
    (target / "images").mkdir(exist_ok=True)
    shutil.copyfile(docs / "images/project.png", target / "images/project.png")


def package_files(target):
    """Keep local runtime data and links out of the portable folder."""
    files = {}
    for path in target.rglob("*"):
        if path.is_symlink() or path.resolve() != path.absolute():
            raise RuntimeError(f"Unexpected link in package: {path}")
        parts = path.relative_to(target).parts
        if (
            any(s.casefold() in {".codex", ".agents", ".git", "sessions"} for s in parts)
            or path.name.casefold().startswith((".env", ".sm-"))
            or path.name.casefold().endswith(
                (
                    ".db",
                    ".db-wal",
                    ".db-shm",
                    ".db-journal",
                    ".sqlite",
                    ".sqlite3",
                    ".jsonl",
                    ".log",
                    ".team-token",
                    ".team-key",
                    "team-snapshot.json",
                    ".key",
                    ".pfx",
                    ".pem",
                    "hooks.json",
                    "config.toml",
                )
            )
        ):
            raise RuntimeError(f"Unexpected local data in package: {path}")
        if path.is_file():
            files[path.relative_to(target.parent).as_posix()] = path
    return files


def verify_zip(archive, files):
    with zipfile.ZipFile(archive) as bundle:
        names = [member.filename for member in bundle.infolist() if not member.is_dir()]
        if set(names) != files.keys() or len(names) != len({name.casefold() for name in names}):
            raise RuntimeError("Archive and release folder contain different files")
        for name, path in files.items():
            with bundle.open(name) as packed, path.open("rb") as local:
                if (
                    hashlib.file_digest(packed, "sha256").digest()
                    != hashlib.file_digest(local, "sha256").digest()
                ):
                    raise RuntimeError(f"Archive content differs from the release folder: {name}")


def main():
    sys.path.insert(0, str(ROOT / "src"))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from skill_manager import __version__
    from skill_manager.desktop.app import application
    from skill_manager.desktop.widgets import icon

    if os.name != "nt" or sys.maxsize <= 2**32:
        raise SystemExit("Use a 64-bit Windows Python interpreter for this package.")
    try:
        metadata.version("uvicorn")
        metadata.version("cryptography")
    except metadata.PackageNotFoundError as exc:
        raise SystemExit("Install the project dependencies before packaging.") from exc
    os.chdir(ROOT)
    work = ROOT / "build" / "desktop"
    work.mkdir(parents=True, exist_ok=True)
    app = application()
    logo = work / "skill-manager.ico"
    if not icon("logo").pixmap(96, 96).save(str(logo), "ICO"):
        raise RuntimeError("Cannot render application icon")
    app.quit()
    # Ship side by side with an existing (possibly running) desktop build.
    target = ROOT / "dist" / f"SkillManager-{__version__}" / "SkillManager"
    build_name = ROOT / "dist" / f"SkillManager-{__version__}-windows-x64"
    for output in (target, Path(str(build_name) + ".zip"), Path(str(build_name) + ".zip.sha256")):
        if output.exists():
            raise SystemExit(f"Output already exists, move it before rebuilding: {output}")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--windowed",
            "--name",
            "SkillManager",
            "--paths",
            "src",
            "--icon",
            str(logo),
            "--version-file",
            version_file(work, __version__, "SkillManager", "Skill Manager"),
            "--specpath",
            str(work),
            "--workpath",
            str(work / "cache"),
            "--distpath",
            str(target.parent),
            "--log-level",
            "WARN",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "pandas",
            "--exclude-module",
            "tkinter",
            "--hidden-import",
            "uvicorn.protocols.http.h11_impl",
            "--hidden-import",
            "uvicorn.loops.asyncio",
            "--hidden-import",
            "uvicorn.lifespan.off",
            str(ROOT / "src" / "skill_manager" / "desktop" / "__main__.py"),
        ],
        check=True,
    )
    # Keep the opt-in prompt handler independent of Qt. It needs console pipes,
    # whereas the main application is a windowed executable.
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--console",
            "--name",
            "SkillManagerHook",
            "--version-file",
            version_file(work, __version__, "SkillManagerHook", "Skill Manager · Codex 项目提示"),
            "--specpath",
            str(work),
            "--workpath",
            str(work / "hook-cache"),
            "--distpath",
            str(target),
            "--log-level",
            "WARN",
            "--exclude-module",
            "PySide6",
            str(ROOT / "src" / "skill_manager" / "context_hook.py"),
        ],
        check=True,
    )
    # The console service also works independently of the opt-in desktop host.
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--console",
            "--name",
            "SkillManagerTeam",
            "--paths",
            "src",
            "--icon",
            str(logo),
            "--version-file",
            version_file(work, __version__, "SkillManagerTeam", "Skill Manager · 团队服务"),
            "--specpath",
            str(work),
            "--workpath",
            str(work / "team-cache"),
            "--distpath",
            str(target),
            "--log-level",
            "WARN",
            "--exclude-module",
            "PySide6",
            "--exclude-module",
            "tkinter",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "pandas",
            "--hidden-import",
            "uvicorn.protocols.http.h11_impl",
            "--hidden-import",
            "uvicorn.loops.asyncio",
            "--hidden-import",
            "uvicorn.lifespan.off",
            str(ROOT / "scripts" / "team_server.py"),
        ],
        check=True,
    )
    component_notices(target, __version__)
    copy_manuals(target)
    verify_code(target)
    subprocess.run([str(target / "SkillManager.exe"), "--self-check"], check=True, timeout=60)
    subprocess.run(
        [str(target / "SkillManagerTeam" / "SkillManagerTeam.exe"), "--self-check"],
        check=True,
        timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    files = package_files(target)
    archive = Path(shutil.make_archive(str(build_name), "zip", target.parent, target.name))
    verify_zip(archive, files)
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    with Path(str(archive) + ".sha256").open("x", encoding="ascii", newline="\n") as out:
        out.write(f"{digest}  {archive.name}\n")
    print(archive)
    print("SHA-256", digest)


if __name__ == "__main__":
    main()
