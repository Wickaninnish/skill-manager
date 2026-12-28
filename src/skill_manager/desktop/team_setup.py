"""Explicit local creation or HTTPS login. The personal library never supplies a credential."""

import sys
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from skill_manager.team.client import Client, LocalClient
from skill_manager.team.lan import LanClient, parse_invite
from skill_manager.team.protocol import TeamError
from skill_manager.team.registry import Registry

from . import team_jobs, team_lan
from .dialogs import text_area
from .widgets import Panel, StepGuide, button, confirm, label, line


def field(title, hint, limit):
    box = QLineEdit()
    box.setAccessibleName(title)
    box.setPlaceholderText(hint)
    box.setMaxLength(limit)
    return box


def program():
    if getattr(sys, "frozen", False):
        return (
            "& '"
            + str(
                Path(sys.executable).parent / "SkillManagerTeam" / "SkillManagerTeam.exe"
            ).replace("'", "''")
            + "'"
        )
    return "python -m skill_manager.team.server"


def server_info(parent, folder):
    dlg = Panel(parent, "部署团队服务", 745, 570)
    dlg.box.addWidget(
        label(
            "常规协作请先登录本机团队，再点「局域网共享」。以下说明面向需独立托管的管理员。",
            "muted",
            True,
        )
    )
    folder = str(folder).replace("'", "''")
    exe = program()
    info = (
        "独立团队\n"
        "先在服务器的受保护目录初始化一次。管理员令牌只在终端显示一次。\n\n"
        f'{exe} init --data-dir D:\\TeamData --name "产品团队" --admin "管理员"\n\n'
        "跨电脑访问\n"
        "提供受团队设备信任的证书。把主机名和端口发给成员，令牌另行交付。\n\n"
        f"{exe} serve --data-dir D:\\TeamData --host 0.0.0.0 --port 8765 "
        "--cert D:\\certs\\team.pem --key D:\\certs\\team.key\n\n"
        "管理已有的本机团队\n"
        "以下命令启动本机服务，仅接受本机访问。请勿共享数据库文件。\n\n"
        f"{exe} serve --data-dir '{folder}'\n\n"
        "管理员丢失令牌时，在保管数据库的机器上执行以下命令。将管理员姓名替换为实际姓名。"
        "新令牌会立即替代旧令牌并记录审计。\n\n"
        f"{exe} recover-admin --data-dir '{folder}' --admin \"管理员姓名\"\n\n"
        "备份与恢复\n"
        "使用受保护的新目录，备份时保留版本和审计。恢复后旧令牌全部失效，需重新签发。\n\n"
        f"{exe} backup --data-dir D:\\TeamData --backup-dir D:\\Backups\\Team-01\n\n"
        f"{exe} restore --backup-dir D:\\Backups\\Team-01 --data-dir D:\\TeamRecovered"
    )
    dlg.box.addWidget(text_area(info), 1)
    dlg.box.addLayout(line(None, button("关闭", dlg.accept, "primary")))
    dlg.exec()
    dlg.deleteLater()


class FirstCredential(Panel):
    def __init__(self, parent, token):
        super().__init__(parent, "请保存管理员令牌", 560, 282)
        self.box.addWidget(
            label(
                "此令牌仅显示一次。下次登录或切换成员时需要它。请存入密码管理器，勿发给其他成员。",
                "muted",
                True,
            )
        )
        self.key = field("管理员个人令牌", "", 64)
        self.key.setReadOnly(True)
        self.key.setText(token)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.show_key = button("显示", self.toggle)
        self.copy = button("复制令牌", self.copy_token)
        row = line(self.key, self.show_key, self.copy)
        row.setStretch(0, 1)
        self.box.addLayout(row)
        self.box.addWidget(
            label("要邀请其他电脑加入，请先在团队页开启「局域网共享」，再邀请成员。", "sub", True)
        )
        self.box.addStretch()
        self.done_button = button("已保存，进入团队", self.accept, "primary")
        self.box.addLayout(line(None, self.done_button))

    def toggle(self):
        hidden = self.key.echoMode() == QLineEdit.EchoMode.Password
        self.key.setEchoMode(QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password)
        self.show_key.setText("隐藏" if hidden else "显示")

    def copy_token(self):
        QApplication.clipboard().setText(self.key.text())
        self.copy.setText("已复制")

    def reject(self):
        if confirm(
            self,
            "已经保存令牌了吗？",
            "关闭后无法再次查看。丢失令牌时须由本机管理员重置。",
            "已保存",
        ):
            self.accept()


