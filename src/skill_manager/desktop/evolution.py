"""Review evidence, approve an improvement and track subsequent work in the same project."""

import sqlite3
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from skill_manager import __version__
from skill_manager.context_hook import context, live_path, score, source_stamp
from skill_manager.library import review_log
from skill_manager.library.codex_history import hook_status
from skill_manager.library.experience import (
    CREATE,
    FEEDBACK,
    IMPROVE,
    KINDS,
    ROUTE,
    RULE,
    SKIP,
    STRONG,
    Proposal,
    by_skill,
    draft_text,
    metrics,
    review_packet,
)
from skill_manager.library.improvements import change_hook, hook_config, hook_target, reviewed
from skill_manager.library.learning import (
    Learning,
    destinations,
    location,
    routable,
    sources,
    suggestions,
    writable_source,
)
from skill_manager.library.packages import LibraryError, inspect, key_for
from skill_manager.library.paths import long_path
from skill_manager.library.retrospective import suggested
from skill_manager.library.review_queue import allowance, cached, matches

from . import dialogs, outcomes, retrospective, review_inbox
from .codex import find_codex
from .evidence_view import EvidenceView
from .library_view import RowSteps, SourceName, density_button, set_row_height
from .widgets import (
    AMBER,
    MUTED,
    TEAL,
    Choice,
    EmptyMessage,
    Panel,
    Search,
    StepGuide,
    button,
    cell,
    confirm,
    label,
    line,
    notice,
    table,
)

SUGGEST, REVIEWS, TASKS, STATS, RULES, HISTORY = VIEWS = (
    "改进建议",
    "Codex 复盘",
    "任务记录",
    "技能表现",
    "项目经验",
    "改进历史",
)


def when(stamp):
    return datetime.fromtimestamp(stamp).strftime("%m-%d %H:%M") if stamp else "尚未检查"


def summary(m):
    passed = f"验收通过 {m['passed']}/{m['rated']}" if m["rated"] else "暂无人工验收"
    usage = ""
    if m["measured"]:
        usage = f"\n整轮用量 {m['tokens']:,} Tokens"
        if m["cached_measured"]:
            usage += f"\n其中缓存输入 {m['cached_input']:,} Tokens"
        usage += f"\n用量可见 {m['measured']} 轮，含缓存明细 {m['cached_measured']} 轮。"
        usage += "\n用量可能不完整，无法折算为单个技能的费用。"
    return (
        f"样本 {m['count']}  ·  {passed}  ·  需返工 {m['redo']}"
        f"\n疑似纠正 {m['corrections']}  ·  失败操作 {m['failures']}  ·  耗时中位数 "
        + (str(m["seconds"]) + " 秒" if m["seconds"] is not None else "未知")
        + usage
    )


def task_sections(task):
    state = {"completed": "已结束", "interrupted": "已中断", "failed": "执行失败"}.get(
        task.status, "未知"
    )
    lines = [f"{when(task.stamp)}  ·  {state}  ·  {task.feedback}"]
    if task.incomplete:
        lines.append("记录不完整，不参与自动建议")
    if task.correction:
        lines.append("这轮可能是对上一轮的纠正")
    if task.followup:
        lines.append("后续疑似纠正  " + task.followup)
    if task.seconds is not None:
        lines.append(f"耗时 {task.seconds} 秒")
    if task.usage is not None:
        lines.append(f"整轮用量 {task.usage:,} Tokens，可能只覆盖部分请求")
        if task.cached_input is not None:
            lines.append(f"其中缓存输入 {task.cached_input:,}，已计入总量")
    if task.hits:
        lines.append("已提供项目提示  " + "、".join(f"#{i}" for i in task.hits))
    lines.append(f"失败操作 {task.failures} 次")
    if task.checks:
        lines.append(
            ("检测到检查命令  " if task.checks_verified else "旧版检查线索（需重读）  ")
            + "、".join(task.checks)
        )
    yield "任务摘要", task.title
    if task.note:
        yield "验收备注", task.note
    yield "执行记录", "\n".join(lines)
    lines = []
    for e in task.evidence:
        version = (
            f"前后同指纹  {e.version or '未标版本'}  ·  {e.digest[:12]}"
            if e.digest
            else "当时版本未核实"
        )
        lines.append("\n".join([f"{e.kind}  ·  {e.name}", e.path or "未确定来源", version]))
    if not task.evidence:
        lines.append("未发现直接证据，仍可能使用过技能。")
    yield "技能证据", "\n\n".join(lines)
    yield "Codex 记录编号", "会话  " + task.thread + "\n轮次  " + task.turn


def evidence(items, path=None):
    return "\n\n".join(
        when(t.stamp)
        + "  ·  "
        + t.feedback
        + (
            "  ·  " + "、".join(e.kind for e in t.evidence if e.path == path and e.kind in STRONG)
            if path
            else ""
        )
        + "\n"
        + t.title
        + ("\n验收备注  " + t.note if t.note else "")
        + ("\n疑似纠正  " + t.followup if t.followup else "")
        for t in items[:12]
    )


def editable(text):
    box = QPlainTextEdit()
    box.setPlainText(text)
    return box


