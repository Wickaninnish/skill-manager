"""Disposable, fully local team walkthrough. Uses the same registry and permission checks."""

from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QVBoxLayout

from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.packages import inspect
from skill_manager.library.paths import clean_path, io_path
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.integration import prepare_install
from skill_manager.team.protocol import ROLES, TeamError, encode_bundle
from skill_manager.team.registry import Registry

from . import team_transfer
from .team_panel import PENDING, TeamPanel
from .widgets import Choice, fit_to_screen, icon, label, line, notice

GUIDE = {
    "reviewer": "在「待审批」核对交付检查 1.2.0，记录场景验收结果。代码交接示例故意缺了一项。",
    "publisher": "查看「我的提交」，或选择「提交版本」试发本机的复盘纪要。用其他身份审批。",
    "reader": "选择交付检查，核对本机的旧版本。可以安装新版，也可从历史中切换到已批准的版本。",
    "admin": "核对成员权限和审计记录，或在周报整理的「版本历史」中将 1.0.0 设为当前版本。",
}


def _example(source, name, description, body, version, files=None):
    directory = io_path(source)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\nversion: '{version}'\n---\n\n{body}\n",
        encoding="utf8",
    )
    for key, text in (files or {}).items():
        path = directory / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8")
    return source


def seed(folder):
    """No real package, path, discussion or Codex configuration is consulted."""
    registry = Registry(folder / "team")
    owner = registry.create("示例研发组", "林晨")
    clients = {"admin": LocalClient(registry.folder, owner["token"])}
    admin = clients["admin"]
    snapshot = admin.call("snapshot")
    for role, name in (("reviewer", "陈静"), ("publisher", "周杨"), ("reader", "徐昕")):
        entry = admin.call("add_member", name=name, role=role)
        clients[role] = LocalClient(registry.folder, entry["token"])
        clients[role].call("snapshot")
    publisher, reviewer = clients["publisher"], clients["reviewer"]

    def example(name, version, description, body, notes, *, base=0, publish=False, files=None):
        path = _example(folder / "examples" / name, name, description, body, version, files)
        raw = pack(path)
        item = publisher.call(
            "submit",
            bundle=encode_bundle(raw),
            version=version,
            notes=notes,
            base=base,
            digest=inspect(path).digest,
        )["release"]
        if publish:
            item = reviewer.call(
                "review",
                id=item["id"],
                revision=item["revision"],
                approve=True,
                comment="示例审批，已核对内容和自动检查。",
            )["release"]
        return item, raw

    lib = Library(folder / "library")
    target = folder / "skills"
    io_path(target).mkdir()
    root = lib.register("演练目录", target)
    _example(
        target / "retrospective",
        "复盘纪要",
        "为项目复盘准备简明的行动项与负责人",
        "# 项目复盘\n\n按观察到的结果、原因和行动项整理，不确定的结论注明待核对。",
        "1.0.0",
    )
    description = "交付新版本时核对测试和构建结果，汇总仍需人工确认的项目"
    draft = "# 交付检查\n\n1. 核对目标平台和版本。\n2. 运行项目的测试和构建，汇总结果。"
    first, raw = example(
        "交付检查", "1.0.0", description, draft, "首次整理交付前的版本和测试检查。", publish=True
    )
    local = Snapshot(warning="临时演练，未连接 Codex")
    plan = prepare_install(lib, local, None, snapshot["team_id"], first, raw, [root])
    plan.apply(lib, local, None)
    improved = draft + "\n3. 在新目录中启动交付包并复查版本。"
    second, _ = example(
        "交付检查",
        "1.1.0",
        description,
        improved,
        "补充在新目录启动程序与复查版本的步骤。",
        base=first["id"],
        publish=True,
    )
    weekly, _ = example(
        "周报整理",
        "1.0.0",
        "根据已完成工作整理团队周报",
        "# 周报\n\n按完成项、影响与未决问题整理，对未验收事项做标记。",
        "统一团队周报的完成项口径。",
        publish=True,
    )
    example(
        "周报整理",
        "1.1.0",
        "根据已完成工作整理团队周报",
        "# 周报\n\n按完成项、影响与未决问题整理，对未验收事项做标记。\n每个待办标明负责人和复核时间。",
        "为待办补充负责人和复核时间。",
        base=weekly["id"],
        publish=True,
    )

    def suite(slug, cases):
        reviewer.call(
            "suite", slug=slug, cases=cases, revision=reviewer.call("snapshot")["team"]["revision"]
        )

    suite(
        first["slug"],
        [
            {"kind": "file", "value": "references/checklist.md"},
            {"kind": "contains", "value": "失败项"},
            {
                "kind": "manual",
                "value": "模拟一次测试失败。核对说明是否要求停止发布，列出原因，并在修正后复测。",
            },
        ],
    )
    example(
        "交付检查",
        "1.2.0",
        description,
        improved
        + "\n4. 遇到失败项停止发布，列出原因，修正后复测。\n\n参阅[交付清单](references/checklist.md)。",
        "明确测试失败时的处理步骤，增加交付清单和人工场景。",
        base=second["id"],
        files={"references/checklist.md": "# 交付清单\n\n记录版本、测试、构建和复测结论。"},
    )
    suite("代码交接", [{"kind": "contains", "value": "回退步骤"}])
    example(
        "代码交接",
        "0.9.0",
        "交接项目模块时梳理入口与运行方式",
        "# 交接说明\n\n记录入口、依赖与验证结果。",
        "交接初稿，请核对是否涵盖维护步骤。",
    )
    return lib, clients, local


