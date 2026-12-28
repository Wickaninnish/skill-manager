"""Window-owned LAN host and explicit trust dialogs. No system-wide configuration."""

import json
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QSaveFile, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QSizePolicy

from skill_manager.library.packages import linked
from skill_manager.team import maintenance
from skill_manager.team.client import LocalClient
from skill_manager.team.protocol import TeamError
from skill_manager.team.registry import Registry

from .widgets import Choice, Panel, button, confirm, divider, label, line, run_busy


def adapter_names():
    """Optional labels only. Never add a listener address from the display layer."""
    try:
        from PySide6.QtNetwork import QNetworkInterface

        return {
            address.ip().toString(): adapter.humanReadableName()
            for adapter in QNetworkInterface.allInterfaces()
            for address in adapter.addressEntries()
        }
    except (ImportError, OSError, RuntimeError, AttributeError):
        return {}


def local_path(path):
    if (
        not path.is_absolute()
        or not path.name
        or str(path).startswith(("//", "\\\\"))
        or ".." in path.parts
        or any(linked(item) for item in (*reversed(path.parents), path))
    ):
        raise TeamError("请选择这台电脑上的独立文件夹，避免网络共享、快捷方式和重定向。")
    return path


class HostSession(QObject):
    """Personal credentials live only on the client, never in host preferences."""

    changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.file = window.lib.folder / "team-host.json"
        self.default = self.folder = window.lib.folder / "team-service"
        self.address = ""
        self.port = 8765
        self.service = None
        self.closing = False
        self.poll = QTimer(self)
        self.poll.setInterval(2500)
        self.poll.timeout.connect(self.check)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        try:
            if not linked(self.file) and self.file.is_file() and self.file.stat().st_size <= 8192:
                info = json.loads(self.file.read_text(encoding="utf8"))
                folder = local_path(Path(info["folder"]))
                if folder.is_dir() and (folder / "team.db").is_file():
                    self.folder = folder
                    if isinstance(info.get("address"), str):
                        self.address = info["address"]
                    if isinstance(info.get("port"), int) and 1 <= info["port"] <= 65535:
                        self.port = info["port"]
        except (OSError, KeyError, ValueError, TypeError):
            pass  # Invalid preferences never start a listener or sign anyone in.

    def remember(self, folder):
        self.folder = folder
        if folder == self.default and not self.address and not self.file.exists():
            return True
        try:
            data = json.dumps(
                dict(folder=str(folder), address=self.address, port=self.port)
            ).encode()
            file = QSaveFile(str(self.file))
            if (
                not linked(self.file)
                and file.open(QIODevice.OpenModeFlag.WriteOnly)
                and file.write(data) == len(data)
            ):
                return file.commit()
        except OSError:
            pass
        return False

    @property
    def running(self):
        return bool(self.service and self.service.running)

    def attach(self, service, folder, address, port):
        if self.closing:
            service.stop()
            return False
        self.service, self.address, self.port = service, address, port
        remembered = self.remember(folder)
        self.poll.start()
        self.changed.emit()
        return remembered

    def check(self):
        if not self.running:
            self.poll.stop()
            self.service = None
            self.changed.emit()

    def shutdown(self):
        self.closing = True
        self.poll.stop()
        if self.service:
            try:
                self.service.stop()
            except TeamError:
                return  # The server is already draining. Do not interrupt application exit.
            self.service = None


def session(window):
    if getattr(window, "team_host", None) is None:
        window.team_host = HostSession(window)
    return window.team_host


def field(text, accessible):
    entry = QLineEdit(str(text))
    entry.setAccessibleName(accessible)
    entry.setReadOnly(True)
    entry.setCursorPosition(0)
    return entry


