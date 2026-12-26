"""Build a relocatable Windows folder and ZIP. Run in a desktop-enabled environment."""

import os
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"


def main():
    from skill_manager import __version__
    from skill_manager.desktop.app import application
    from skill_manager.desktop.widgets import icon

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
    if target.exists():
        raise SystemExit(f"Output already exists, move it before rebuilding: {target}")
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
            str(ROOT / "src" / "skill_manager" / "desktop" / "__main__.py"),
        ],
        check=True,
    )
    for package in ("PySide6-Essentials", "shiboken6", "PyYAML"):
        dist = metadata.distribution(package)
        for file in dist.files or []:
            if "/licenses/" in str(file) or file.name.startswith("LICENSE"):
                dest = target / "licenses" / package / Path(*file.parts[1:])
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(dist.locate_file(file), dest)
    shutil.copyfile(ROOT / "docs" / "desktop.md", target / "使用说明.md")
    subprocess.run([str(target / "SkillManager.exe"), "--self-check"], check=True, timeout=60)
    print(
        shutil.make_archive(
            str(ROOT / "dist" / f"SkillManager-{__version__}-windows-x64"),
            "zip",
            target.parent,
            target.name,
        )
    )


if __name__ == "__main__":
    main()