class ResetAdministrator(Panel):
    """Recovery is a local database operation, never a network request."""

    def __init__(self, parent, folder):
        super().__init__(parent, "重置管理员令牌", 560, 381)
        self.box.addWidget(
            label(
                "拥有团队数据目录写权限的人即可重置管理员令牌。请保护这台主机和文件夹，"
                "仅授权给可信管理员。核对下方目录后输入已启用管理员的完整姓名。",
                "muted",
                True,
            )
        )
        self.box.addWidget(team_lan.field(folder, "本机团队数据目录"))
        self.box.addWidget(label("管理员姓名", "heading"))
        self.name = field("管理员完整姓名", "与创建团队时填写的姓名一致", 64)
        self.box.addWidget(self.name)
        self.box.addWidget(
            label(
                "重置后，该管理员的旧令牌和邀请立即失效。此操作会写入团队审计记录，其他成员不受影响。",
                "warn",
                True,
            )
        )
        self.actions("作废旧令牌并重置", kind="danger")
        self.action.setEnabled(False)
        self.name.textChanged.connect(lambda text: self.action.setEnabled(bool(text.strip())))


class TeamSetup(Panel):
    def __init__(self, window):
        super().__init__(window, "团队技能")
        self.host = window
        self.sharing = team_lan.session(window)
        self.folder = self.sharing.folder
        self.box.setSpacing(9)
        self.active = True
        self.busy = False
        self.creating = False
        try:
            self.exists = Registry(self.folder).initialized()
        except TeamError:
            self.exists = True
        self.box.removeWidget(self.headline)
        self.help_button = button(
            "高级部署", lambda: server_info(self, self.folder), "link", "info"
        )
        self.manage = button("共享中", self.open_host, "link", "platform")
        self.sharing.changed.connect(self.host_changed)
        self.demo = button("体验示例团队", self.open_demo, "", "team")
        self.demo.setToolTip("切换四种角色体验完整流程。示例与真实团队隔离，关闭后清除。")
        self.box.addLayout(
            line(
                self.headline,
                label("未登录", "badge"),
                None,
                self.manage,
                self.help_button,
                self.demo,
            )
        )
        self.box.addWidget(
            label(
                "共享经过评测和审批的版本。安装到本机前，你可以检查内容和影响范围。", "muted", True
            )
        )
        self.remote_tab = button("加入团队", lambda: self.mode(False), "tab")
        self.local_tab = button(
            "本机团队" if self.exists else "创建团队", lambda: self.mode(True), "tab"
        )
        for tab in (self.remote_tab, self.local_tab):
            tab.setCheckable(True)
        self.box.addLayout(line(self.remote_tab, self.local_tab, None))
        self.box.addSpacing(4)
        body = QHBoxLayout()
        body.setSpacing(26)
        self.form = QWidget()
        self.form.setMaximumWidth(570)
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(9)
        self.caption = label("", "name")
        self.intro = label("", "muted", True)
        form.addWidget(self.caption)
        form.addWidget(self.intro)
        form.addSpacing(4)
        self.pages = QStackedWidget()
        self.addr = field("团队邀请或服务地址", "粘贴邀请信息或输入 https://…", 4096)
        self.addr.setEchoMode(QLineEdit.EchoMode.Password)
        self.addr.setText(window.team_endpoint)
        self.addr.setClearButtonEnabled(True)
        self.addr.textChanged.connect(self.remote_input)
        self.key = field("个人令牌", "粘贴管理员提供的个人令牌", 128)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.team_name = field("团队名称", "例如  研发组", 64)
        self.admin = field("初始管理员姓名", "输入你的姓名", 64)
        self.key.returnPressed.connect(self.start)
        self.admin.returnPressed.connect(self.start)
        self.addr.returnPressed.connect(
            lambda: self.key.setFocus() if self.manual else self.start()
        )
        self.team_name.returnPressed.connect(self.admin.setFocus)
        self.addr_label = label("个人邀请或服务地址", "heading")
        self.key_label = label("个人令牌", "heading")
        for title1, box1, title2, box2 in (
            (self.addr_label, self.addr, self.key_label, self.key),
            (
                label("团队名称", "heading"),
                self.team_name,
                label("初始管理员姓名", "heading"),
                self.admin,
            ),
        ):
            page = QWidget()
            grid = QVBoxLayout(page)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(6)
            for item in (title1, box1, title2, box2):
                grid.addWidget(item)
            self.pages.addWidget(page)
        form.addWidget(self.pages)
        self.location = team_lan.field(self.folder, "本机团队数据目录")
        self.locate = button("选择目录", self.choose_folder, "link", "folder")
        form.addLayout(line(self.location, self.locate))
        self.reset_admin = button("重置管理员令牌", self.reset_owner, "link")
        self.action = button("", self.start, "primary")
        self.action.setMinimumHeight(38)
        form.addSpacing(4)
        form.addWidget(self.action)
        form.addWidget(self.reset_admin)
        self.hint = label("", "sub", True)
        form.addWidget(self.hint)
        body.addWidget(self.form, 7, Qt.AlignmentFlag.AlignTop)
        self.guide = StepGuide()
        body.addWidget(self.guide, 5, Qt.AlignmentFlag.AlignTop)
        self.box.addLayout(body)
        self.status = label("", "warn", True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.hide()
        self.box.addWidget(self.status)
        self.box.addStretch()
        self.box.addLayout(
            line(
                label("连接不会上传个人技能、历史会话或项目经验。", "sub"),
                None,
                button("返回技能库", self.reject, "quiet"),
            )
        )
        self.host_changed()
        self.mode(self.exists and not window.team_endpoint)

    def open_host(self):
        dialog = team_lan.Sharing(self, self.sharing)
        dialog.exec()
        dialog.deleteLater()

    def host_changed(self):
        self.manage.setVisible(self.sharing.running)
        self.locate.setEnabled(not self.sharing.running)
        self.locate.setToolTip("停止共享后可切换数据目录。" if self.sharing.running else "")
        if getattr(self, "local", False) and self.exists:
            self.local_hint()

    def local_hint(self):
        self.hint.setText(
            "共享仍在运行。点「共享中」可停止，再切换数据目录。"
            if self.sharing.running
            else "重启后需重新开启共享。成员遗失邀请请联系主机管理员补发。"
        )

    def reset_owner(self):
        if self.busy or not self.active or not self.local or not self.exists:
            return
        dialog = ResetAdministrator(self, self.folder)
        accepted = dialog.exec()
        name = dialog.name.text().strip()
        dialog.deleteLater()
        if not accepted or not name:
            return
        folder = self.folder
        self.creating = True
        self.key.clear()
        self._begin("正在本机重置管理员令牌…")
        team_jobs.run(
            self,
            lambda: Registry(team_lan.local_path(folder)).recover_admin(name),
            self.created,
            self.show_error,
        )

    def choose_folder(self):
        if self.busy or self.sharing.running:
            return
        path = QFileDialog.getExistingDirectory(self, "选择空文件夹或已有 team.db 的本机目录")
        if not path:
            return
        try:
            candidate = team_lan.local_path(Path(path))
            exists = Registry(candidate).initialized()
            if not exists and any(candidate.iterdir()):
                raise TeamError("新建团队请选择空文件夹。要打开已有团队，请选择含 team.db 的目录。")
        except (OSError, TeamError) as exc:
            self.show_error(exc)
            return
        self.folder, self.exists = candidate, exists
        self.location.setText(str(candidate))
        self.location.setCursorPosition(0)
        self.local_tab.setText("本机团队" if exists else "创建团队")
        self.mode(True)

    @property
    def manual(self):
        text = self.addr.text().strip()
        return len(text) <= 512 and text.lower().startswith(("https://", "http://"))

    def remote_input(self):
        if self.local:
            return
        manual = self.manual
        self.addr.setEchoMode(QLineEdit.EchoMode.Normal if manual else QLineEdit.EchoMode.Password)
        self.key.setVisible(manual)
        self.key_label.setVisible(manual)
        self.pages.setFixedHeight(self.pages.currentWidget().sizeHint().height())
        self.key.clear()
        self.status.hide()
        self.action.setText("连接团队" if manual else "核对邀请")
        self.hint.setText(
            "跨电脑连接使用 HTTPS。请勿将个人令牌写入地址。"
            if manual
            else "邀请含个人登录凭据，可重复使用。请私下保存，勿转发给他人。"
        )

    def mode(self, local):
        if self.busy:
            return
        self.local = local
        if local:
            steps = (
                ("准备本机团队", "选好目录，保存管理员令牌。"),
                ("开启共享", "登录后在「局域网共享」中选择地址，配置 HTTPS。"),
                ("邀请成员", "在「成员与权限」生成私人邀请，单独交给对应成员。"),
            )
        else:
            steps = (
                ("获取邀请", "请管理员私下提供邀请，或发送服务地址和个人令牌。"),
                ("核对信息", "使用邀请时，请先核对团队、账号和证书指纹，再连接。"),
                ("选择技能", "在团队技能库中查看版本、文件与评测结果，再决定是否安装。"),
            )
        self.guide.display("管理员准备工作" if local else "如何加入团队", steps)
        self.remote_tab.setChecked(not local)
        self.local_tab.setChecked(local)
        self.status.hide()
        self.key.clear()
        self.key.show()
        self.key_label.show()
        self.location.setVisible(local)
        self.locate.setVisible(local)
        self.reset_admin.setVisible(local and self.exists)
        self.pages.setCurrentIndex(int(local and not self.exists))
        self.addr.setVisible(not local)
        self.addr_label.setVisible(not local)
        self.query = self.key if local and self.exists else self.team_name if local else self.addr
        if local and not self.exists:
            self.caption.setText("在这台电脑上创建团队")
            self.intro.setText("选择受保护的本机目录。创建后可开启局域网共享。")
            self.hint.setText("默认仅限本机使用。管理员令牌只显示一次，请妥善保存。")
            self.action.setText("创建团队并获取令牌")
        elif local:
            self.caption.setText("登录本机团队")
            self.intro.setText("登录后，管理员可在「局域网共享」中启停共享或备份数据。")
            self.action.setText("登录团队")
            self.local_hint()
        else:
            self.caption.setText("加入已有团队")
            self.intro.setText("没有邀请时，输入服务地址，再填入个人令牌。")
            self.remote_input()
        if local:
            self.addr.clear()
            self.pages.setFixedHeight(self.pages.currentWidget().sizeHint().height())
        self.query.setFocus()

    def open_demo(self):
        from .team_demo import show_demo

        show_demo(self)

    def show_error(self, exc):
        self.busy = self.creating = False
        self.demo.setEnabled(True)
        self.form.setEnabled(True)
        self.remote_tab.setEnabled(True)
        self.local_tab.setEnabled(True)
        message = str(exc) if isinstance(exc, TeamError) else "无法访问团队，请检查地址和数据目录。"
        self.status.setText(message[:170])
        self.status.setToolTip(escape(message))
        self.status.show()

    def _begin(self, message):
        self.busy = True
        self.demo.setEnabled(False)
        self.form.setEnabled(False)
        self.remote_tab.setEnabled(False)
        self.local_tab.setEnabled(False)
        self.status.setText(message)
        self.status.show()

    def start(self):
        if self.busy or not self.active:
            return
        if self.local and not self.exists:
            name, admin = self.team_name.text().strip(), self.admin.text().strip()
            if not name or not admin:
                self.show_error(TeamError("请填写团队名称和管理员姓名"))
                return
            self.creating = True
            self._begin("正在创建独立的本机团队…")
            folder = self.folder
            team_jobs.run(
                self, lambda: Registry(folder).create(name, admin), self.created, self.create_error
            )
            return
        if not self.local and not self.manual:
            self.join()
            return
        try:
            key = self.key.text().strip()
            client = (
                LocalClient(self.folder, key)
                if self.local
                else Client(self.addr.text().strip(), key)
            )
        except TeamError as exc:
            self.show_error(exc)
            return
        self.key.clear()
        self.connect_to(client)

    def join(self):
        try:
            invitation = parse_invite(self.addr.text().strip())
            dialog = team_lan.VerifyInvite(self, invitation)
            accepted = dialog.exec()
            dialog.deleteLater()
            if not accepted:
                self.addr.selectAll()
                return
            client = invitation.client()
        except TeamError as exc:
            self.show_error(exc)
            return
        self.addr.clear()
        self.connect_to(client)

    def create_error(self, exc):
        self.show_error(exc)
        # The file may have been created in a competing window.
        try:
            self.exists = Registry(self.folder).initialized()
        except TeamError:
            return
        if self.exists:
            self.local_tab.setText("本机团队")
            self.mode(True)
            self.show_error(exc)

    def created(self, result):
        if not self.active:
            return
        self.exists = True
        self.local_tab.setText("本机团队")
        dialog = FirstCredential(self, result["token"])
        dialog.exec()
        dialog.key.clear()
        dialog.deleteLater()
        self.creating = self.busy = False
        self.mode(True)
        self.connect_to(LocalClient(self.folder, result["token"]))

    def connect_to(self, client):
        self._begin("正在核对团队和成员身份…")

        def done(data):
            if not self.active or self.host.tool is not self:
                client.close()
                return
            self.busy = False
            if isinstance(client, LocalClient) and not self.sharing.running:
                self.sharing.remember(client.folder)
            self.host.open_team_panel(self, client, data)
            if isinstance(client, LanClient):
                self.host.team_endpoint = ""

        def failed(exc):
            if not self.active:
                return
            client.close()
            self.host.team_client = None
            self.show_error(exc)
            if isinstance(client, LanClient) and getattr(exc, "status", None) == 503:
                self.status.setText(
                    "请确认与主机在同一网络、主机正在共享且允许连接，再粘贴邀请重试。"
                )

        team_jobs.run(self, lambda: client.call("snapshot"), done, failed)

    def reload(self):
        if not self.busy:
            try:
                self.exists = Registry(self.folder).initialized()
            except TeamError as exc:
                self.show_error(exc)
                return
            self.local_tab.setText("本机团队" if self.exists else "创建团队")
            self.mode(self.local)

    def can_discard(self):
        return not self.creating

    def reject(self):
        if self.can_discard():
            super().reject()

    def shutdown(self):
        self.active = False
        self.key.clear()
        self.addr.clear()
