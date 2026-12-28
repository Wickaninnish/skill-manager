"""Asynchronous read-only skills/list over a private, short-lived stdio channel."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from skill_manager import __version__
from skill_manager.library.availability import Snapshot
from skill_manager.library.projects import overrides


def find_codex() -> Path | None:
    # Never invoke a shell, search a relative PATH entry or run a project-local shim.
    windows = os.name == "nt"
    for part in os.get_exec_path():
        base = Path(part.strip('"'))
        if not base.is_absolute() or base == Path.cwd():
            continue
        exe = base / ("codex.exe" if windows else "codex")
        if exe.is_file() and os.access(exe, os.X_OK):
            return exe
    if windows and os.environ.get("APPDATA"):
        npm = Path(os.environ["APPDATA"]) / "npm/node_modules/@openai/codex/node_modules/@openai"
        for binary in npm.glob("codex-win32-*/vendor/*/bin/codex.exe"):
            if binary.is_file():
                return binary
    return None


class CodexProbe(QObject):
    ready = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(Path.home()))
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.started.connect(self.initialize)
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.errorOccurred.connect(self.failed)
        self.process.finished.connect(self.finished)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.timeout)
        self.project: Path | None = None
        self.binary: Path | None = None
        self.waiting = 0

    def stop(self):
        self.timer.stop()
        self.waiting = 0
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)

    def request(self, project: Path, rules: dict[Path, bool] | None = None):
        self.stop()
        args = overrides(rules or {})
        self.project = project
        self.binary = find_codex()
        if not self.binary:
            self.ready.emit(Snapshot(warning="未找到 Codex 可执行文件"))
            return
        self.waiting = 1
        self.timer.start(15000)
        self.process.start(str(self.binary), ["app-server", *args])

    def send(self, method, params, request_id=None):
        packet = {"method": method, "params": params}
        if request_id is not None:
            packet["id"] = request_id
        self.process.write((json.dumps(packet) + "\n").encode())

    def initialize(self):
        self.send(
            "initialize",
            {
                "clientInfo": {
                    "name": "skill_manager",
                    "title": "Skill Manager",
                    "version": __version__,
                },
                "capabilities": {"experimentalApi": True},
            },
            1,
        )

    def read(self):
        while self.waiting and self.process.canReadLine():
            try:
                reply = json.loads(bytes(self.process.readLine()))
                if not isinstance(reply, dict) or reply.get("id") != self.waiting:
                    continue
                if "error" in reply:
                    self.complete(Snapshot(warning="Codex 拒绝了技能清单查询"))
                elif self.waiting == 1:
                    self.waiting = 2
                    self.send("initialized", {})
                    self.send("skills/list", {"cwds": [str(self.project)], "forceReload": True}, 2)
                else:
                    self.complete(Snapshot.parse(reply["result"], self.project))
            except (AttributeError, TypeError, KeyError, ValueError):
                self.complete(Snapshot(warning="无法解析 Codex 返回的技能清单"))

    def complete(self, snapshot):
        if not self.waiting:
            return
        self.waiting = 0
        self.timer.stop()
        if self.process.state() == QProcess.ProcessState.Running:
            self.process.closeWriteChannel()
            self.timer.start(2000)
        self.ready.emit(snapshot)

    def timeout(self):
        self.complete(Snapshot(warning="Codex 查询超时"))
        self.stop()

    def failed(self, *_):
        self.complete(Snapshot(warning="无法连接本机 Codex"))

    def finished(self, *_):
        self.timer.stop()
        if self.waiting:
            self.read()
            self.complete(Snapshot(warning="Codex 未返回技能清单"))