class Demo(QDialog):
    """Role switching exists only in this disposable window."""

    walkthrough = True

    def __init__(self, parent, folder):
        super().__init__(parent)
        self.setWindowTitle("Skill Manager · 团队演练")
        self.setWindowIcon(icon("logo"))
        self.setMinimumSize(790, 540)
        self.resize(1100, 720)
        self.lib, self.clients, self.snapshot = seed(folder)
        self.rows = self.lib.inventory()
        self.project = self.panel = self.pending_check = None
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 10, 0, 0)
        self.roles = Choice()
        self.roles.setAccessibleName("切换演练角色")
        for role in GUIDE:
            self.roles.addItem(ROLES[role], role)
        self.tip = label("", "caption", True)
        top = line(label("临时演练", "badge"), self.roles, self.tip)
        top.setContentsMargins(20, 0, 20, 0)
        top.setStretch(2, 1)
        self.box.addLayout(top)
        self.roles.currentIndexChanged.connect(self.switch)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.focus_search)
        QShortcut(QKeySequence("F5"), self, activated=lambda: self.panel.reload())
        self.switch()

    def focus_search(self):
        self.panel.query.setFocus()
        self.panel.query.selectAll()

    def switch(self, *_):
        role = self.roles.currentData()
        client = self.clients[role]
        if self.panel and self.panel.busy:
            self._reset_role()
            self.panel.note("请等待本次操作完成。")
            return
        try:
            data = client.call("snapshot")
        except TeamError as exc:
            self._reset_role()
            self.panel.note(f"{exc}  关闭并重新进入演练可重置所有角色。", True)
            return
        if self.panel:
            self.panel.shutdown()
            self.box.removeWidget(self.panel)
            self.panel.hide()
            self.panel.deleteLater()
        self.role = role
        self.tip.setText(GUIDE[role])
        self.panel = TeamPanel(self, client, data)
        self.panel.setWindowFlags(Qt.WindowType.Widget)
        self.panel.use_page_layout()
        self.panel.disconnect_button.hide()
        self.panel.close_button.setText("结束演练")
        self.panel.close_button.clicked.disconnect()
        self.panel.close_button.clicked.connect(self.reject)
        self.panel.finished.connect(self.reject)
        self.panel.disconnect_requested.connect(self.reject)
        self.box.addWidget(self.panel, 1)
        if role == "reviewer":
            self.panel.switch(PENDING)
            for index, item in enumerate(self.panel.entries):
                if item["name"] == "交付检查":
                    self.panel.grid.setCurrentCell(index, 0)
                    break
        self.panel.note("示例数据仅在临时目录中使用。关闭后清除，不影响个人技能和真实团队。")

    def _reset_role(self):
        self.roles.blockSignals(True)
        self.roles.setCurrentIndex(self.roles.findData(self.role))
        self.roles.blockSignals(False)

    def refresh(self):
        self.rows = self.lib.inventory()

    team_install = team_transfer.install
    team_inspect = team_transfer.inspect_release
    team_submit = team_transfer.submit

    def reject(self):
        if self.panel and self.panel.busy:
            self.panel.show()
            self.panel.note("操作完成后即可结束演练。")
            return
        if self.panel:
            self.panel.shutdown()
        for client in self.clients.values():
            client.close()
        super().reject()


def show_demo(parent=None):
    try:
        temp = io_path(Path(gettempdir()).resolve())
        with TemporaryDirectory(prefix="skill-team-demo-", dir=temp) as tmp:
            dialog = Demo(parent, clean_path(tmp))
            fit_to_screen(dialog)
            dialog.exec()
            dialog.deleteLater()
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        notice(parent, "未能完成团队演练", exc)
        return 1