class Editor(Panel):
    def __init__(self, parent, proposal):
        super().__init__(parent, "审阅改进草案", 700, 578)
        self.panel = parent
        self.proposal = proposal
        self.revision = None
        self.reviewed_packet = None
        self.kind = Choice()
        self.kind.addItems(KINDS)
        self.kind.setCurrentText(proposal.kind)
        self.target = Choice()
        self.target.setMinimumContentsLength(18)
        self.target.setSizeAdjustPolicy(
            Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.target.setAccessibleName("技能来源与版本")
        self.kind.setAccessibleName("改进方式")
        self.target.setPlaceholderText("请选择具体来源")
        self.name = QLineEdit()
        self.name.setPlaceholderText("新技能名称，例如 weekly-report")
        if proposal.kind == CREATE:
            self.name.setText(proposal.name)
        self.root = Choice()
        self.root.setAccessibleName("新技能安装位置")
        self.root.setMinimumContentsLength(18)
        self.root.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.root.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.root.addItem("仅存入仓库", None)
        for rid, root in dialogs.writable(parent.lib).items():
            self.root.addItem(root["name"] + "  ·  " + root["path"], rid)
            self.root.setItemData(self.root.count() - 1, root["path"], Qt.ItemDataRole.ToolTipRole)
        self.root.currentTextChanged.connect(self.root.setToolTip)
        self.root.setToolTip(self.root.currentText())
        self.box.addLayout(line(self.kind, self.target, self.name))
        self.box.addWidget(self.root)
        self.trigger = QLineEdit(proposal.trigger)
        self.trigger.setPlaceholderText("适用的任务或短语")
        self.trigger.setMaxLength(128)
        self.box.addLayout(line(label("适用任务", "muted"), self.trigger))
        self.box.addWidget(label("参考依据  ·  历史内容未经核实，请勿直接照搬", "sub"))
        linked = [t for t in parent.tasks if t.key in proposal.tasks]
        self.examples = dialogs.text_area(evidence(linked) or proposal.reason)
        self.examples.setMaximumHeight(110)
        self.box.addWidget(self.examples)
        self.note = label("", "scope", True)
        self.box.addWidget(self.note)
        self.body = editable(proposal.advice)
        self.body.setAccessibleName("改进正文")
        self.body.setPlaceholderText("写下适用边界、可复用步骤和验收方法。请移除私人信息。")
        self.box.addWidget(self.body, 1)
        self.ai = button("Codex 复盘", self.analyze)
        self.ai.setToolTip("先审阅任务证据和将要发送的内容。需要 ChatGPT 登录，会消耗 Codex 额度。")
        self.original = button("还原草案", self.reset, "link")
        self.original.hide()
        self.action = button("下一步", self.save, "primary")
        self.box.addLayout(
            line(
                button("复制材料", self.packet, "link"),
                self.ai,
                self.original,
                None,
                button("取消", self.reject),
                self.action,
            )
        )
        self.kind.currentTextChanged.connect(self.update_kind)
        self.target.currentIndexChanged.connect(self.update_target)
        self.update_kind()

    def update_kind(self, *_):
        kind = self.kind.currentText()
        self.name.setVisible(kind == CREATE)
        self.root.setVisible(kind == CREATE)
        self.target.setVisible(kind in (ROUTE, IMPROVE))
        if kind in (ROUTE, IMPROVE):
            old_path = self.target.currentData() or self.proposal.path
            self.target.blockSignals(True)
            self.target.clear()
            for path, (name, version, _) in sorted(
                self.panel.available.items(), key=lambda x: x[1][0]
            ):
                if kind == IMPROVE and not self.panel.writable(path):
                    continue
                if kind == ROUTE and self.panel.routes.get(path) != name.casefold():
                    continue
                self.target.addItem(f"{name}  {version}  ·  {path}", path)
                self.target.setItemData(self.target.count() - 1, path, Qt.ItemDataRole.ToolTipRole)
            self.target.setCurrentIndex(self.target.findData(old_path))
            self.target.blockSignals(False)
        self.note.setText(
            {
                RULE: "仅在当前项目匹配。审阅并确认下方提示，最多 250 字。",
                ROUTE: "仅列出已核实在本项目启用的来源。匹配时提示参考该技能，不改变启停设置。",
                IMPROVE: "只追加下方内容到 SKILL.md。若已纳管，将更新仓库和所有已选安装位置。",
                CREATE: "根据适用任务和下方正文创建 SKILL.md。建议先保存到仓库，核对后再分发。",
            }[kind]
        )
        self.action.setText("预览文件变更" if kind in (IMPROVE, CREATE) else "预览项目提示")
        if kind in (ROUTE, IMPROVE) and not self.target.count():
            self.note.setText(
                "暂无可用来源。请先核对本项目的技能启用状态。"
                if kind == ROUTE
                else "没有可以直接修改的来源。可改为提炼项目经验或新建技能。"
            )
        self.update_target()

    def update_target(self):
        self.target.setToolTip(self.target.currentData() or "")
        self.target_stamp = (
            source_stamp(self.target.currentData()) if self.kind.currentText() == ROUTE else None
        )
        self.action.setEnabled(
            self.kind.currentText() not in (ROUTE, IMPROVE) or bool(self.target.currentData())
        )
        self.ai.setEnabled(bool(self.proposal.tasks) and self.action.isEnabled())
        if (
            self.proposal.key in getattr(self.panel, "analyzed", set())
            and self.kind.currentText() == self.proposal.kind
            and (
                self.kind.currentText() not in (IMPROVE, ROUTE)
                or self.target.currentData() == self.proposal.path
            )
        ):
            self.ai.setText("查看复盘")
        else:
            self.ai.setText("Codex 复盘")

    def reset(self):
        self.revision = None
        self.reviewed_packet = None
        self.kind.setEnabled(True)
        self.target.setEnabled(True)
        self.name.setEnabled(True)
        self.original.hide()
        self.body.setPlainText(self.proposal.advice)
        self.update_kind()

    def analyze(self, *, retry=False):
        try:
            kind = self.kind.currentText()
            path = self.target.currentData() if kind in (ROUTE, IMPROVE) else ""
            proposal = replace(
                self.proposal,
                source_key=self.proposal.source_key
                or (
                    self.proposal.key
                    if self.proposal.reason not in ("人工发起", "人工提炼")
                    else ""
                ),
                kind=kind,
                path=path,
                trigger=self.trigger.text().strip(),
                name=self.panel.available[path][0]
                if path
                else self.name.text().strip()
                if kind == CREATE
                else "",
            )
            if not 3 <= len(proposal.trigger) <= 128:
                raise LibraryError("请先填写适用任务，限 3 至 128 字。")
            p = retrospective.review(self, proposal, retry=retry)
            if p is None:
                return False
            self.fill(p)
            return True
        except Exception as exc:
            notice(self, "未完成复盘", exc)
            return False

    def fill(self, p):
        self.revision = p
        self.body.setPlainText(p.advice)
        self.original.show()
        self.kind.setEnabled(False)
        self.target.setEnabled(False)
        self.name.setEnabled(p.kind == CREATE and not p.name)
        self.note.setText(
            (
                f"将替换第 {p.replace_line} 行起的正文段落。"
                if p.replace_line
                else "将追加到 SKILL.md。"
                if p.kind == IMPROVE
                else "已填入建议。"
            )
            + "核对下方正文后再预览。还原草案可重选来源。"
        )

    def packet(self):
        panel = Panel(self, "在已有会话中复盘", 650, 476)
        panel.box.addWidget(
            label(
                "管理器不会发送内容。检查并删去敏感信息后，可复制到自己的 Codex 会话。发送会使用该会话额度，返回的草案可粘贴到编辑框。",
                "warn",
                True,
            )
        )
        raw = review_packet(replace(self.proposal, kind=self.kind.currentText()), self.panel.tasks)
        content = editable(raw)
        panel.box.addWidget(content, 1)
        panel.actions("复制复盘材料")
        if panel.exec():
            QApplication.clipboard().setText(content.toPlainText())

    def save(self):
        try:
            p = replace(
                self.revision or self.proposal,
                kind=self.kind.currentText(),
                trigger=self.trigger.text().strip(),
                advice=self.body.toPlainText().strip(),
                path="",
                name="",
            )
            if p.kind == CREATE:
                p.name = self.name.text().strip()
            if p.kind in (ROUTE, IMPROVE):
                p.path = self.target.currentData()
                if not p.path:
                    raise LibraryError("请先选择一份技能来源")
                p.name = self.panel.available[p.path][0]
                if p.kind == ROUTE and (
                    not self.target_stamp or source_stamp(p.path) != self.target_stamp
                ):
                    raise LibraryError("所选来源已改变，请关闭草案并刷新技能库后重试")
                if p.kind == ROUTE and p.name not in p.advice:
                    p.advice = f"可参考技能 {p.name}。" + p.advice
            reviewed(p)
            if self.panel.apply(
                p, self.proposal.key, self.root.currentData(), self.reviewed_packet
            ):
                self.accept()
        except Exception as exc:
            notice(self, "未采用这项改进", exc)


class Evolution(Panel):
    def __init__(self, window):
        super().__init__(window, "能力进化", 1100, 720)
        self.window = window
        self.lib = window.lib
        self.project = window.project
        self.store = Learning(self.lib.folder, self.project)
        self.learner = window.learner
        self.learner.changed.connect(self.check_done)
        self.mode = SUGGEST
        self.reviews = []
        self.last_review = ""
        self.focus_name = ""
        self.focus_paths = None
        self.origin = None
        self.linked = set()
        self.selection = {}
        self.message = ""
        self.box.setSpacing(10)
        self.box.setContentsMargins(22, 20, 22, 16)
        self.box.removeWidget(self.headline)
        self.automatic = QCheckBox("后台学习")
        self.automatic.setToolTip("仅当前选中的已授权项目，每 10 分钟检查一次。项目有活动时延后。")
        self.automatic.clicked.connect(self.toggle)
        self.fetch = button("读取历史", self.read, "primary", "download")
        self.auto_review = button("自动复盘", lambda: retrospective.preferences(self))
        self.box.addLayout(
            line(
                self.headline,
                label("Codex · 当前项目", "badge"),
                None,
                self.automatic,
                self.auto_review,
                self.fetch,
            )
        )
        self.status = label("", "sub", True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.box.addWidget(self.status)
        self.totals = label("", "scope", True)
        self.box.addWidget(self.totals)
        self.tabs = {}
        for name in VIEWS:
            b = button(name, lambda n=name: self.switch(n), "tab")
            b.setCheckable(True)
            self.tabs[name] = b
        views = line(*self.tabs.values(), None)
        views.setSpacing(3)
        self.box.addLayout(views)
        self.query = Search()
        self.query.setAccessibleName("查找学习记录")
        self.query.setMinimumWidth(98)
        self.query.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.query.setPlaceholderText("查找任务、技能或处理结果")
        self.query.textChanged.connect(self.search)
        self.day = Choice()
        self.day.setAccessibleName("按任务完成日期筛选")
        self.day.setToolTip("按本机完成日期筛选任务记录和技能表现，其他页面保留全部日期。")
        self.day.setMinimumWidth(132)
        self.day.currentIndexChanged.connect(self.render)
        self.feedback = Choice()
        self.feedback.addItems(["全部反馈", *FEEDBACK])
        self.feedback.setAccessibleName("按任务验收结果筛选")
        self.feedback.currentIndexChanged.connect(self.render)
        self.add = button("新增经验", self.add_rule, "", "plus")
        self.back = button("返回建议", self.return_to_source, "link")
        self.simulate = button("试匹配", self.try_prompt)
        self.connect_hint = button("接入提示", self.configure)
        self.jumps = [
            button(text, lambda part=i: self.jump_to(part), "link")
            for i, text in enumerate(("修改依据", "具体改动", "验收用例"))
        ]
        self.reset_search = button("", self.reset_results, "reset", "reset")
        self.reset_search.setToolTip("重置当前搜索和筛选，保留关联任务范围")
        self.reset_search.setAccessibleName("重置当前搜索和筛选")
        for combo in (self.day, self.feedback):
            combo.setProperty("filterBox", True)
        tools = line(
            self.back,
            self.query,
            self.day,
            self.feedback,
            self.reset_search,
            *self.jumps,
            self.add,
            self.simulate,
            self.connect_hint,
        )
        tools.setSpacing(6)
        tools.setStretch(1, 1)
        self.box.addLayout(tools)
        split = self.split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(14)
        self.grid = table(["类型", "任务", "依据"], [80, 0, 88], 50)
        self.query.bind_results(self.grid)
        self.density_toggle = density_button(self, window, self.size_queue)
        tools.addWidget(self.density_toggle)
        self.grid.setMinimumWidth(295)
        self.grid.setItemDelegateForColumn(1, SourceName(self.grid))
        self.grid.currentCellChanged.connect(self.select)
        self.empty = EmptyMessage("growth")
        self.empty.setMinimumWidth(252)
        self.empty.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        left = QWidget()
        area = QVBoxLayout(left)
        area.setContentsMargins(0, 0, 0, 0)
        area.addWidget(self.grid, 1)
        area.addWidget(self.empty, 1)
        split.addWidget(left)
        details = self.evidence_panel = QFrame()
        details.setObjectName("evidence")
        details.setMinimumWidth(308)
        body = QVBoxLayout(details)
        body.setContentsMargins(13, 10, 13, 12)
        body.setSpacing(7)
        self.caption = label("", "heading")
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.steps = RowSteps(self.grid, "条记录")
        title_row = line(self.caption, self.steps)
        title_row.setStretch(0, 1)
        body.addLayout(title_row)
        self.details = EvidenceView()
        body.addWidget(self.details, 1)
        self.controls = QHBoxLayout()
        self.controls.setSpacing(5)
        body.addLayout(self.controls)
        split.addWidget(details)
        split.setChildrenCollapsible(False)
        split.setSizes([486, 452])
        split.handle(1).setToolTip("拖动调整证据栏宽度")
        self.box.addWidget(split, 1)
        self.welcome = QWidget()
        welcome_box = QVBoxLayout(self.welcome)
        welcome_box.setContentsMargins(0, 0, 0, 0)
        welcome_box.addStretch()
        guide = self.guide = StepGuide()
        guide.setFixedWidth(584)
        guide.display(
            "从一次本地复盘开始",
            [
                ("读取任务证据", "点击右上角「读取历史」，核对范围后读取本项目已结束的任务。"),
                (
                    "核对结果，留下经验",
                    "在「任务记录」标记验收结果，或点「新增经验」直接记录做法。",
                ),
                ("观察后续变化", "在「技能表现」查看关联任务和人工验收结果，再决定是否调整技能。"),
            ],
        )
        welcome_box.addWidget(guide)
        welcome_box.setAlignment(guide, Qt.AlignmentFlag.AlignHCenter)
        welcome_box.addStretch()
        self.box.addWidget(self.welcome, 1)
        self.bottom = label("", "sub")
        self.bottom.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.erase = button("清除本项目记录", self.clear, "link")
        foot = line(
            self.bottom,
            self.erase,
            button("返回技能库", self.reject, "quiet"),
        )
        foot.setStretch(0, 1)
        self.box.addLayout(foot)
        self.unavailable = False
        self.reload()
        if self.reviews:
            self.switch(REVIEWS)
        elif self.tasks and not self.pending:
            self.switch(TASKS)

    def reload(self):
        try:
            self.unavailable = False
            self.load_records()
        except (
            OSError,
            sqlite3.Error,
            ValueError,
            KeyError,
            AttributeError,
            TypeError,
            OverflowError,
        ) as exc:
            self.unavailable = True
            self.tasks = []
            self.reviews = []
            self.pending = []
            self.records = []
            self.entries = []
            self.visible_tasks = []
            self.stats = []
            self.grid.setRowCount(0)
            self.grid.hide()
            self.select(-1)
            self.caption.setText("检查数据目录后重试")
            self.details.present([("学习库", str(self.store.path)), ("读取失败", str(exc)[:300])])
            self.status.setText(str(self.project))
            self.totals.setText("无法读取学习记录，已暂停本页操作")
            self.tabs[SUGGEST].setText(SUGGEST)
            self.tabs[REVIEWS].setText(REVIEWS)
            self.learner.badge(self.store.scope, 0)
            self.empty.display(
                "无法载入记录", "请确认数据目录可用且没有其他程序占用，再点击右上角「重试」。"
            )
            self.welcome.hide()
            self.split.show()
            self.evidence_panel.show()
            self.totals.show()
            self.empty.show()
            self.bottom.clear()
            self.automatic.setChecked(False)
            self.fetch.setText("重试")
            self.fetch.setEnabled(True)
        for control in [
            self.query,
            self.day,
            self.feedback,
            self.automatic,
            self.auto_review,
            self.add,
            self.back,
            self.simulate,
            self.connect_hint,
            self.erase,
            *self.tabs.values(),
        ]:
            control.setEnabled(not self.unavailable)

    def load_records(self):
        self.available = sources(self.window.rows, self.lib.roots)
        self.targets = destinations(self.window.rows, self.lib.roots)
        self.routes = routable(self.window.snapshot, self.project)
        self.tasks = self.store.tasks()
        self.dates = {t.key: datetime.fromtimestamp(t.stamp).date().isoformat() for t in self.tasks}
        chosen = self.day.currentData()
        self.day.blockSignals(True)
        self.day.clear()
        self.day.addItem("全部日期", "")
        dates = set(self.dates.values())
        if chosen:
            dates.add(chosen)
        for date in sorted(dates, reverse=True):
            self.day.addItem(date, date)
        self.day.setCurrentIndex(max(0, self.day.findData(chosen)))
        self.day.blockSignals(False)
        events = self.lib.history()
        self.change_events = {e["id"]: e for e in events}
        self.records = self.store.refresh_history(events)
        self.opened = {}
        self.pending = suggestions(
            self.tasks, self.available, self.records, self.window.rows, self.targets, self.routes
        )
        results = cached(self.store)
        self.reviews = review_log.recent(self.store, self.pending, self.available)
        self.tabs[REVIEWS].setText(REVIEWS + (f" {len(self.reviews)}" if self.reviews else ""))
        self.analyzed = {
            p.key
            for p in self.pending
            if matches(p, self.tasks, self.available[p.path][2] if p.path else "", results)
        }
        self.pending.sort(key=lambda p: p.key not in self.analyzed)
        self.learner.badge(self.store.scope, len(self.pending))
        self.tabs[SUGGEST].setText(SUGGEST + (f" {len(self.pending)}" if self.pending else ""))
        opts = self.store.settings()
        self.automatic.setChecked(bool(opts["automatic"]))
        limit, used = allowance(self.store)
        self.auto_review.setText(f"自动复盘  {used}/{limit}" if limit else "自动复盘 · 关")
        self.auto_review.setToolTip(
            "另行授权后，后台学习可在空闲时提交受限材料给 Codex。仅生成待审草案。"
        )
        job = self.learner.job
        self.fetch.setEnabled(not job or job.store.scope == self.store.scope)
        active = job and job.store.scope == self.store.scope
        self.fetch.setText(("取消复盘" if job.reviewing else "取消读取") if active else "读取历史")
        message = (
            self.message
            or opts["message"]
            or (
                "仅读取已结束的任务，自动复盘需单独授权。"
                if not self.tasks
                else "已从本机载入任务记录。"
            )
        )
        if message.startswith("检查 "):
            message = "最近一次读取  " + message
        project = self.status.fontMetrics().elidedText(
            self.project.name or str(self.project), Qt.TextElideMode.ElideMiddle, 205
        )
        self.status.setText(f"{project}   ·   {message}")
        self.status.setToolTip(f"{self.project}   ·   共 {len(self.tasks)} 轮   ·   {message}")
        self.bottom.setText("最近读取  " + when(opts["checked"]) + "    ·    仅人工标记计入验收")
        self.bottom.setToolTip(self.bottom.text())
        self.render()

    def performance(self, day="", *, skill_name="", source_paths=None):
        self.day.blockSignals(True)
        if day and self.day.findData(day) < 0:
            self.day.addItem(day, day)
        self.day.setCurrentIndex(self.day.findData(day))
        self.day.blockSignals(False)
        self.switch(STATS, skill_name, source_paths)

    def search(self):
        # Once the user edits the query, leave the exact library selection.
        self.focus_name = ""
        self.focus_paths = None
        self.render()

    def show_tasks(self, keys):
        """Inspect or rate precisely the evidence behind one suggestion/source."""
        self.origin = (self.mode, self.query.text(), self.focus_name, self.focus_paths)
        self.linked = set(keys)
        self.back.setText("返回" + self.mode)
        self.mode = TASKS
        self.feedback.blockSignals(True)
        self.feedback.setCurrentIndex(0)
        self.feedback.blockSignals(False)
        self.focus_name = ""
        self.focus_paths = None
        self.set_query("")
        self.render()

    def return_to_source(self):
        if self.origin:
            self.mode, text, self.focus_name, self.focus_paths = self.origin
            self.origin = None
            self.linked.clear()
            self.set_query(text)
            self.render()

    def set_query(self, text):
        self.query.blockSignals(True)
        self.query.setText(text)
        self.query.blockSignals(False)

    def size_queue(self, dense):
        # Keep the path visible even in compact mode when comparing sources.
        minimum = 46 if self.mode == STATS else 38
        set_row_height(self.grid, minimum if dense else (56 if self.mode == STATS else 50))

    def reset_results(self):
        if self.mode in (TASKS, STATS) and not self.origin:
            self.day.blockSignals(True)
            self.day.setCurrentIndex(0)
            self.day.blockSignals(False)
        if self.mode == TASKS:
            self.feedback.blockSignals(True)
            self.feedback.setCurrentIndex(0)
            self.feedback.blockSignals(False)
        self.set_query("")
        self.search()
        self.query.setFocus()

    def update_scope(self):
        filtered = self.mode in (TASKS, STATS)
        self.add.setVisible(self.mode in (SUGGEST, RULES))
        self.simulate.setVisible(self.mode == RULES)
        self.connect_hint.setVisible(self.mode == RULES)
        self.feedback.setVisible(self.mode == TASKS)
        self.back.setVisible(self.origin is not None)
        self.day.setVisible(filtered and not self.origin)
        day = self.day.currentData() if filtered and not self.origin else ""
        self.reset_search.setVisible(
            bool(
                self.query.text()
                or day
                or self.focus_name
                or self.focus_paths is not None
                or (self.mode == TASKS and self.feedback.currentIndex())
            )
        )
        self.visible_tasks = [
            t
            for t in self.tasks
            if (not self.origin or t.key in self.linked)
            and (not day or self.dates[t.key] == day)
            and (
                self.mode != TASKS
                or not self.feedback.currentIndex()
                or t.feedback == self.feedback.currentText()
            )
        ]
        self.stats = by_skill(self.visible_tasks)
        if self.mode == STATS and (self.focus_paths is not None or self.focus_name):
            self.stats = [
                (path, group)
                for path, group in self.stats
                if (self.focus_paths is None or location(path) in self.focus_paths)
                and (not self.focus_name or self.focus_name == group[0].uses[path].name.casefold())
            ]
            included = {t.key for _, group in self.stats for t in group}
            self.visible_tasks = [t for t in self.visible_tasks if t.key in included]
        counts = metrics(self.visible_tasks)
        result = (
            f"人工验收通过 {counts['passed']} / {counts['rated']}"
            if counts["rated"]
            else "暂无人工验收"
        )
        total = f"{len(self.visible_tasks)} 轮任务"
        if self.origin:
            total = f"关联任务 {len(self.visible_tasks)} 轮"
        elif self.focus_name or self.focus_paths is not None:
            total = f"所选来源 {len(self.visible_tasks)} 轮"
        skills = f"{len(self.stats)} 份技能"
        if filtered:
            used = sum(bool(t.uses) and t.feedback != SKIP for t in self.visible_tasks)
            pairs = sum(len(group) for _, group in self.stats)
            self.totals.setText(
                f"{total}      {used} 轮有使用证据      {skills}      {pairs} 次关联      {result}"
            )
            self.totals.setToolTip(
                "同一轮内同一来源只计一次，多技能分别计入。排除的任务保留在列表中。"
            )
        else:
            self.totals.setText(
                f"项目全部 {len(self.tasks)} 轮      有使用证据的技能 {len(self.stats)} 份      待审阅 {len(self.pending)} 项      {result}"
            )
            self.totals.setToolTip("改进建议根据本项目全部已读取的任务生成，不受任务日期筛选影响。")
        if self.mode == REVIEWS:
            self.totals.setText(
                f"已保存 {len(self.reviews)} 份复盘      每项保留最新结果      查看不消耗额度      {result}"
            )
            self.totals.setToolTip("只在确认后才会修改技能。每个项目最多保留最近 50 项。")
        if self.window.tool is self:
            title = f"Skill Manager {__version__}  ·  能力进化  ·  {self.mode}"
            if filtered:
                title += f"  ·  {'关联任务' if self.origin else day or '全部日期'}  ·  {total}  ·  {skills}"
            self.window.setWindowTitle(title)

    def check_done(self, scope, message):
        if scope == self.store.scope:
            self.message = message
            self.reload()
        elif self.learner.job is None:
            self.fetch.setEnabled(True)

    def consent(self, automatic):
        detail = (
            "每 10 分钟在管理器中检查所选项目，近期有活动时延后。"
            if automatic
            else "本次只读检查。"
        )
        return confirm(
            self,
            "允许读取本项目的 Codex 历史？",
            f"{self.project}\n\n{detail}仅取最近 30 天内有明确结束时间的交互任务。"
            "手动读取包括活跃会话中已结束的轮次。"
            "按会话核对本地 Codex 日志中的工具证据和用量。"
            "在本机保留最多 1000 轮短摘要、技能来源和操作统计。自动脱敏无法覆盖所有私密信息。"
            "不保存完整对话和工具输出。读取历史不向模型发送内容，自动复盘需另行开启。可随时清除。",
            "允许后台学习" if automatic else "读取本次",
        )

    def read(self):
        if self.unavailable:
            self.reload()
        elif self.learner.job:
            if self.learner.job.store.scope == self.store.scope:
                self.learner.stop()
        elif self.store.settings()["automatic"] or self.consent(False):
            self.learner.start(self.store)

    def toggle(self, enabled):
        if enabled and not self.consent(True):
            self.automatic.setChecked(False)
            return
        self.store.enable(enabled)
        if enabled:
            self.learner.start(self.store, True)
        elif self.learner.job and self.learner.job.store.scope == self.store.scope:
            self.learner.stop()
        self.reload()

    def clear(self):
        if confirm(
            self,
            "清除本项目的学习记录？",
            "会关闭后台学习，清除任务摘要、验收标记、Codex 复盘、用例、建议和已采用的项目提示，暂停本版计数。已安装的技能、操作历史、接入文件和 Codex 原会话保持不变。旧版接入需另行移除。",
            "确认清除",
        ):
            if self.learner.job and self.learner.job.store.scope == self.store.scope:
                self.learner.stop()
            self.store.clear()
            self.message = ""
            self.selection.clear()
            self.last_review = ""
            self.feedback.blockSignals(True)
            self.feedback.setCurrentIndex(0)
            self.feedback.blockSignals(False)
            self.day.blockSignals(True)
            self.day.setCurrentIndex(0)
            self.day.blockSignals(False)
            self.switch(SUGGEST)
            self.reload()

    def switch(self, mode, term="", source_paths=None):
        self.mode = mode
        self.origin = None
        self.linked.clear()
        self.focus_name = term.casefold()
        self.focus_paths = {location(p) for p in source_paths} if source_paths is not None else None
        self.set_query(term)
        self.render()

    def identity(self, value):
        if self.mode == STATS:
            path, group = value
            return path, group[0].uses[path].name.casefold()
        if self.mode in (RULES, HISTORY):
            return value["id"]
        return value.key

    def matches(self, query, fields, value):
        if not query or self.focus_name:
            return True
        if self.mode == STATS:
            # Never expand the other skills or the full task bodies of a group.
            extra = [value[0]]
        elif self.mode == TASKS:
            extra = [e.name for e in value.evidence] + value.checks + [value.followup]
        elif self.mode == SUGGEST:
            extra = [value.advice, value.reason, value.path]
        elif self.mode == REVIEWS:
            extra = [value.proposal.path, value.proposal.trigger, value.origin]
        else:
            extra = [value["advice"], value["reason"], value["path"]]
        return query in " ".join([*fields, *extra]).casefold()

    def items(self):
        if self.mode == REVIEWS:
            for item in self.reviews:
                p = item.proposal
                yield ((p.kind, p.name or p.trigger, when(item.at)), item)
        elif self.mode == SUGGEST:
            for p in self.pending:
                yield (
                    (
                        p.kind,
                        p.name + "  " + p.trigger if p.name else p.trigger,
                        "已复盘" if p.key in self.analyzed else f"{len(p.tasks)} 轮",
                    ),
                    p,
                )
        elif self.mode == TASKS:
            for t in self.visible_tasks:
                yield (t.feedback, t.title, when(t.stamp)), t
        elif self.mode == STATS:
            for path, group in self.stats:
                metric = metrics(group)
                yield (
                    (
                        f"{metric['count']} 轮",
                        group[0].uses[path].name,
                        f"{metric['passed']} / {metric['rated']}" if metric["rated"] else "待确认",
                    ),
                    (path, group),
                )
        else:
            for r in self.records:
                if self.mode == RULES and (r["state"] != "已采用" or r["event"]):
                    continue
                yield (
                    (
                        r["kind"],
                        r["name"] + "  " + r["trigger"] if r["name"] else r["trigger"],
                        r["state"],
                    ),
                    r,
                )

    def render(self, *_):
        if self.unavailable:
            return
        self.update_scope()
        self.grid.setAccessibleName(self.mode)
        self.size_queue(self.density_toggle.isChecked())
        self.query.setPlaceholderText(
            {
                STATS: "按技能名或来源查找",
                TASKS: "在关联任务中查找" if self.origin else "查找摘要、技能或反馈",
                REVIEWS: "按技能、任务或复盘来源查找",
            }.get(self.mode, "查找技能、适用任务或内容")
        )
        for name, tab in self.tabs.items():
            tab.setChecked(name == self.mode)
        self.grid.setHorizontalHeaderLabels(
            {
                SUGGEST: ["建议", "适用任务或技能", "依据"],
                REVIEWS: ["类型", "技能或适用任务", "复盘时间"],
                TASKS: ["反馈", "脱敏摘要", "完成时间"],
                STATS: ["使用", "技能与来源", "通过 / 验收"],
                RULES: ["类型", "匹配条件", "状态"],
                HISTORY: ["改进", "任务或技能", "状态"],
            }[self.mode]
        )
        self.grid.setColumnWidth(2, 112 if self.mode in (TASKS, REVIEWS) else 92)
        query = self.query.text().strip().casefold()
        preferred = self.selection.get(self.mode)
        selected = 0
        self.entries = []
        self.grid.blockSignals(True)
        self.grid.setRowCount(0)
        for fields, value in self.items():
            if not self.matches(query, fields, value):
                continue
            i = len(self.entries)
            if self.identity(value) == preferred:
                selected = i
            self.entries.append(value)
            self.grid.insertRow(i)
            cell(self.grid, i, 0, fields[0], AMBER if self.mode == SUGGEST else TEAL)
            title = cell(self.grid, i, 1, fields[1])
            title.setToolTip(fields[1])
            if self.mode == STATS:
                path = Path(value[0])
                SourceName.describe(title, fields[1], path, self.window.home)
            cell(self.grid, i, 2, fields[2], MUTED)
        self.grid.blockSignals(False)
        self.grid.setVisible(bool(self.entries))
        first = not (self.entries or self.tasks or query) and self.mode == SUGGEST
        self.welcome.setVisible(first)
        self.split.setVisible(not first)
        self.density_toggle.setVisible(bool(self.entries))
        self.evidence_panel.setVisible(bool(self.entries) or self.mode == REVIEWS)
        self.totals.setVisible(not first)
        self.empty.setVisible(not self.entries and not first)
        if not self.entries and not first:
            self.show_empty(query)
        if self.entries:
            self.grid.setCurrentCell(selected, 0)
        else:
            self.select(-1)

    def show_empty(self, query):
        if self.mode == STATS and not self.tasks:
            title, hint = "尚未读取到任务", "点击「读取历史」，查看本项目的技能使用证据。"
        elif self.focus_paths is not None or self.focus_name:
            title, hint = "当前来源没有使用证据", "清空搜索框可查看其他技能。"
        elif self.mode == TASKS and self.feedback.currentIndex():
            title, hint = "没有符合条件的任务", "请调整搜索词或选择其他反馈。"
        elif query:
            title, hint = "没有匹配的记录", "换个关键词，或清除搜索查看当前范围内的记录。"
        else:
            title, hint = {
                SUGGEST: ("暂无待审建议", "可在「任务记录」标记验收结果，或从一轮工作中提炼经验。"),
                REVIEWS: ("还没有复盘", "可从「改进建议」或「技能表现」发起复盘。"),
                TASKS: ("当天没有任务记录", "尝试其他日期，或选择「全部日期」。")
                if self.day.currentData() and not self.origin
                else ("还没有任务记录", "点击「读取历史」开始。"),
                STATS: ("没有技能使用证据", "读取或执行过的技能会出现在这里，仅点名不会计入使用。"),
                RULES: (
                    "还没有项目经验",
                    "点击「新增经验」写下一条做法，再用「试匹配」检查适用范围。",
                ),
                HISTORY: ("暂无改进历史", "采纳、忽略与撤回记录会保存在本项目中。"),
            }[self.mode]
        self.empty.display(title, hint)

    def jump_to(self, part):
        self.details.jump(self.anchors[part])

    def select(self, i, *_):
        self.steps.sync()
        for jump in self.jumps:
            jump.hide()
        while self.controls.count():
            item = self.controls.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

        def action(text, fn, kind="primary"):
            self.controls.addWidget(button(text, fn, kind))

        self.selected = self.entries[i] if 0 <= i < len(self.entries) else None
        r = self.selected
        if r:
            self.selection[self.mode] = self.identity(r)
        if not r:
            if self.mode == REVIEWS:
                self.caption.setText("从一条建议开始")
                self.details.present(
                    [
                        ("1   选择材料", "从已有建议或技能表现挑选一组任务。发送前先检查内容。"),
                        (
                            "2   对照原文",
                            "核对引用任务、拟改段落和验收用例。关闭窗口后仍可回来查看。",
                        ),
                        (
                            "3   确认后跟踪",
                            "确认预览后才写入。在「改进历史」中记录用例结果、比较表现或撤回。",
                        ),
                    ]
                )
                action("查看改进建议", lambda: self.switch(SUGGEST))
                return
            self.caption.setText("如何积累经验")
            self.details.present(
                [
                    (
                        "1   阅读任务证据",
                        "只分析本项目已结束的任务。操作是否成功与用户是否验收分开记录。",
                    ),
                    ("2   审阅建议", "确认适用范围，选择保存提示或改进技能。"),
                    ("3   观察后续变化", "在相似任务中记录验收结果。证据不足时暂不判断趋势。"),
                ]
            )
            return
        if self.mode == REVIEWS:
            self.caption.setText(
                f"{r.proposal.name or r.proposal.kind}  ·  {r.origin}  ·  {when(r.at)}"
            )
            sections = review_inbox.present(self, r, action)
        elif self.mode == SUGGEST:
            self.caption.setText(r.kind + "  ·  等待审阅")
            sample = [t for t in self.tasks if t.key in r.tasks]
            sections = [
                ("适用场景", r.trigger),
                ("建议做法", r.advice),
                ("依据", r.reason),
                ("技能来源", r.path),
                (
                    f"关联任务 · {len(sample)} 轮" + ("，列出最近 3 轮" if len(sample) > 3 else ""),
                    evidence(sample[:3]),
                ),
            ]
            if r.key in self.analyzed:
                sections.insert(
                    0,
                    (
                        "已完成 Codex 复盘",
                        "点「查看复盘」核对引用的任务、建议改动和验收用例。",
                    ),
                )
            action("核对任务", lambda: self.show_tasks(r.tasks), "link")
            action("忽略", lambda: self.ignore(r), "quiet")
            action("审阅草案", lambda: self.edit(r), "quiet")
            if r.key in self.analyzed:
                action("查看复盘", lambda: self.show_review(r.key))
            else:
                action("发起复盘", lambda: self.edit(r, start=True))
        elif self.mode == TASKS:
            self.caption.setText("任务证据  ·  " + r.feedback)
            sections = list(task_sections(r))
            feedback = Choice()
            feedback.addItems(FEEDBACK)
            feedback.setCurrentText(r.feedback)
            feedback.setAccessibleName("任务验收结果")
            feedback.activated.connect(lambda i: self.rate(r, FEEDBACK[i]))
            self.controls.addWidget(feedback)
            if r.feedback != SKIP:
                action("验收备注", lambda: retrospective.annotate(self, r), "link")
                action("提炼经验", lambda: self.add_rule(r))
        elif self.mode == STATS:
            path, group = r
            self.caption.setText(group[0].uses[path].name)
            counts = Counter(
                e.kind for t in group for e in t.evidence if e.path == path and e.kind in STRONG
            )
            kinds = "  ·  ".join(f"{kind} {count} 轮" for kind, count in counts.items())
            sections = [
                ("使用证据", kinds),
                ("关联任务的整体表现", summary(metrics(group))),
                ("记录来源", path),
            ]
            note = ""
            action("核对任务", lambda: self.show_tasks(t.key for t in group), "link")
            if (
                path in self.available
                and self.available[path][0].casefold() != group[0].uses[path].name.casefold()
            ):
                note = "该位置现已安装其他技能，保留原技能的历史证据。"
            elif path in self.available and self.writable(path):
                proposal = Proposal(
                    IMPROVE,
                    group[0].title,
                    draft_text(group),
                    "人工发起",
                    [t.key for t in group],
                    self.available[path][0],
                    path,
                )
                action("优化技能", lambda: self.edit(proposal), "quiet")
                action("发起复盘", lambda: self.edit(proposal, start=True))
            elif path in self.available:
                note = "此来源只读或未同步。可只复盘任务、提炼本项目经验，无需发送该技能正文。"
                action(
                    "复盘为经验",
                    lambda: self.edit(
                        Proposal(
                            RULE,
                            group[0].title,
                            draft_text(group),
                            "人工提炼",
                            [t.key for t in group],
                        )
                    ),
                )
            else:
                note = "当前清单中未找到此来源，保留历史证据。"
            sections.extend(
                [
                    ("来源状态", note),
                    (
                        "统计说明",
                        "同一轮同一来源只计一次。多项技能可能同时参与，验收结果只代表整轮任务。",
                    ),
                    (
                        "关联任务" + (" · 最近 3 轮" if len(group) > 3 else ""),
                        evidence(group[:3], path),
                    ),
                ]
            )
        else:
            self.caption.setText(r["state"] + "  ·  " + when(r["at"]))
            sections = [
                (f"#{r['id']}  ·  适用场景", r["trigger"]),
                ("做法", r["advice"]),
                ("依据", r["reason"]),
                ("技能来源", r["path"]),
            ]
            if r.get("review_summary"):
                sections.append(("Codex 复盘依据", r["review_summary"]))
                if r.get("review_advice") and r["review_advice"] != r["advice"]:
                    sections.append(("Codex 原建议 · 采用前有编辑", r["review_advice"]))
                if r.get("replace_line"):
                    sections.append(("实际改动位置", f"SKILL.md 第 {r['replace_line']} 行起的段落"))
                review_inbox.verification(self, r, sections, action)
            if r["state"] == "已采用":
                if not r["event"]:
                    try:
                        configured = long_path(hook_target(self.store)).is_file()
                    except (LibraryError, OSError):
                        configured = False
                    status = (
                        "项目已有提示配置。请在「接入提示」核对是否已在 Codex 中启用和信任。"
                        if configured
                        else "当前仅保存在管理器。可用「试匹配」复制，接入并在 Codex 中信任后才会自动提供。"
                    )
                    if (
                        r["kind"] == ROUTE
                        and r.get("source_stamp")
                        and source_stamp(r["path"]) != r["source_stamp"]
                    ):
                        status = "推荐的技能文件已更换或移除，本版暂停提供这条提示。请核对来源后重新采用。"
                    sections.append(("下次如何使用", status))
                    hit = [t for t in self.tasks if r["id"] in t.hits and t.feedback != SKIP]
                    observed = f"已读取的任务中提供过 {len(hit)} 次提示。"
                    if r["kind"] == ROUTE:
                        count = sum(
                            r["path"] in t.uses
                            and t.uses[r["path"]].name.casefold() == r["name"].casefold()
                            for t in hit
                        )
                        observed += f"其中 {count} 轮观察到对应来源。"
                    sections.append(("实际提示", observed))
                created_sources = set()
                if r["kind"] == CREATE:
                    created_sources = {
                        path
                        for path, row in self.targets.items()
                        if row.key == key_for("local-draft", r["name"])
                        and path in self.available
                        and self.available[path][2] == row.pkg.digest
                    }
                    sections.append(
                        (
                            "分发位置",
                            "\n".join(sorted(created_sources))
                            or "当前没有核实到安装副本。可以在「我的技能」中选择分发位置。",
                        )
                    )
                    reference = (
                        "调整前统计同时出现测试、静态检查和构建的任务。"
                        if r.get("workflow") == "release-checks"
                        else "调整前统计摘要匹配的任务。"
                    )
                    sections.append(
                        ("跟踪范围", reference + "调整后只计当前分发位置有该技能使用证据的任务。")
                    )
                outcomes.present(self, r, created_sources, sections, action)
            if r["event"]:
                sections.append(("操作历史", f"文件操作记录  #{r['event']}"))
            keys = [t.key for t in self.tasks if t.key in r["tasks"] and t.feedback != SKIP]
            if keys:
                action("核对任务", lambda: self.show_tasks(keys), "link")
            if r["state"] != "已撤回":
                action(
                    "恢复建议" if r["state"] == "已忽略" else "撤回改进",
                    lambda: self.undo(r),
                    "quiet",
                )
        self.caption.setToolTip(self.caption.text())
        self.details.present(sections)
        if self.mode == REVIEWS:
            self.anchors = review_inbox.anchors(sections)
            for jump, heading in zip(self.jumps, self.anchors):
                jump.setVisible(bool(heading))

    def rate(self, task, value):
        try:
            self.store.rate(task.key, value)
        except Exception as exc:
            notice(self, "未更新任务反馈", exc)
        self.reload()

    def writable(self, path):
        return writable_source(self.targets.get(path))

    def add_rule(self, task=None):
        self.edit(
            Proposal(
                RULE,
                task.title if task else "",
                draft_text([task]) if task else "",
                "人工提炼",
                [task.key] if task else [],
            )
        )

    def show_review(self, key):
        self.selection[REVIEWS] = key
        self.switch(REVIEWS)

    def show_decision(self, identity):
        self.selection[HISTORY] = identity
        self.switch(HISTORY)

    def edit(self, p, *, start=False, retry=False, saved=None):
        self.last_review = ""
        editor = Editor(self, p)
        try:
            if saved:
                packet, result = saved
                review_log.verify(self.store, packet, result)
                editor.reviewed_packet = saved
                editor.fill(suggested(packet, result))
            if start and not editor.analyze(retry=retry):
                return
            if editor.exec():
                self.last_review = ""
                self.reload()
                self.switch(HISTORY)
        except Exception as exc:
            notice(self, "未打开草案", exc)
            self.reload()
        finally:
            editor.deleteLater()
            if self.last_review:
                self.show_review(self.last_review)
                self.last_review = ""

    def ignore(self, p):
        try:
            self.selection[HISTORY] = self.store.decide(p, "已忽略")
        except Exception as exc:
            notice(self, "未忽略这条建议", exc)
        self.reload()

    def apply(self, p, key, rid, saved=None):
        if self.window.project != self.project or not live_path(self.store.scope):
            raise LibraryError("项目已变化，请回到技能库重新选择项目")
        if saved:
            original, response = saved
            if (
                response["decision"] != "revise"
                or original.proposal.kind != p.kind
                or original.proposal.path != p.path
                or response["paragraph"] != p.replace_line
                or original.digest != p.base_digest
            ):
                raise LibraryError("目标或修改位置与复盘不符，请重新审阅。")
            p = replace(p, review_advice=response["advice"].strip())

        def guard():
            if self.window.project != self.project or not live_path(self.store.scope):
                raise LibraryError("预览后项目已变化，请重新选择项目。")
            if saved:
                review_log.verify(self.store, *saved)
            if p.kind == ROUTE:
                source = self.available.get(p.path)
                if not source or not source_stamp(p.path):
                    raise LibraryError("技能来源已失效，请重新选择。")
                actual = inspect(Path(p.path))
                if actual.name != p.name or actual.digest != source[2]:
                    raise LibraryError("推荐的技能内容已变化，请刷新后重选。")

        if saved or p.kind == ROUTE:
            guard()
        manual = not p.tasks or p.reason in ("人工提炼", "人工发起")
        key = saved[0].proposal.key if saved else p.key if manual else key
        if any(
            key in (r["proposal"], r.get("source_key")) and r["state"] != "已撤回"
            for r in self.store.history()
        ):
            raise LibraryError("相同改进已处理。可先在改进历史中撤回。")
        event = None
        if p.kind in (RULE, ROUTE):
            stamp = source_stamp(p.path) if p.kind == ROUTE else None
            if p.kind == ROUTE and (
                routable(self.window.snapshot, self.project).get(p.path) != p.name.casefold()
                or not stamp
            ):
                raise LibraryError("该来源当前未核实为已启用，请回到技能库刷新后重选")
            examples = [t for t in self.tasks if t.feedback != SKIP and score(p.trigger, t.title)]
            sample = "\n".join("· " + t.title[:70] for t in examples[:3])
            target = "\n推荐来源  " + p.path if p.path else ""
            if not confirm(
                self,
                "采用本项目提示？",
                f"{self.project}\n\n匹配条件  {p.trigger}{target}\n\n{p.advice}\n\n历史摘要试匹配  {len(examples)} 轮\n{sample}"
                "\n\n仅保存到本机。接入提示后，匹配的任务可能获得这段上下文。",
                "确认采用",
            ):
                return False
            if self.window.project != self.project or (
                p.kind == ROUTE
                and (
                    routable(self.window.snapshot, self.project).get(p.path) != p.name.casefold()
                    or source_stamp(p.path) != stamp
                )
            ):
                raise LibraryError("预览后项目或技能来源已变化，未保存提示。请重新核对。")
            guard()
        else:
            if not dialogs.perform(
                self, "improve", p, self.targets.get(p.path), [rid] if rid else [], guard=guard
            ):
                return False
            event = self.lib.last_event_id
        identity = None
        try:
            identity = self.store.decide(p, "已采用", event, key)
            self.selection[HISTORY] = identity
            self.message = (
                "已采用。可核对验收用例、跟踪同类任务或撤回改进。"
                if p.review_checks
                else "已采用，可在改进历史中验证效果或撤回。"
            )
        except Exception as exc:
            if not event:
                raise
            notice(
                self,
                "文件已写入，未能记录改进",
                f"请勿重复提交。可在「操作历史」核对或恢复第 {event} 号操作。\n{exc}",
            )
        if event:
            if identity is not None and self.lib.last_event_id == event:
                count = self.store.anchor_change(self.lib, identity)
                if count:
                    self.message = (
                        f"已核实 {count} 份副本。下次执行同类任务后读取历史，并标记验收结果。"
                    )
            self.window.refresh()
        return True

    def undo(self, r):
        try:
            if r["event"]:
                if not dialogs.perform(self, "restore", r["event"]):
                    return
                self.window.refresh()
            elif r["state"] == "已采用" and not confirm(
                self, "撤回这条项目提示？", "之后的任务不再匹配此提示，历史仍保留。", "撤回"
            ):
                return
            if not r["event"]:
                self.store.retire(r["id"])
            self.message = "已撤回，原操作和验收记录仍可查阅。"
            self.reload()
        except Exception as exc:
            notice(self, "未能撤回", exc)

    def try_prompt(self):
        panel = Panel(self, "试匹配项目经验", 610, 394)
        panel.box.addWidget(
            label("仅在本机试算，不发送任务。按匹配度最多提供 2 条已采用的提示。", "sub", True)
        )
        prompt = QLineEdit()
        prompt.setPlaceholderText("输入你准备交给 Codex 的任务")
        output = dialogs.text_area()
        rules = self.store.active_prompts()

        def render():
            value = context(rules, prompt.text())
            output.setPlainText(value or "暂无匹配提示")
            panel.action.setEnabled(bool(value))

        panel.box.addWidget(prompt)
        panel.box.addWidget(output, 1)
        panel.actions("复制匹配提示")
        prompt.textChanged.connect(render)
        render()
        if panel.exec():
            QApplication.clipboard().setText(output.toPlainText())

    def configure(self):
        try:
            from skill_manager.library.improvements import (
                HOOK_TIMEOUT_SECONDS,
                validate_hook_runtime,
            )

            config = hook_config(self.store)
            path = hook_target(self.store)
            target = long_path(path)
            exists = target.exists()
            data = (
                target.read_bytes()
                if exists and target.is_file() and target.stat().st_size <= 16384
                else b""
            )
            with_usage = hook_config(self.store, True)
            ours = data in (config.encode(), with_usage.encode())
            panel = Panel(self, "Codex 项目提示", 700, 495)
            panel.box.addWidget(
                label(
                    "仅当前项目。Codex 需要你审阅并信任 Hook。匹配时提供上下文并记下轮次和提示编号，可能增加原任务用量。不会另开模型会话或记录输入。",
                    "scope",
                    True,
                )
            )
            panel.box.addWidget(label(str(path), "muted", True))
            if ours:
                current = hook_config(self.store, data == with_usage.encode(), match_existing=False)
                if data != current.encode():
                    reason = (
                        f"旧版只等 2 秒，启动较慢时可能收不到提示。新版最多等 {HOOK_TIMEOUT_SECONDS} 秒。"
                        if HOOK_TIMEOUT_SECONDS != 2
                        else "原接入可能无法提供提示。"
                    )
                    panel.box.addWidget(
                        label(
                            f"这是旧版接入配置。{reason}请先移除当前接入，再重新创建并在 Codex 中审阅。",
                            "warn",
                            True,
                        )
                    )
                try:
                    validate_hook_runtime(self.store)
                except LibraryError as exc:
                    panel.box.addWidget(label(f"{exc}。可先移除接入。", "warn", True))
                try:
                    status = dialogs.run_busy(
                        panel,
                        "核对本机 Codex 的提示状态…",
                        lambda: hook_status(find_codex(), self.project, path),
                    )
                except Exception:
                    status = "未能核实接入状态，请在 Codex 的 Hooks 设置中确认。"
                panel.box.addWidget(label(status, "sub", True))
            usage = QCheckBox("同时异步累计 Codex 返回的 Token 数（每次请求会运行本地计数程序）")
            usage.setChecked(ours and data == with_usage.encode())
            usage.setEnabled(not ours)
            panel.box.addWidget(usage)
            if usage.isChecked() and self.store.recording_paused():
                panel.box.addWidget(
                    label("清除后计数已暂停。需要恢复时，请移除后重新接入。", "sub", True)
                )
            preview = dialogs.text_area(with_usage if usage.isChecked() else config)
            usage.toggled.connect(lambda on: preview.setPlainText(with_usage if on else config))
            panel.box.addWidget(preview, 1)
            if exists and not ours:
                panel.box.addWidget(
                    label("已有其他配置，不会覆盖。可复制上方内容后自行合并。", "warn", True)
                )
            else:
                panel.box.addWidget(
                    label(
                        "只移除内容完全一致的接入文件。"
                        if ours
                        else "会新建上述文件，含本机绝对路径，请勿提交到项目仓库。",
                        "sub",
                        True,
                    )
                )
            panel.actions("移除当前接入" if ours else "复制配置" if exists else "创建接入文件")
            if panel.exec():
                config = with_usage if usage.isChecked() else config
                if exists and not ours:
                    QApplication.clipboard().setText(config)
                else:
                    change_hook(self.store, config, remove=ours)
                    if usage.isChecked() and not ours:
                        self.store.resume_recording()
                    self.message = (
                        "已移除提示配置"
                        if ours
                        else "已创建配置。请在 Codex 中审阅 Hook 后再使用。"
                    )
                    self.reload()
        except Exception as exc:
            notice(self, "未更改提示配置", exc)
