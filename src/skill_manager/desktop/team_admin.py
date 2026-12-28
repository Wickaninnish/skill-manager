"""Member changes and one-time credentials, scoped to the connected team."""

from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit

from skill_manager.team.bundle import safe_text
from skill_manager.team.protocol import ROLES, TeamError

from .widgets import Choice, Panel, button, confirm, label, line

CAPABILITIES = {
    "reader": "查看团队已发布的技能和版本，按需安装到本机。",
    "publisher": "可安装技能、提交新版本，并撤回自己待审批的版本。",
    "reviewer": "可安装技能、管理评测用例，评测并审批其他成员的提交。",
    "admin": "可提交、评测和审批版本，管理成员、下架和切换版本，查看审计记录。不能审批自己的提交。",
}


def access(member):
    if not member["active"]:
        return "已停用"
    return "可登录" if member["has_token"] else "待发令牌"


class MemberEditor(Panel):
    def __init__(self, parent, member=None):
        super().__init__(parent, "修改成员权限" if member else "添加团队成员", 498)
        self.member = member
        self.inviting = getattr(parent, "inviting", False) and not member
        self.local_admin = getattr(parent, "host_admin", False)
        self.name = QLineEdit(member["name"] if member else "")
        self.name.setReadOnly(bool(member))
        self.name.setAccessibleName("团队成员名称")
        self.name.setPlaceholderText("成员名称，最多 64 个字符")
        self.role = Choice()
        self.role.setAccessibleName("成员角色")
        for key, title in ROLES.items():
            self.role.addItem(title, key)
        if member:
            self.role.setCurrentIndex(self.role.findData(member["role"]))
        self.box.addLayout(line(self.name, self.role))
        self.scope = label("", "scope", True)
        self.box.addWidget(self.scope)
        self.active = QCheckBox("允许登录本团队")
        self.active.setChecked(not member or member["active"])
        if member:
            self.box.addWidget(self.active)
        self.hint = label("", "muted", True)
        self.box.addWidget(self.hint)
        self.actions(
            "保存权限" if member else "生成个人邀请" if self.inviting else "添加并生成令牌",
            self.save,
        )
        self.name.textChanged.connect(self.update_state)
        self.role.currentIndexChanged.connect(self.update_state)
        self.active.toggled.connect(self.update_state)
        self.update_state()

    def update_state(self):
        role = self.role.currentData()
        self.scope.setText(CAPABILITIES[role])
        if self.member:
            active = self.active.isChecked()
            self.action.setEnabled(active != self.member["active"] or role != self.member["role"])
            if not active:
                self.hint.setText("停用会使原令牌失效。之后重新启用时需要另发令牌。")
                self.action.setText("确认停用" if self.member["active"] else "保存权限")
            elif not self.member["has_token"]:
                self.hint.setText("保存后请为该成员生成新令牌，获得令牌后才能登录。")
                self.action.setText("确认启用" if not self.member["active"] else "保存权限")
            else:
                self.hint.setText("保存后按新角色授权。已安装到个人电脑的副本会保留。")
                self.action.setText("保存权限")
        else:
            valid = 1 <= len(self.name.text().strip()) <= 64
            self.action.setEnabled(valid)
            self.hint.setText(
                (
                    "邀请包含个人令牌，请私下发送给该成员。"
                    if self.inviting
                    else "此处只生成本机登录令牌。要邀请其他电脑加入，请先在团队页开启「局域网共享」。"
                    if self.local_admin
                    else "令牌只显示一次，请通过可信方式单独交给该成员。"
                )
                if len(self.name.text().strip()) <= 64
                else "请将成员名称缩短到 64 个字符以内。"
            )

    def save(self):
        try:
            safe_text(self.name.text().strip(), 64)
        except TeamError as exc:
            self.hint.setText(str(exc))
            return
        self.accept()

    def payload(self):
        role = self.role.currentData()
        if self.member:
            return dict(
                id=self.member["id"],
                revision=self.member["revision"],
                role=role,
                active=self.active.isChecked(),
            )
        return dict(name=self.name.text().strip(), role=role)


class Credential(Panel):
    """Do not retain a token on a hidden Qt child or copy it without a click."""

    def __init__(self, parent, member, token, *, own=False, invitation=False):
        super().__init__(parent, "交付个人邀请" if invitation else "保存登录令牌", 570)
        self.invitation = invitation
        account = QLineEdit(f"{member['name']}  ·  {ROLES[member['role']]}")
        account.setReadOnly(True)
        account.setAccessibleName("令牌所属成员与角色")
        account.setCursorPosition(0)
        self.box.addWidget(account)
        self.box.addWidget(
            label(
                "原令牌已失效。请妥善保存此令牌，关闭后需用新令牌重新登录。"
                if own
                else "请单独发给这位成员，在「团队技能 → 加入团队」粘贴。邀请含登录凭据，可重复使用，重新邀请或停用成员后失效。"
                if invitation
                else "仅显示这一次。请通过可信方式单独交给这位成员，不要贴到群聊或日志中。",
                "warn",
                True,
            )
        )
        self.value = QLineEdit(token)
        self.value.setReadOnly(True)
        self.value.setAccessibleName("个人邀请" if invitation else "本次生成的登录令牌")
        self.value.setEchoMode(QLineEdit.EchoMode.Password)
        self.reveal = button("显示", self.toggle, "link")
        self.copy = button(
            "复制邀请" if invitation else "复制令牌",
            self.copy_token,
            "primary" if invitation else "",
        )
        self.box.addLayout(line(self.value, self.reveal, self.copy))
        self.hint = label(
            "请通过另一条渠道核对「局域网共享」里的主机指纹。"
            if invitation
            else "复制后请注意保护剪贴板内容。",
            "sub",
            True,
        )
        self.done_button = button(
            "已保存，重新登录" if own else "已保存，关闭",
            self.accept,
            "" if invitation else "primary",
        )
        self.box.addLayout(line(self.hint, None, self.done_button))
        self.finished.connect(self.value.clear)

    def reject(self):
        if confirm(
            self,
            "已经保存邀请了吗？" if self.invitation else "已经保存令牌了吗？",
            "关闭后无法再次查看。如未保存，请稍后重新邀请。"
            if self.invitation
            else "关闭后无法再次查看。如未保存，需由管理员重新生成令牌。",
            "已保存",
        ):
            self.accept()

    def toggle(self):
        mode = QLineEdit.EchoMode
        show = self.value.echoMode() == mode.Password
        self.value.setEchoMode(mode.Normal if show else mode.Password)
        self.value.setCursorPosition(0)
        self.reveal.setText("隐藏" if show else "显示")

    def copy_token(self):
        QApplication.clipboard().setText(self.value.text())
        self.hint.setText("已复制。使用后请及时清理剪贴板。")
