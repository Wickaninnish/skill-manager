"""Windows desktop and console-independent launcher."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import traceback
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from skill_manager import __version__
from skill_manager.library.manager import Library

from .widgets import STYLES, notice
from .window import Window


def application() -> QApplication:
    application = QApplication.instance() or QApplication(["Skill Manager"])
    application.setApplicationName("Skill Manager")
    application.setStyle("Fusion")
    if os.name == "nt":
        if application.platformName() == "offscreen":
            for file in ("msyh.ttc", "msyhbd.ttc"):
                QFontDatabase.addApplicationFont(
                    str(Path(os.environ["SystemRoot"]) / "Fonts" / file)
                )
        application.setFont(QFont("Microsoft YaHei UI", 10))
    application.setStyleSheet(STYLES)
    return application


def launch(folder: Path | None = None, *, discover: bool = True, tray: bool = True) -> int:
    app = application()

    def handle(kind, value, tb):
        if sys.stderr:
            traceback.print_exception(kind, value, tb)
        notice(app.activeWindow(), "未能完成操作", value)

    sys.excepthook = handle
    location = (
        folder
        or Path(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        )
        / "library"
    )
    home = Path.home()
    lib = Library(location, home if discover else None)
    project = Path.cwd().resolve()
    if getattr(sys, "frozen", False) and project == Path(sys.executable).parent:
        project = home
    window = Window(lib, home, tray, project=project if discover else None)
    window.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 Skill Manager 桌面端")
    parser.add_argument("command", nargs="?", choices=["desktop"], help="打开桌面技能库（默认）")
    parser.add_argument("--version", action="version", version=f"Skill Manager {__version__}")
    parser.add_argument("--data-dir", type=Path, help="指定独立仓库目录")
    parser.add_argument(
        "--no-discovery", action="store_true", help="跳过首次目录扫描和自动 Codex 查询"
    )
    parser.add_argument("--no-tray", action="store_true", help="关闭窗口时退出程序")
    parser.add_argument(
        "--self-check", action="store_true", help="在临时目录验证打包的界面和技能操作"
    )
    args = parser.parse_args(argv)
    if args.self_check:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        return self_check()
    return launch(args.data_dir, discover=not args.no_discovery, tray=not args.no_tray)


def self_check() -> int:
    from skill_manager.library.sources import Catalog

    app = application()
    with tempfile.TemporaryDirectory(prefix="skill-manager-check-") as folder:
        tmp = Path(folder)
        lib = Library(tmp / "library")
        source, target = tmp / "sample", tmp / "platform"
        source.mkdir()
        target.mkdir()
        (source / "SKILL.md").write_text("---\nname: sample\n---\n样例", encoding="utf8")
        rid = lib.register("Sample", target)
        with Catalog(source) as catalog:
            lib.install(catalog.rows, [rid])
        window = Window(lib, tmp, False)
        window.show()
        app.processEvents()
        ok = window.grid.rowCount() == 1 and not window.grab().isNull()
        window.close()
        lib.uninstall(lib.inventory(), [rid])
        lib.restore(lib.history()[0]["id"])
        return 0 if ok and lib.inventory()[0].status.get(rid) == "已同步" else 1
