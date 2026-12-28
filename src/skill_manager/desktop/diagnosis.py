"""One project, one diagnostic report. No automatic write actions."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QTextOption
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from skill_manager.library.diagnostics import (
    CONFLICT,
    DUPLICATE,
    INVALID,
    compare,
    render_delta,
    simulate,
)
from skill_manager.library.health import IMPACT, PRIORITIES, cases, priority, rationale
from skill_manager.library.packages import difference
from skill_manager.library.projects import Journal, verify
from skill_manager.library.validation import recheck, scan, verification_summary

from .codex import CodexProbe
from .dialogs import perform, text_area
from .insights import Findings
from .library_view import (
    RowSteps,
    SelectAll,
    SkillCell,
    SourceName,
    batch_bar,
    density_button,
    set_row_height,
)
from .profiles import Projects
from .review import second_opinion
from .widgets import (
    AMBER,
    MUTED,
    TEAL,
    Choice,
    EmptyMessage,
    Panel,
    Search,
    bind_row_check,
    button,
    cell,
    checked,
    icon,
    label,
    line,
    mark_visible,
    notice,
    run_busy,
    table,
)

OVERVIEW = "诊断概览"
IGNORED = "已忽略"
UNCERTAIN = "未核实"
CHANGES = "变更验证"
SIMULATION = "触发模拟"
FIXABLE = "可批量补齐"
COLORS = (AMBER, "#845421", "#41629b", MUTED)


def compare_sources(parent, report, issue):
    left, right = [report.units[k] for k in issue.ids]
    try:
        d = Panel(parent, "来源差异", 840, 620)
        d.box.addWidget(label(f"原始  {left.path}\n对照  {right.path}", "muted", True))
        d.box.addWidget(text_area(difference(left.source, right.source)), 1)
        d.box.addLayout(line(None, button("关闭", d.reject)))
        d.exec()
    except (OSError, ValueError) as exc:
        notice(parent, "无法比较", exc)


def repair_reference(parent, report, issue, candidates):
    project = getattr(parent, "project", None)
    target = report.units[issue.ids[0]]
    relative = issue.missing
    panel = Panel(parent, "补齐缺失引用", 790, 490)
    panel.box.addWidget(label(f"目标  {target.path / relative}", "muted", True))
    choose = Choice()
    choose.addItems([str(u.path) for u in candidates])
    panel.box.addLayout(line(label("来源"), choose))
    preview = text_area()

    def update(*_):
        from skill_manager.library.diagnostics import in_package

        try:
            file = in_package(candidates[choose.currentIndex()].source, relative)
            if not file or not file.is_file():
                raise ValueError("文件已变化")
            with file.open("rb") as f:
                preview.setPlainText(f.read(16384).decode("utf8", errors="replace"))
        except (ValueError, OSError) as exc:
            preview.setPlainText(str(exc))

    choose.currentIndexChanged.connect(update)
    update()
    panel.box.addWidget(preview, 1)
    panel.actions("继续检查", extra=label("仅预览前 16 KB。请确认来源可信，仅补齐该文件。", "sub"))
    if panel.exec():
        if project != getattr(parent, "project", None) or (
            isinstance(parent, Diagnosis) and not parent.can_act()
        ):
            return False
        try:
            if perform(parent, "repair", target, candidates[choose.currentIndex()], relative):
                return True
        except (ValueError, OSError) as exc:
            notice(parent, "无法补齐", exc)


class Diagnosis(Panel):
    def __init__(self, parent, report=None, *, profile=False, history_only=False):
        super().__init__(parent, "技能体检", 1130, 745)
        self.window = parent
        parent.verification_ready.connect(self.verification)
        self.lib = parent.lib
        self.project = parent.project
        self.snapshot = parent.snapshot
        self.ordinary = self.snapshot
        self.journal = Journal(self.lib.folder, self.project or self.lib.folder)
        self.probe = CodexProbe(self)
        self.probe.ready.connect(self.checked)
        self.finished.connect(lambda *_: self.probe.stop())
        self.mode = OVERVIEW
        self.rechecking = None
        self.awaiting = False
        self.busy = False
        self.report = None
        self.focused_issue = None
        self.visible_cases = []
        self.visible = []
        self.case = self.issue = None
        self.candidates = []
        self.tabs = {}
        self.summary = label("", "caption", True)
        self.scope = Choice()
        self.scope.setAccessibleName("技能体检范围")
        self.scope.addItems(["普通 Codex", "已保存的项目方案"])
        self.scope.setEnabled(bool(self.project))
        self.scope.currentIndexChanged.connect(self.refresh)
        self.reload = button("重新检查", self.refresh, "primary", "sync")
        self.export_button = button("导出报告", self.export, "", "download")
        self.box.removeWidget(self.headline)
        self.box.setSpacing(11)
        self.box.addLayout(line(self.headline, None, self.scope, self.export_button, self.reload))
        self.box.addWidget(self.summary)
        self.categories = (INVALID, CONFLICT, DUPLICATE)
        main_tabs = (OVERVIEW, FIXABLE, UNCERTAIN, IGNORED, CHANGES, SIMULATION)
        for title in (*main_tabs, *self.categories):
            b = button(
                title,
                lambda name=title: self.switch(
                    OVERVIEW if name in self.categories and name == self.mode else name
                ),
                "copies" if title in self.categories else "tab",
            )
            b.setCheckable(True)
            self.tabs[title] = b
        tab_line = line(*(self.tabs[t] for t in main_tabs), None)
        tab_line.setSpacing(3)
        self.box.addLayout(tab_line)
        self.pages = QStackedWidget()
        self.box.addWidget(self.pages, 1)
        self.problem_page()
        self.history_page()
        self.task_page()
        self.status = label("", "sub", True)
        self.status.setMinimumWidth(340)
        self.box.addLayout(
            line(
                self.status,
                None,
                button("CLI 启动方案", self.profiles, "", "platform"),
                button("返回技能库", self.reject),
            )
        )
        if report and report.project != (self.journal.project if self.project else None):
            report = None
        if profile and self.project:
            self.scope.setCurrentIndex(1)
        elif report is None and self.project and self.window.probe.waiting:
            self.refresh()
        elif report is None:
            self.inspect()
        elif history_only:
            self.report = report
            self.suppressed = self.journal.ignored()
            self.current = report.serialize()
            self.rebuild()
            self.status.setText(report.warning or "可选择历史记录并重新验证补齐的文件。")
        else:
            self.display(report)

    def page(self):
        page = QWidget()
        self.pages.addWidget(page)
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        return box

    def problem_page(self):
        box = self.page()
        self.filter = Search()
        self.filter.setPlaceholderText("搜索技能、文件或依据")
        self.filter.setAccessibleName("筛选当前体检事项")
        self.level = Choice()
        self.level.setAccessibleName("筛选体检优先级")
        self.level.addItems(["全部优先级", *PRIORITIES[:3]])
        self.filter.textChanged.connect(self.populate)
        self.level.currentIndexChanged.connect(self.populate)
        self.enabled_only = QCheckBox("仅已启用")
        self.enabled_only.toggled.connect(self.populate)
        self.filter_toggle = button("筛选", self.show_filters, "preview", "filter")
        self.filter_toggle.setCheckable(True)
        self.filter_toggle.setToolTip("按优先级和启用状态筛选    Ctrl+Shift+F")
        self.filter_toggle.setAccessibleName("展开或收起体检筛选")
        hotkey = QShortcut(QKeySequence("Ctrl+Shift+F"), self.filter)
        hotkey.setContext(Qt.ShortcutContext.WindowShortcut)
        hotkey.activated.connect(self.filter_toggle.click)
        self.filter.setMinimumWidth(116)
        self.filter.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        tools = line(self.filter, *(self.tabs[t] for t in self.categories), self.filter_toggle)
        tools.setSpacing(7)
        tools.setStretch(0, 1)
        box.addLayout(tools)
        self.filter_bar = QWidget()
        self.filter_bar.setObjectName("filterBar")
        self.clear_level = button("", lambda: self.level.setCurrentIndex(0), "chip")
        self.clear_active = button(
            "仅已启用   ×", lambda: self.enabled_only.setChecked(False), "chip"
        )
        self.clear_active.setAccessibleName("移除仅已启用筛选")
        self.fold_filters = button("收起筛选", self.filter_toggle.click, "quiet", "up")
        filters = line(
            self.level,
            self.enabled_only,
            self.clear_level,
            self.clear_active,
            None,
            self.fold_filters,
        )
        filters.setContentsMargins(0, 0, 0, 0)
        self.filter_bar.setLayout(filters)
        box.addWidget(self.filter_bar)
        self.filter_bar.hide()

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        left = QWidget()
        queue = QVBoxLayout(left)
        queue.setContentsMargins(0, 0, 0, 0)
        queue.setSpacing(6)
        self.position = label("", "sub")
        self.bulk_ignore = button("批量忽略", self.toggle_selected, "small")
        self.bulk_repair = button("批量补齐", self.repair_selected, "primary")
        self.bulk_repair.setStyleSheet("padding:4px 10px;")
        self.list = table(["", "优先级", "涉及技能", "问题", "处理方式"], [34, 99, 0, 0, 99], 48)
        self.list.setMinimumHeight(105)
        self.select_all = SelectAll(self.list)
        self.select_all.setToolTip("只勾选当前筛选结果，切换筛选会清空勾选")
        self.select_all.clicked.connect(self.select_visible)
        self.list.setMouseTracking(True)
        self.list.horizontalHeader().setSectionsClickable(False)
        self.list.setItemDelegateForColumn(0, SkillCell(self.list))
        self.filter.bind_results(self.list)
        self.compact = None
        self.density_toggle = density_button(self, self.window, self.size_queue)
        tools.addWidget(self.density_toggle)
        self.list.setAccessibleName("技能体检事项，按空格勾选当前行")
        bind_row_check(self.list)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.currentCellChanged.connect(self.detail)
        self.list.itemChanged.connect(self.selection)
        queue.addWidget(self.list, 1)
        self.batch = batch_bar(self.position, None, self.bulk_ignore, self.bulk_repair)
        self.batch.hide()
        queue.addWidget(self.batch)
        self.empty = EmptyMessage("pulse", "当前范围没有事项", "切换上方分类，或调整筛选条件。")
        self.empty.hide()
        queue.addWidget(self.empty, 1)
        self.split.addWidget(left)

        right = QFrame()
        right.setObjectName("evidence")
        detail = QVBoxLayout(right)
        detail.setContentsMargins(13, 11, 13, 12)
        detail.setSpacing(6)
        self.case_title = label("", "heading")
        self.case_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.steps = RowSteps(self.list, "项检查")
        title_row = line(self.case_title, self.steps)
        title_row.setStretch(0, 1)
        detail.addLayout(title_row)
        self.pair = Choice()
        self.pair.setAccessibleName("切换本项的诊断证据和来源")
        self.pair.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pair.currentIndexChanged.connect(self.explain)
        detail.addWidget(self.pair)
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setOpenExternalLinks(False)
        self.details.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.details.setStyleSheet("QTextBrowser{background:transparent;border:0;padding:2px;}")
        self.details.setMinimumHeight(65)
        detail.addWidget(self.details, 1)
        self.diff = button("比较来源", self.compare_sources, "primary")
        self.repair = button("预览补齐", self.repair_reference, "primary")
        self.ignore = button("忽略此项", self.toggle, "small")
        self.opinion = button("Codex 复核", self.opine, "link")
        self.opinion.setToolTip("只复核当前证据。你可编辑并确认发送的内容，可能消耗账户额度。")
        detail.addLayout(line(self.opinion, None, self.ignore, self.diff, self.repair))
        self.split.addWidget(right)
        self.split.setHandleWidth(14)
        self.split.handle(1).setToolTip("拖动调整证据栏宽度")
        box.addWidget(self.split, 1)

    def show_filters(self):
        self.filter_visibility()
        if self.filter_toggle.isChecked():
            target = self.level if self.level.isVisible() else self.enabled_only
            target.setFocus(Qt.FocusReason.ShortcutFocusReason)
        else:
            self.filter_toggle.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def filter_visibility(self):
        expanded = self.filter_toggle.isChecked()
        has_level = self.mode not in (UNCERTAIN, IGNORED)
        priority_active = has_level and self.level.currentIndex() > 0
        enabled = self.enabled_only.isChecked()
        self.level.setVisible(expanded and has_level)
        self.enabled_only.setVisible(expanded)
        self.clear_level.setVisible(not expanded and priority_active)
        self.clear_level.setText(self.level.currentText() + "   ×")
        self.clear_level.setAccessibleName("移除优先级筛选 " + self.level.currentText())
        self.clear_active.setVisible(not expanded and enabled)
        self.fold_filters.setVisible(expanded)
        count = int(priority_active) + int(enabled)
        self.filter_toggle.setText(f"筛选  {count}" if count else "筛选")
        self.filter_toggle.setIcon(icon("filter", TEAL if expanded or count else MUTED))
        self.filter_bar.setVisible(bool(expanded or count))

    def size_queue(self, dense):
        height = (46 if dense else 56) if self.compact else (38 if dense else 48)
        set_row_height(self.list, height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 930
        if self.compact != compact:
            self.compact = compact
            self.list.setColumnHidden(3, compact)
            self.list.setColumnHidden(4, compact)
            self.list.horizontalHeaderItem(2).setText("技能与问题" if compact else "涉及技能")
            self.size_queue(self.density_toggle.isChecked())
            self.list.blockSignals(True)
            for i in range(self.list.rowCount()):
                name = self.list.item(i, 2)
                name.setText(
                    name.toolTip() + ("\n" + self.list.item(i, 3).text() if compact else "")
                )
            self.list.blockSignals(False)
            if hasattr(self, "visible_cases"):
                self.selection()
            self.split.setSizes([370, 314] if compact else [670, 394])
        self.box.setSpacing(6 if self.height() < 700 else 11)
        if self.list.currentItem():
            QTimer.singleShot(
                0,
                self,
                lambda: (
                    self.list.scrollToItem(self.list.currentItem())
                    if self.list.currentItem()
                    else None
                ),
            )

    def history_page(self):
        box = self.page()
        self.history = table(
            ["检查时间", "操作", "来源", "提示", "新增", "不再检出"], [175, 0, 61, 61, 61, 85], 38
        )
        self.history.currentCellChanged.connect(self.history_detail)
        self.history.setMaximumHeight(174)
        self.history.setMinimumHeight(78)
        box.addWidget(self.history)
        self.verdict = label("", "scope", True)
        self.repeat = button("重新验证这批", self.repeat_verification, "small")
        self.repeat.setToolTip("重新读取本批目标和项目清单，保留原记录，不修改技能文件。")
        self.history_export = button("导出所选记录", self.export_record, "small")
        row = line(self.verdict, self.repeat, self.history_export)
        row.setStretch(0, 1)
        box.addLayout(row)
        self.delta = text_area()
        box.addWidget(self.delta, 1)
        links = line(
            label("按范围保留最近 50 次检查。提示按原始证据计数，含已忽略项。", "sub", True),
            button("操作历史", lambda: self.window.navigate("操作历史"), "link", "history"),
            button("返回检查结果", self.reset_results),
        )
        links.setStretch(0, 1)
        box.addLayout(links)

    def task_page(self):
        box = self.page()
        self.task = Search()
        self.task.setAccessibleName("用于模拟技能匹配的任务")
        self.task.setPlaceholderText("输入一个真实任务，例如 生成风电预测日报")
        self.task.returnPressed.connect(self.match)
        self.active = QCheckBox("仅已启用")
        self.active.setChecked(True)
        self.active.clicked.connect(self.match)
        box.addLayout(
            line(self.task, self.active, button("模拟匹配", self.match, "primary", "search"))
        )
        self.ranking = table(
            ["匹配线索", "技能与来源", "启用状态", "共同词"], [102, 0, 100, 200], 54
        )
        self.ranking.setAccessibleName("按匹配线索排序的技能和来源")
        self.ranking.setItemDelegateForColumn(1, SourceName(self.ranking))
        self.task.bind_results(self.ranking)
        self.task.textChanged.connect(self.reset_matches)
        self.ranking.currentCellChanged.connect(self.explain_match)
        box.addWidget(self.ranking, 1)
        self.no_matches = EmptyMessage("search")
        box.addWidget(self.no_matches, 1)
        self.explanation = text_area()
        self.explanation.setMaximumHeight(126)
        box.addWidget(self.explanation)
        box.addWidget(
            label(
                "按任务与名称、触发描述的本地词频相似度排序。数值仅供比较，不代表调用概率或真实选择。",
                "sub",
                True,
            )
        )

    def current_panel(self):
        return self.project == self.window.project and (self.isWindow() or self.window.tool is self)

    def can_act(self):
        return (
            self.current_panel()
            and not self.busy
            and not self.awaiting
            and self.report is not None
            and self.pages.currentIndex() == 0
        )

    def set_busy(self, value):
        self.busy = value
        ready = not value and self.report is not None
        self.scope.setEnabled(bool(self.project) and not value and not self.awaiting)
        self.reload.setEnabled(not value and not self.awaiting)
        self.export_button.setEnabled(ready)
        self.pages.setEnabled(ready)
        for name, tab in self.tabs.items():
            tab.setEnabled(ready and (not self.awaiting or name == CHANGES))

    def failed(self, error):
        """A failed refresh must not leave the previous scope's actions available."""
        self.report = self.rechecking = self.focused_issue = None
        self.visible = []
        self.visible_cases = []
        self.list.blockSignals(True)
        self.list.setRowCount(0)
        self.list.blockSignals(False)
        self.empty.hide()
        self.list.show()
        self.pages.setCurrentIndex(0)
        self.detail(-1)
        self.selection()
        self.set_busy(False)
        self.summary.setText("本次体检未完成，未写入检查记录。")
        self.details.setPlainText(str(error))
        self.status.setText(f"体检失败，请重新检查。{str(error)[:120]}")
        self.status.setToolTip(str(error))

    def refresh(self, *_):
        if self.busy or self.awaiting or not self.current_panel():
            return
        self.focused_issue = self.issue.identity if self.issue else None
        self.set_busy(True)
        if self.project:
            self.checking_rules = False
            self.status.setText("正在重新读取当前项目的 Codex 清单…")
            self.probe.request(self.project)
        else:
            self.inspect()

    def checked(self, snapshot):
        if not self.busy or not self.current_panel():
            return
        try:
            self.handle_snapshot(snapshot)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            self.failed(exc)

    def handle_snapshot(self, snapshot):
        snapshot = snapshot.for_project(self.project)
        fallback = ""
        if not self.checking_rules:
            self.ordinary = snapshot
            self.window.use_project(self.project, snapshot)
            if self.scope.currentIndex():
                self.rules, self.exclusive = Journal(self.lib.folder, self.project).plan()
                if (self.rules or self.exclusive) and not snapshot.warning:
                    self.checking_rules = True
                    self.probe.request(self.project, self.rules)
                    return
                fallback = snapshot.warning or "当前项目没有已保存的规则，已返回普通 Codex。"
                self.scope.blockSignals(True)
                self.scope.setCurrentIndex(0)
                self.scope.blockSignals(False)
        else:
            current = Journal(self.lib.folder, self.project).plan()
            mismatches = verify(self.ordinary, snapshot, self.rules, self.exclusive)
            if current != (self.rules, self.exclusive):
                mismatches.append("核对期间启动方案已变化，请重新检查。")
            if mismatches:
                notice(self, "方案未通过核对，返回普通 Codex", "\n".join(mismatches[:6]))
                self.scope.blockSignals(True)
                self.scope.setCurrentIndex(0)
                self.scope.blockSignals(False)
                snapshot = self.ordinary
            else:
                self.window.profile_snapshot = snapshot
                self.window.render_preserving_selection()
        self.journal = Journal(
            self.lib.folder, self.project, profile=bool(self.scope.currentIndex())
        )
        self.snapshot = snapshot
        self.inspect()
        if fallback and self.report:
            self.status.setText(fallback)

    def inspect(self):
        snapshot = self.snapshot
        try:
            report = run_busy(
                self,
                "正在核对文件、依赖和触发条件…",
                lambda: scan(self.lib, snapshot, self.project),
            )
            if self.current_panel():
                self.display(report)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            self.failed(exc)

    def display(self, report):
        self.report = report
        self.suppressed = self.journal.ignored()
        if self.rechecking:
            self.current = recheck(*self.rechecking, report)
            self.rechecking = None
            self.journal.record(self.current)
        else:
            self.current = report.serialize()
            previous = self.journal.history(limit=1)
            if previous:
                self.current["delta"] = compare(previous[0][1], self.current)
            self.journal.record(self.current)
        self.publish_findings()
        self.set_busy(False)
        self.status.setToolTip("")
        self.status.setText(
            report.warning or f"当前按「{self.scope.currentText()}」核对。未执行技能脚本。"
        )
        self.switch(self.mode)
        if self.focused_issue:
            for row, case in enumerate(self.visible_cases):
                for index, item in enumerate(case.issues):
                    if item.identity == self.focused_issue:
                        self.list.setCurrentCell(row, 1)
                        self.pair.setCurrentIndex(index)
            self.focused_issue = None

    def verification(self, project, report, record, pending):
        if (
            not self.current_panel()
            or project != self.project
            or self.scope.currentIndex()
            or report.project != (self.journal.project if project else None)
            or record.get("project") != (str(report.project) if report.project else None)
        ):
            return
        self.awaiting = pending
        self.report = report
        self.snapshot = self.ordinary = self.window.snapshot
        self.current = record
        self.suppressed = self.journal.ignored()
        self.rebuild()
        self.switch(CHANGES)
        for index, (_, current) in enumerate(self.records):
            if current == record:
                self.history.setCurrentCell(index, 0)
                break
        self.set_busy(False)
        self.status.setText(record.get("warning") or "已复查文件和项目清单。未执行技能脚本。")

    def publish_findings(self):
        self.rebuild()
        if self.window.project == self.project and not self.scope.currentIndex():
            self.window.generation += 1
            self.window.receive_findings(
                self.window.generation, Findings(self.report, self.suppressed), ""
            )

    def rebuild(self):
        self.queue = cases(self.report, self.suppressed)
        self.hidden_queue = cases(self.report, self.suppressed, suppressed=True)
        self.list.blockSignals(True)
        self.list.setRowCount(0)
        self.list.blockSignals(False)
        self.visible = []
        self.visible_cases = []
        self.issue = self.case = None
        self.candidates = []

    def reset_results(self):
        self.filter.clear()
        self.enabled_only.setChecked(False)
        self.level.setCurrentIndex(0)
        self.switch(OVERVIEW)

    def switch(self, mode):
        if self.awaiting and mode != CHANGES:
            return
        if mode == FIXABLE and self.scope.currentIndex():
            mode = OVERVIEW
        self.mode = mode
        if not self.report:
            return
        counts = Counter(
            UNCERTAIN if c.primary.level == UNCERTAIN else c.primary.category for c in self.queue
        )
        counts[OVERVIEW] = sum(counts.values()) - counts[UNCERTAIN]
        counts[IGNORED] = len(self.hidden_queue)
        counts[FIXABLE] = sum(c.batchable for c in self.queue)
        levels = Counter(priority(self.report, c.primary) for c in self.queue)
        name = self.project.name if self.project else "本地技能库"
        affected = {
            self.report.units[k].name.casefold()
            for c in self.queue
            if c.primary.level != UNCERTAIN
            for k in c.ids
        }
        self.summary.setText(
            f"{name[:18]}   ·   {len(self.report.units)} 份来源   ·   涉及 {len(affected)} 个技能"
            f"      优先处理 {levels[0]}      需要核对 {levels[1]}      可优化 {levels[2]}"
        )
        self.summary.setToolTip(
            f"{self.project or self.lib.folder}\n按处理事项统计，未核实与已忽略项单列。"
        )
        for name, b in self.tabs.items():
            b.setChecked(name == mode or name == OVERVIEW and mode in self.categories)
            if name in self.categories:
                b.setVisible(mode == OVERVIEW or mode in self.categories)
            if name == FIXABLE:
                b.setVisible(not self.scope.currentIndex())
            text = "检查结果" if name == OVERVIEW else name
            b.setText(text if name in (CHANGES, SIMULATION) else f"{text}  {counts[name]}")
        if mode == CHANGES:
            self.pages.setCurrentIndex(1)
            self.load_history()
        elif mode == SIMULATION:
            self.pages.setCurrentIndex(2)
            self.match()
        else:
            self.pages.setCurrentIndex(0)
            self.populate()

    def action_name(self, case):
        if self.mode == IGNORED:
            return "恢复提示"
        if case.primary.missing:
            if self.scope.currentIndex():
                return "切回普通范围"
            if case.batchable:
                return "可批量补齐"
            if case.candidates:
                return "单项预览"
        if len(case.primary.ids) == 2 and not any(
            self.report.units[k].listing for k in case.primary.ids
        ):
            return "比较来源"
        return "人工核对"

    def populate(self, *_):
        if self.report is None or self.mode in (CHANGES, SIMULATION):
            return
        self.filter_visibility()
        self.visible_cases = []
        self.visible = []
        term = self.filter.text().strip().casefold()
        self.list.blockSignals(True)
        self.list.setRowCount(0)
        for case in self.hidden_queue if self.mode == IGNORED else self.queue:
            item = case.primary
            if self.mode != IGNORED and ((item.level == UNCERTAIN) != (self.mode == UNCERTAIN)):
                continue
            if self.mode == FIXABLE and not case.batchable:
                continue
            if self.mode not in (OVERVIEW, FIXABLE, IGNORED, UNCERTAIN, item.category):
                continue
            rank = priority(self.report, item)
            if self.mode not in (UNCERTAIN, IGNORED) and self.level.currentIndex() not in (
                0,
                rank + 1,
            ):
                continue
            if self.enabled_only.isChecked() and not any(
                self.report.units[k].active for k in case.ids
            ):
                continue
            if term and not case.matches(term):
                continue
            i = len(self.visible)
            self.visible.append(item)
            self.visible_cases.append(case)
            self.list.insertRow(i)
            cell(self.list, i, 0, "", check=False).setToolTip("勾选此项，包含本项的全部证据")
            badge = cell(self.list, i, 1, PRIORITIES[rank], COLORS[rank])
            badge.setIcon(icon("alert" if rank < 2 else "info", COLORS[rank]))
            badge.setToolTip(f"{item.level} · {rationale(self.report, item)}")
            name = case.names + (
                f"  ·  {len(case.ids)} 份" if len(case.ids) > 1 and " / " not in case.names else ""
            )
            title = "缺少 " + item.missing if item.missing else item.title
            cell(self.list, i, 2, name + ("\n" + title if self.compact else "")).setToolTip(name)
            cell(self.list, i, 3, title).setToolTip(f"{title}\n{item.evidence}")
            action = self.action_name(case)
            cell(self.list, i, 4, action, TEAL if action == "可批量补齐" else MUTED).setToolTip(
                case.blocked or action
            )
        self.list.blockSignals(False)
        self.empty.setVisible(not self.visible)
        self.list.setVisible(bool(self.visible))
        self.selection()
        if self.visible:
            self.list.setCurrentCell(0, 1)
        else:
            self.detail(-1)

    def detail(self, index, *_):
        self.case = self.visible_cases[index] if 0 <= index < len(self.visible_cases) else None
        self.steps.sync()
        title = self.case.names if self.case else "检查说明"
        self.case_title.setText(title)
        self.case_title.setToolTip(title)
        self.pair.blockSignals(True)
        self.pair.clear()
        if self.case and len(self.case.issues) > 1:
            for n, i in enumerate(self.case.issues, 1):
                self.pair.addItem(f"证据 {n} / {len(self.case.issues)}   ·   {i.title}")
                self.pair.setItemData(
                    n - 1,
                    "\n".join(str(self.report.units[k].path) for k in i.ids),
                    Qt.ItemDataRole.ToolTipRole,
                )
        self.pair.blockSignals(False)
        self.pair.setVisible(self.pair.count() > 1)
        self.explain(0)

    def explain(self, index):
        case = self.case
        self.issue = item = case.issues[index] if case and index >= 0 else None
        self.ignore.setText(
            "恢复提示"
            if self.mode == IGNORED
            else "忽略整项"
            if case and len(case.issues) > 1
            else "忽略此项"
        )
        self.ignore.setVisible(bool(item))
        self.diff.setVisible(
            bool(
                item
                and len(item.ids) == 2
                and not any(self.report.units[k].listing for k in item.ids)
            )
        )
        self.opinion.setVisible(bool(item and item.ids))
        self.candidates = case.candidates if case else []
        self.repair.setVisible(
            bool(self.candidates) and not self.scope.currentIndex() and self.mode != IGNORED
        )
        if not item:
            if (
                self.filter.text()
                or self.enabled_only.isChecked()
                or (self.level.currentIndex() and self.mode not in (IGNORED, UNCERTAIN))
            ):
                message = "没有符合当前筛选条件的事项。请调整关键词或筛选条件。"
            elif self.mode == FIXABLE:
                message = "没有可批量补齐的引用。多来源、脚本及特殊文件需要单独核对。"
            elif self.mode == IGNORED:
                message = "当前范围内没有仍然匹配的忽略记录。"
            else:
                message = "这个范围内没有待查看的事项。"
            self.details.setPlainText(message)
            return
        rank = priority(self.report, case.primary)
        lines = []
        for k in item.ids:
            u = self.report.units[k]
            lines.append(
                f"<b>{escape(u.name)}</b>　{escape(u.version or '未标版本')}　{escape(u.state)}　"
                f"{u.code[:10] or '仅清单'}<br><span style='color:#566a7e'>{escape(str(u.path))}</span>"
            )
        advice = item.advice
        if item.missing:
            if self.scope.currentIndex():
                advice = "当前只检查已保存的方案。如需补齐，请切回普通 Codex。"
            elif case.blocked:
                advice = case.blocked + (
                    " 核实链接，或从可信副本恢复。" if not case.candidates else ""
                )
            else:
                advice = "主文件一致，找到唯一匹配副本。先预览文件，或勾选后批量补齐。"
        if self.mode == IGNORED:
            advice = "已忽略这项提示。恢复提示后可继续处理。"
        evidence = escape(item.evidence).replace("\n", "<br>")
        impact = IMPACT.get(item.rule, item.advice)
        self.details.setHtml(
            "<style>p { margin-top: 10px; margin-bottom: 0; line-height: 127%; }</style>"
            f"<b style='font-size:17px'>{escape(item.title)}</b>"
            f"<p style='color:{COLORS[rank]}'><b>{PRIORITIES[rank]}</b> · {item.category} · {item.level}</p>"
            f"<p><b>排序依据　</b>{rationale(self.report, case.primary)}</p>"
            f"<p><b>可能影响　</b>{escape(impact)}</p>"
            f"<p><b>检查证据　</b>{evidence}</p>"
            f"<p><b style='color:{TEAL}'>下一步　</b>{escape(advice)}</p>"
            "<p style='margin-top:17px'><b>涉及来源</b></p>"
            + "<p>"
            + "</p><p>".join(lines)
            + "</p>"
        )
        self.details.verticalScrollBar().setValue(0)

    def select_visible(self, on):
        mark_visible(self.list, on)
        self.selection()

    def selected(self):
        return [self.visible_cases[i] for i in checked(self.list)]

    def selection(self, *_):
        selected = self.selected()
        count = len(selected)
        total = len(self.visible_cases)
        can_repair = sum(c.batchable for c in selected)
        self.select_all.setEnabled(bool(total))
        self.select_all.sync(count, total)
        self.batch.setVisible(bool(count))
        text = f"已选 {count} / {total} 项" if count else f"共 {total} 项"
        writable = self.mode not in (IGNORED, UNCERTAIN) and not self.scope.currentIndex()
        if count and can_repair < count and writable:
            text += f"   ·   {count - can_repair} 项需单独处理"
        self.position.setToolTip(text)
        if self.compact:
            text = f"已选 {count} 项" + (
                f" · {count - can_repair} 项单独处理" if count > can_repair and writable else ""
            )
        self.position.setText(text)
        self.bulk_ignore.setEnabled(bool(count))
        self.bulk_ignore.setText("批量恢复提示" if self.mode == IGNORED else "批量忽略")
        self.bulk_repair.setVisible(writable)
        self.bulk_repair.setEnabled(count > 0 and can_repair == count)
        self.bulk_repair.setToolTip("只处理可批量补齐的文件。可切换到「可批量补齐」后全选。")
        self.bulk_repair.setText(
            f"预览补齐 {count} 项" if count and count == can_repair else "批量补齐"
        )

    def toggle(self):
        if self.case:
            self.disposition([self.case])

    def toggle_selected(self):
        self.disposition(self.selected(), bulk=True)

    def disposition(self, selected, bulk=False):
        if not selected or not self.can_act():
            return
        signatures = {i.signature for c in selected for i in c.issues}
        ignore = self.mode != IGNORED
        action = "忽略" if ignore else "恢复"
        if bulk or len(signatures) > 1:
            preview = Panel(self, f"{action} {len(selected)} 项提示", 650, 430)
            preview.box.addWidget(
                label(
                    f"{self.scope.currentText()}   ·   共 {len(signatures)} 条证据。仅更改当前范围的提示，不改文件和启用状态。",
                    "muted",
                    True,
                )
            )
            preview.box.addWidget(
                text_area(
                    "\n\n".join(
                        f"{c.names}   ·   {c.primary.title}   ·   {len(c.issues)} 条证据\n"
                        + "\n".join(i.evidence for i in c.issues)
                        for c in selected
                    )
                ),
                1,
            )
            preview.actions(f"确认{action}", extra=label("内容或状态变化后会重新提示。", "sub"))
            if not preview.exec() or not self.can_act():
                return
        self.journal.ignore_many(signatures, ignore)
        self.suppressed = self.journal.ignored()
        self.publish_findings()
        self.switch(self.mode)
        self.status.setText(
            f"已{action} {len(selected)} 项提示，共 {len(signatures)} 条证据。技能文件未修改。"
        )

    def compare_sources(self):
        compare_sources(self, self.report, self.issue)

    def repair_reference(self):
        if (
            not self.can_act()
            or self.scope.currentIndex()
            or self.mode == IGNORED
            or not self.candidates
        ):
            return
        if repair_reference(self, self.report, self.issue, self.candidates):
            self.window.refresh()

    def repair_selected(self):
        selected = self.selected()
        if (
            not self.can_act()
            or not selected
            or self.scope.currentIndex()
            or self.mode == IGNORED
            or not all(c.batchable for c in selected)
        ):
            return
        requests = [
            (self.report.units[c.ids[0]], c.candidates[0], c.primary.missing) for c in selected
        ]
        try:
            if perform(self, "repair_many", requests):
                self.window.refresh()
        except (ValueError, OSError) as exc:
            notice(self, "未完成批量补齐", exc)

    def opine(self):
        second_opinion(self, self.report, self.issue)

    def profiles(self):
        if self.window.tool is self:
            term = ""
            if getattr(self, "issue", None) and self.issue.ids and self.pages.currentIndex() == 0:
                term = self.report.units[self.issue.ids[0]].name
            self.window.projects(term)
            return
        if self.project:
            d = Projects(self.window)
            if getattr(self, "issue", None) and self.issue.ids and self.pages.currentIndex() == 0:
                d.query.setText(self.report.units[self.issue.ids[0]].name)
            d.exec()
            if self.project != self.window.project:
                self.accept()
            elif d.saved and self.scope.currentIndex() != int(bool(d.original)):
                self.scope.setCurrentIndex(int(bool(d.original)))
            else:
                self.refresh()
        else:
            self.window.projects()
            self.accept()

    def load_history(self):
        self.records = self.journal.history(limit=50)
        self.history.blockSignals(True)
        self.history.setRowCount(0)
        for i, (stamp, report) in enumerate(self.records):
            self.history.insertRow(i)
            delta = report.get("delta", {})
            for col, value in enumerate(
                [
                    stamp.replace("T", " "),
                    report["label"],
                    len(report["units"]),
                    len(report["issues"]),
                    len(delta.get("新增问题", [])),
                    len(delta.get("不再检出", [])),
                ]
            ):
                cell(self.history, i, col, value)
        self.history.blockSignals(False)
        self.history.setMaximumHeight(min(174, 42 + 38 * max(1, len(self.records))))
        self.history_export.setEnabled(bool(self.records))
        if self.records:
            self.history.setCurrentCell(0, 0)
        else:
            self.repeat.hide()
            self.verdict.setText("当前范围尚无检查记录。")
            self.delta.clear()

    def history_detail(self, i, *_):
        if i < 0:
            return
        report = self.records[i][1]
        checks = report.get("verification", [])
        caution = any(v["result"] != "已修复" for v in checks) or report.get("new_warnings")
        self.verdict.setObjectName("warn" if caution else "scope")
        self.verdict.style().unpolish(self.verdict)
        self.verdict.style().polish(self.verdict)
        self.repeat.setVisible(bool(checks) and not self.scope.currentIndex())
        self.repeat.setEnabled(not self.awaiting)
        delta = report.get("delta", {})
        self.verdict.setText(
            verification_summary(report)
            if checks
            else f"新增 {len(delta.get('新增问题', []))} 条   ·   不再检出 {len(delta.get('不再检出', []))} 条"
        )
        notes = []
        if report.get("verified_against"):
            notes.append("对照记录  " + report["verified_against"].replace("T", " "))
        if checks:
            notes.append(
                report.get("warning") or "已回读项目清单。文件修复与项目启用状态分别验证。"
            )
            for v in sorted(checks, key=lambda item: item["result"] == "已修复"):
                state = "待回读" if "待 Codex 回读" in report.get("warning", "") else v["state"]
                notes.append(
                    f"【{v['result']}】 {v['name']}   ·   {v['file']}   ·   {state}\n"
                    f"{v['reason']}\n目标  {v['target']}\n来源  {v['source']}"
                )
        else:
            notes.extend([report["label"], report.get("warning", "")])
        if report.get("unexpected") and any(report["unexpected"].values()):
            notes.extend(["实际结果与变更前预览的差异", render_delta(report["unexpected"])])
        notes.append(render_delta(delta) if delta else "首次检查，已建立对比基线。")
        notes.extend(report.get("changes", []))
        self.delta.setPlainText("\n\n".join(n for n in notes if n))
        self.delta.verticalScrollBar().setValue(0)

    def repeat_verification(self):
        row = self.history.currentRow()
        if (
            row < 0
            or self.busy
            or self.awaiting
            or self.scope.currentIndex()
            or not self.current_panel()
        ):
            return
        if self.records[row][1].get("verification"):
            self.rechecking = self.records[row]
            self.refresh()

    def export_record(self):
        row = self.history.currentRow()
        if row >= 0:
            stamp, record = self.records[row]
            self.save_report(dict(record, checked_at=stamp), historical=True)

    def reset_matches(self):
        self.hits = []
        self.ranking.setRowCount(0)
        self.ranking.hide()
        self.explanation.clear()
        self.explanation.hide()
        self.no_matches.show()
        self.no_matches.display(
            "模拟技能匹配", "输入任务，按回车查看可能匹配的技能和触发词。模拟只在本机运行。"
        )

    def match(self, *_):
        self.reset_matches()
        if not self.task.text().strip() or not self.report:
            return
        self.hits = simulate(self.report, self.task.text(), self.active.isChecked())
        for i, (score, u, words) in enumerate(self.hits):
            self.ranking.insertRow(i)
            cell(self.ranking, i, 0, f"{score:.0%}", TEAL)
            name = cell(self.ranking, i, 1, u.name)
            SourceName.describe(name, u.name, u.path, self.window.home)
            cell(self.ranking, i, 2, u.state, MUTED)
            cell(self.ranking, i, 3, " · ".join(words), MUTED)
        if self.hits:
            self.no_matches.hide()
            self.ranking.show()
            self.explanation.show()
            self.ranking.setCurrentCell(0, 0)
        else:
            self.no_matches.display("未发现共同词", "试试技能描述中的关键词，或查看未启用的来源。")

    def explain_match(self, i, *_):
        if i >= 0 and i < len(self.hits):
            u = self.hits[i][1]
            self.explanation.setPlainText(f"{u.name}   ·   {u.path}\n\n{u.description}")

    def export(self):
        annotated = [
            dict(
                name=c.names,
                priority=PRIORITIES[priority(self.report, c.primary)],
                reason=rationale(self.report, c.primary),
                impact=IMPACT.get(c.primary.rule, c.primary.advice),
                evidence_ids=[i.identity for i in c.issues],
                ignored=c.primary.signature in self.suppressed,
                batchable=c.batchable
                and not self.scope.currentIndex()
                and c.primary.signature not in self.suppressed,
                restriction=c.blocked,
            )
            for c in self.queue + self.hidden_queue
        ]
        self.save_report(dict(self.current, cases=annotated, ignored=sorted(self.suppressed)))

    def save_report(self, record, *, historical=False):
        path = QFileDialog.getSaveFileName(
            self,
            "导出本地体检记录",
            "skill-verification.json" if historical else "skill-report.json",
            "JSON (*.json)",
        )[0]
        if path:
            report = dict(
                record,
                project=str(self.project or ""),
                scope=self.scope.currentText(),
            )
            try:
                target = Path(path)
                if target.suffix.lower() != ".json":
                    raise ValueError("请选择 .json 文件")
                target.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                self.status.setText("报告已导出到 " + str(target))
            except (OSError, ValueError) as exc:
                notice(self, "导出失败", exc)