class VerifyInvite(Panel):
    def __init__(self, parent, invitation):
        super().__init__(parent, "核对团队邀请", 626, 460)
        self.box.addWidget(label("即将以以下身份加入团队，目前还没有连接主机。", "muted", True))
        for name, value in (
            ("团队", invitation.team_name),
            ("成员", invitation.member_name),
            ("地址", invitation.endpoint),
        ):
            self.box.addLayout(line(label(name, "heading"), field(value, name)))
        self.box.addWidget(label("主机证书指纹 · SHA-256", "good"))
        self.box.addWidget(label(invitation.fingerprint, "scope", True))
        self.box.addWidget(
            label(
                "请通过另一条可信渠道向管理员核对地址和指纹。确认后才会验证证书并登录。"
                "请私下保存原邀请，下次登录还需要它。",
                "warn",
                True,
            )
        )
        self.actions("核对无误，加入团队")


class Sharing(Panel):
    def __init__(self, parent, state, client=None):
        super().__init__(parent, "局域网共享", 660, 456)
        self.state, self.client = state, client
        self.access = isinstance(client, LocalClient)
        self.folder = client.folder if self.access else state.folder
        self.box.setSpacing(9)
        self.box.addWidget(
            label(
                "同一局域网的成员凭个人邀请登录。共享仅包含这个团队的数据。"
                "请使用受信任的办公网络。",
                "muted",
                True,
            )
        )
        directory_heading = label("团队数据目录", "heading")
        directory_heading.setVisible(self.access)
        self.box.addWidget(directory_heading)
        self.path = field(self.folder, "团队数据目录")
        self.path.setVisible(self.access)
        self.save = button("备份到文件夹", self.backup, "", "folder")
        self.save.setVisible(self.access)
        self.box.addLayout(line(self.path, self.save))
        self.heading = label("", "heading")
        self.box.addWidget(self.heading)
        self.host = Choice()
        self.host.setAccessibleName("本机局域网地址")
        self.host.setPlaceholderText("请选择成员所在网络")
        self.host.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.host.currentIndexChanged.connect(self.address_changed)
        self.port = QLineEdit(str(state.port))
        self.port.setAccessibleName("局域网服务端口")
        self.port.setMaximumWidth(94)
        self.port.setMaxLength(5)
        self.refresh = button("重新检测", self.detect, "link", "sync")
        self.port_caption = label("端口", "caption")
        self.network = line(self.host, self.port_caption, self.port, self.refresh)
        self.network.setStretch(0, 1)
        self.box.addLayout(self.network)
        self.intro = label("", "muted", True)
        self.box.addWidget(self.intro)
        self.fingerprint = label("", "scope", True)
        self.fingerprint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.box.addWidget(self.fingerprint)
        self.box.addWidget(divider())
        self.help = label("", "sub", True)
        self.box.addWidget(self.help)
        self.status = label("", "risk", True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.hide()
        self.box.addWidget(self.status)
        self.box.addStretch()
        self.start = button("开启局域网共享", self.start_host, "primary", "platform")
        self.stop = button("停止共享", self.stop_host, "danger")
        self.next = button("前往邀请成员", self.accept, "primary", "team")
        self.done_button = button("关闭", self.reject)
        self.box.addLayout(line(self.stop, None, self.done_button, self.start, self.next))
        self.render()
        state.changed.connect(self.render)

    def status_message(self, text, *, success=False):
        self.status.setObjectName("good" if success else "risk")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)
        self.status.show()

    def address_changed(self, index):
        self.start.setEnabled(index >= 0)
        self.host.setToolTip(self.host.currentText())
        self.status.hide()

    def detect(self):
        self.status.hide()
        self.host.clear()
        try:
            from skill_manager.team.lan import local_addresses

            names = adapter_names()
            for address in local_addresses():
                title = f"{address}   ·   {names[address]}" if names.get(address) else address
                self.host.addItem(title, address)
            selected = self.host.findData(self.state.address)
            self.host.setCurrentIndex(0 if self.host.count() == 1 else selected)
            if not self.host.count():
                self.status_message("未找到可用的内网地址。连接办公网络后，请重新检测。")
            elif self.host.currentIndex() < 0:
                self.status_message("检测到多个地址。请选择与成员共用的办公网络，避开虚拟网卡。")
        except (ImportError, OSError, TeamError):
            self.status_message("无法检测局域网。请检查网络和团队服务组件后重试。")
        self.start.setEnabled(self.host.currentIndex() >= 0)

    def render(self):
        live = self.state.running
        self.status.hide()
        for widget in (self.host, self.port_caption, self.port, self.refresh, self.start):
            widget.setVisible(not live and self.access)
        self.fingerprint.setVisible(live)
        self.stop.setVisible(live)
        self.next.setVisible(live and self.access)
        if live:
            server = self.state.service
            self.heading.setText("共享中    " + server.endpoint)
            self.intro.setText("主机证书指纹 · SHA-256    请与加入的成员核对")
            self.fingerprint.setText(server.fingerprint)
            self.help.setText(
                ("在「成员与权限」中邀请成员。请私下发送邀请。\n" if self.access else "")
                + "退出登录或收起至托盘仍在共享。彻底退出程序会停止共享。"
                "重启后请登录本机团队，再点「局域网共享」开启。"
            )
        elif self.access:
            self.heading.setText("选择成员可以访问的本机地址")
            self.intro.setText("自动生成 HTTPS 证书，无需安装。更改地址或端口后须重新邀请成员。")
            self.help.setText(
                "开启后请保持这台电脑在线。遇到防火墙提示时请按组织规定仅允许受信任的专用网络。"
                "停止共享不会删除已安装的技能。"
            )
            self.detect()
        else:
            self.heading.setText("已停止共享")
            self.intro.setText("本机数据保留，成员已安装的技能可继续使用。")
            self.help.setText("要重新开启，请登录本机团队的管理员账号，再点「局域网共享」。")

    def authorized_registry(self):
        if not self.access or self.client.call("snapshot")["me"]["role"] != "admin":
            raise TeamError("请使用本机团队的管理员身份重新登录。")
        return Registry(local_path(self.folder))

    def start_host(self):
        if self.state.running or self.state.closing or not self.access:
            return
        host, port = self.host.currentData(), self.port.text()
        if not host or not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
            self.status_message("请选择本机地址，端口须为 1 到 65535 之间的整数。")
            return

        def launch():
            from skill_manager.team.lan import LanService

            return LanService(self.authorized_registry(), host, int(port)).start()

        try:
            server = run_busy(self, "正在验证权限并启动 HTTPS 服务…", launch)
            if not self.state.attach(server, self.folder, host, int(port)):
                self.status_message("未能保存地址偏好。下次启动需重新选择。")
        except TeamError as exc:
            self.status_message(str(exc))
        except ImportError:
            self.status_message("未找到团队服务组件。请使用完整的 Skill Manager 安装包。")
        except Exception:
            self.status_message("启动未完成，请检查地址、端口和团队数据目录后重试。")

    def stop_host(self):
        if not self.state.running or not confirm(
            self, "停止这台电脑的共享？", "成员暂时无法访问团队，已安装的技能不受影响。", "停止共享"
        ):
            return
        try:
            run_busy(self, "正在停止局域网共享…", self.state.service.stop)
            self.state.check()
        except Exception:
            self.status_message("共享尚未停止，请稍后重试或彻底退出程序。")

    def backup(self):
        selected = QFileDialog.getExistingDirectory(self, "选择受保护的备份位置")
        if not selected:
            return
        try:
            target = local_path(Path(selected)) / datetime.now().strftime("Team-%Y%m%d-%H%M%S")
            run_busy(
                self,
                "正在备份并验证团队数据…",
                lambda: maintenance.backup(self.authorized_registry(), target),
            )
            self.status_message(
                f"已备份到 {target}。备份不含可用登录令牌，恢复后需重新邀请。", success=True
            )
        except TeamError as exc:
            self.status_message(str(exc))
        except Exception:
            self.status_message("备份未完成，请选择团队目录外的可写文件夹。")
