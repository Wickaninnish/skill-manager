"""Pick an independent set of Codex CLI overrides for each project."""

from __future__ import annotations

import os
import sqlite3
import subprocess
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFileDialog, QSizePolicy

from skill_manager.library.availability import Snapshot
from skill_manager.library.paths import long_path
from skill_manager.library.projects import Journal, overrides, verify

from .codex import CodexProbe
from .library_view import (
    SelectAll,
    SkillCell,
    SourceName,
    batch_bar,
    density_button,
    set_row_height,
)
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
    confirm,
    label,
    line,
    notice,
    table,
)


class ProjectChoice(Choice):
    """Keep both ends of long project paths and skill names visible."""

    def initStyleOption(self, option):
        super().initStyleOption(option)
        option.currentText = self.fontMetrics().elidedText(
            option.currentText, Qt.TextElideMode.ElideMiddle, max(1, self.width() - 48)
        )


def launch_cli(binary: Path, project: Path, rules):
    args = [str(binary), "--cd", str(project), *overrides(rules)]
    if os.name == "nt":
        subprocess.Popen(args, cwd=project, creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        raise OSError("当前仅支持从 Windows 打开交互式 Codex CLI")


class Projects(Panel):
    def __init__(self, parent, *, draft=None, only_name=""):
        super().__init__(parent, "Codex CLI 启动方案", 1000, 710)
        self.window = parent
        self.project = parent.project
        self.base = Snapshot()
        self.saved = False
        self.draft = draft
        self.only_name = only_name.casefold()
        self.exact_name = ""
        self.paths = []
        self.probe = CodexProbe(self)
        self.probe.ready.connect(self.result)
        self.finished.connect(lambda *_: self.probe.stop())
        self.path = ProjectChoice()
        self.path.setAccessibleName("选择已保存的项目")
        self.path.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.path.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.path.activated.connect(self.open_saved)
        self.switch = button("选择项目", self.browse, "", "folder")
        self.box.removeWidget(self.headline)
        self.count = label("0", "count")
        self.box.addLayout(line(self.headline, self.count, None, self.path, self.switch))
        self.path.setMinimumWidth(225)
        self.explainer = label(
            "仅影响从这里启动的独立 CLI。「继承」沿用普通 Codex 设置，桌面端和已有会话保持不变。",
            "caption",
            True,
        )
        self.box.addWidget(self.explainer)
        self.goal_label = label("只用这份", "good")
        self.goals = ProjectChoice()
        self.goals.setAccessibleName("要求仅启用一份的技能")
        self.goals.currentTextChanged.connect(self.describe_goal)
        self.goals.setMinimumWidth(175)
        self.goals.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.goals.setSizeAdjustPolicy(
            Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.goals.activated.connect(self.focus_goal)
        self.release = button("改为手动设置", self.release_goal, "link")
        self.release.setToolTip("取消此技能的唯一启用要求，保留当前各行设置。核对并保存后生效。")
        self.goal_info = label("", "sub")
        self.box.addLayout(line(self.goal_label, self.goals, self.goal_info, self.release))
        self.query = Search()
        self.query.setAccessibleName("筛选方案中的技能、目录或版本")
        self.query.setPlaceholderText("查找技能、目录或版本")
        self.query.textChanged.connect(self.filter_changed)
        self.only = button("只看已指定", self.filter_changed, "tab")
        self.only.setCheckable(True)
        self.bulk = [
            button(name, lambda index=i: self.batch(index), "small")
            for i, name in enumerate(["继承", "启用", "停用"])
        ]
        self.tools = line(self.only, self.query)
        self.tools.setStretch(1, 1)
        self.box.addLayout(self.tools)
        self.grid = table(
            ["", "技能与来源", "普通 Codex", "启动设置", "方案核对"], [32, 0, 104, 113, 98], 58
        )
        self.grid.setObjectName("planQueue")
        self.grid.setMouseTracking(True)
        self.grid.horizontalHeader().setSectionsClickable(False)
        self.grid.setItemDelegateForColumn(0, SkillCell(self.grid))
        self.grid.setItemDelegateForColumn(1, SourceName(self.grid))
        self.select = SelectAll(self.grid)
        self.select.setAccessibleName("勾选可见来源")
        self.select.clicked.connect(self.select_visible)
        self.density_toggle = density_button(
            self, parent, lambda dense: set_row_height(self.grid, 46 if dense else 58)
        )
        self.tools.addWidget(self.density_toggle)
        self.query.bind_results(self.grid)
        self.grid.itemChanged.connect(self.selection)
        self.grid.setAccessibleName("项目技能来源，按空格勾选当前行")
        bind_row_check(self.grid)
        self.box.addWidget(self.grid, 1)
        self.empty = EmptyMessage("terminal", "正在读取本机 Codex 的技能清单…")
        self.box.addWidget(self.empty, 1)
        self.grid.hide()
        self.batch_label = label("", "good")
        cancel = button("取消", self.uncheck, "link")
        self.batch_bar = batch_bar(self.batch_label, cancel, None, *self.bulk)
        self.box.addWidget(self.batch_bar)
        self.selection()
        self.status = label("", "sub", True)
        self.verify_report = button("查看方案诊断", self.open_report, "link", "pulse")
        status_line = line(self.status, self.verify_report)
        status_line.setStretch(0, 1)
        self.box.addLayout(status_line)
        self.rollback = button("载入上一版", self.previous, "", "history")
        self.check = button("核对方案", lambda: self.run("verify"))
        self.save = button("核对并保存", lambda: self.run("save"))
        self.start = button("按方案启动 CLI", lambda: self.run("start"), "primary")
        self.box.addLayout(
            line(
                self.rollback,
                None,
                button("返回技能库", self.reject, "quiet"),
                self.check,
                self.save,
                self.start,
            )
        )
        self.busy = False
        self.load(self.project)

    def open_report(self):
        if not self.dirty and self.window.tool is self and not self.busy:
            self.window.diagnostics(self.query.text(), profile=True)

    @property
    def dirty(self):
        return self.pending != self.original or self.exclusive != self.original_exclusive

    def focus_goal(self, *_):
        name = self.goals.currentText()
        if name not in self.exclusive:
            return
        self.only.setChecked(False)
        self.exact_name = name.casefold()
        self.query.setText(name)
        self.search()
        path = self.exclusive[name]
        if path in self.paths:
            self.grid.setCurrentCell(self.paths.index(path), 1)

    def describe_goal(self, name):
        self.goals.setToolTip(f"{name}\n{self.exclusive.get(name, '')}" if name else "")

    def release_goal(self):
        name = self.goals.currentText()
        if name in self.exclusive:
            del self.exclusive[name]
            self.populate()
            self.status.setText(f"已取消 {name} 的唯一启用要求，保留表中设置。尚未保存。")

    def show_goals(self):
        selected = self.goals.currentText()
        self.goals.clear()
        self.goals.addItems(sorted(self.exclusive))
        self.goals.setCurrentText(selected)
        for i in range(self.goals.count()):
            name = self.goals.itemText(i)
            self.goals.setItemData(
                i, f"{name}\n{self.exclusive[name]}", Qt.ItemDataRole.ToolTipRole
            )
        for widget in (self.goal_label, self.goals, self.release, self.goal_info):
            widget.setVisible(bool(self.exclusive))
        self.goal_info.setText("核对时必须仅启用所选来源")

    def update_actions(self):
        self.verify_report.setVisible(
            self.window.tool is self
            and not self.busy
            and not self.invalid_draft
            and self.window.project == self.project
            and bool(self.original or self.original_exclusive)
            and not self.dirty
        )
        primary = self.save if self.dirty else self.start
        for action in (self.start, self.save):
            action.setObjectName("primary" if action == primary else "")
            action.style().unpolish(action)
            action.style().polish(action)

    def browse(self):
        if self.busy:
            return
        path = QFileDialog.getExistingDirectory(self, "选择 Codex 工作目录", str(self.project))
        if path and self.can_discard():
            self.load(Path(path).resolve())

    def can_discard(self):
        return not self.dirty or confirm(
            self, "有未保存的项目规则", "继续将放弃本次编辑。返回后可先核对并保存。", "放弃编辑"
        )

    def reject(self):
        if self.can_discard():
            super().reject()

    def open_saved(self, index):
        if index > 0 and not self.busy:
            project = self.path.itemData(index)
            if not long_path(project).is_dir():
                self.path.setCurrentIndex(0)
                notice(self, "项目不可用，已保留当前方案", str(project))
                return
            if self.can_discard():
                self.load(project)
            else:
                self.path.setCurrentIndex(0)

    def load(self, project):
        self.saved = False
        self.exact_name = ""
        self.invalid_draft = False
        if project != self.project:
            self.draft = None
        self.project = project
        self.journal = Journal(self.window.lib.folder, project)
        self.grid.hide()
        self.empty.show()
        self.empty.display("正在读取本机 Codex 的技能清单…", "")
        self.path.clear()
        self.path.addItem(str(project), project)
        self.path.setToolTip(str(project))
        for other in self.journal.projects():
            if other != project:
                self.path.addItem(str(other), other)
        for i in range(self.path.count()):
            self.path.setItemData(i, self.path.itemText(i), Qt.ItemDataRole.ToolTipRole)
        self.original, self.original_exclusive = self.journal.plan()
        self.pending = dict(self.original)
        self.exclusive = dict(self.original_exclusive)
        self.show_goals()
        self.base = Snapshot()
        self.grid.setRowCount(0)
        self.query.clear()
        self.only.setChecked(False)
        self.run("load")

    def set_busy(self, value):
        self.busy = value
        self.update_actions()
        for b in [
            self.path,
            self.goals,
            self.release,
            self.switch,
            self.select,
            self.grid,
            self.check,
            self.save,
            self.start,
            self.rollback,
        ]:
            b.setEnabled(not value)
        self.selection()
        self.rollback.setEnabled(not value and bool(self.journal.history("rules", 1)))

    def run(self, mode):
        if self.busy:
            return
        if mode != "load" and self.window.project != self.project:
            self.status.setText("项目已切换，请重新打开启动方案。")
            return
        if not long_path(self.project).is_dir():
            self.base = Snapshot(warning="项目不可用，请重新选择工作目录", project=self.project)
            self.populate()
            notice(self, "项目不可用", str(self.project))
            return
        self.mode = mode
        self.request_origin = self.window.project
        if mode != "load" and self.invalid_draft:
            self.status.setText("草稿未应用。请返回技能库刷新后重选。")
            return
        self.status.setToolTip("")
        self.set_busy(True)
        self.status.setText("正在从 Codex 读取项目技能…")
        self.stage = "base"
        self.probe.request(self.project)

    def result(self, snapshot):
        if not self.busy or (not self.isWindow() and self.window.tool is not self):
            return
        if self.request_origin != self.window.project:
            self.set_busy(False)
            self.status.setText("项目已切换，本次核对已停止。请重新打开启动方案。")
            return
        snapshot = snapshot.for_project(self.project)
        self.set_busy(False)
        if self.stage == "base":
            self.base = snapshot
            if snapshot.warning and self.project == self.window.project:
                self.window.use_project(self.project, snapshot)
            if self.mode == "load" and self.project != self.window.project:
                self.window.use_project(self.project, snapshot)
            if self.mode == "load" and self.draft:
                draft, self.draft = self.draft, None
                if (
                    snapshot.warning
                    or not draft.keys() <= snapshot.entries.keys()
                    or not self.only_name
                    or snapshot.named(self.only_name) != draft.keys()
                    or sum(draft.values()) != 1
                    or snapshot.entries.keys() - snapshot.names.keys()
                ):
                    self.invalid_draft = True
                    self.populate()
                    for action in (self.save, self.check, self.start):
                        action.setEnabled(False)
                    self.status.setText(
                        "清单未核实或同名来源已变化，未应用草稿。请返回技能库刷新后重选。"
                    )
                    return
                self.pending.update(draft)
                self.exclusive[self.only_name] = next(p for p in draft if draft[p])
                self.populate()
                self.goals.setCurrentText(self.only_name)
                self.focus_goal()
                if self.dirty:
                    self.status.setText(
                        f"草稿未保存   ·   计划仅启用 1 份，停用其余 {len(draft) - 1} 份。请核对路径和版本。"
                    )
                else:
                    self.status.setText("已保存的方案与选择一致。可核对后启动。")
                return
            self.populate()
            if snapshot.warning or self.mode == "load":
                return
            try:
                overrides(self.pending)
            except ValueError as exc:
                self.status.setText(str(exc))
                return
            self.stage = "compare"
            self.set_busy(True)
            self.status.setText("正在逐路径核对指定来源和继承状态…")
            self.probe.request(self.project, self.pending)
            return
        errors = verify(self.base, snapshot, self.pending, self.exclusive)
        if self.journal.plan() != (self.original, self.original_exclusive):
            errors.append("启动方案已在其他窗口更改，请重新打开。")
        failed_rows = []
        with QSignalBlocker(self.grid):
            for i, p in enumerate(self.paths):
                state = snapshot.status(p) if p in snapshot.entries else "未核实"
                expected = self.pending.get(p, self.base.entries.get(p))
                mismatch = p not in self.base.entries or snapshot.entries.get(p) != expected
                if not snapshot.warning and mismatch:
                    failed_rows.append(i)
                    reason = (
                        "清单缺少此来源"
                        if p not in snapshot.entries or p not in self.base.entries
                        else "启用状态与预期不符"
                    )
                    cell(self.grid, i, 4, state, AMBER).setToolTip(f"{reason}\n{p}")
                else:
                    cell(self.grid, i, 4, state, TEAL if state == "已启用" else MUTED)
        if errors:
            if self.project == self.window.project:
                self.window.use_project(self.project, self.base)
            self.only.setChecked(False)
            self.query.clear()
            self.search()
            if failed_rows:
                self.grid.setCurrentCell(failed_rows[0], 1)
            self.status.setText("未保存或启动。" + "  ·  ".join(errors[:2]))
            self.status.setToolTip("\n".join(errors))
            return
        if self.mode in ("save", "start"):
            try:
                self.journal.save_rules(
                    self.pending, self.original, self.exclusive, self.original_exclusive
                )
                self.original = dict(self.pending)
                self.original_exclusive = dict(self.exclusive)
                self.saved = True
                self.rollback.setEnabled(True)
                self.window.use_project(
                    self.project, self.base, snapshot if self.pending or self.exclusive else None
                )
                self.update_actions()
            except (OSError, ValueError, sqlite3.Error) as exc:
                self.status.setText("保存或回读未完成，请重新核对。")
                notice(self, "项目方案", str(exc))
                return
            if self.mode == "start":
                try:
                    launch_cli(self.probe.binary, self.project, self.pending)
                except (OSError, ValueError) as exc:
                    self.status.setText("方案已保存，CLI 启动失败。请检查可执行文件与项目路径。")
                    self.status.setToolTip(str(exc))
                    notice(self, "方案已保存，CLI 启动失败", str(exc))
                    return
        elif not self.dirty and (self.pending or self.exclusive):
            self.window.use_project(self.project, self.base, snapshot)
        if len(self.exclusive) == 1:
            goal = self.goals.fontMetrics().elidedText(
                next(iter(self.exclusive)), Qt.TextElideMode.ElideMiddle, 144
            )
            result = f"{goal} 仅启用所选来源"
        elif self.exclusive:
            result = f"{len(self.exclusive)} 个技能均仅启用所选来源"
        else:
            result = "逐项设置与清单一致"
        self.status.setToolTip("")
        self.status.setText(
            {
                "verify": "核对通过，尚未保存" if self.dirty else "核对通过",
                "save": "已保存",
                "start": "已保存，已打开独立 Codex CLI",
            }[self.mode]
            + f"   ·   {result}   ·   方案共启用 {sum(snapshot.entries.values())} 份"
        )

    def populate(self):
        self.show_goals()
        index = self.grid.currentRow()
        current = self.paths[index] if 0 <= index < len(self.paths) else None
        self.sources = {p: s for s in self.window.sources.values() for p in s.locations.values()}
        self.paths = sorted(
            self.base.entries.keys() | self.pending.keys(),
            key=lambda p: (p.name.casefold(), str(p)),
        )
        self.grid.blockSignals(True)
        self.grid.setRowCount(0)
        self.grid.setRowCount(len(self.paths))
        for i, p in enumerate(self.paths):
            source = self.sources.get(p)
            title = self.base.names.get(p, source.row.pkg.name if source else p.name)
            version = source.version_at(p) if source else ""
            if version == "未标版本":
                version = ""
            if p in self.exclusive.values():
                version = (version + "    选定来源").strip()
            elif not source or source.row.observed:
                version = (version + "    未登记").strip()
            cell(self.grid, i, 0, "", check=False)
            item = cell(self.grid, i, 1, f"{title}  {version}  {p}")
            path = SourceName.describe(item, title, p, self.window.home, version)
            item.setToolTip(str(p / "SKILL.md"))
            state = self.base.status(p) if p in self.base.entries or self.base.warning else "未发现"
            cell(
                self.grid,
                i,
                2,
                state,
                TEAL if state == "已启用" else AMBER if state == "未发现" else MUTED,
            )
            choice = Choice()
            choice.addItems(["继承", "启用", "停用"])
            choice.setProperty("rule", "inherit")
            choice.currentIndexChanged.connect(lambda idx, c=choice: self.style_rule(c, idx))
            choice.setCurrentIndex(0 if p not in self.pending else 1 if self.pending[p] else 2)
            choice.currentIndexChanged.connect(lambda idx, path=p: self.change(path, idx))
            choice.setAccessibleName(title + " · " + path)
            self.grid.setCellWidget(i, 3, choice)
            cell(self.grid, i, 4, "待核对", MUTED)
        self.grid.blockSignals(False)
        if current in self.paths:
            self.grid.setCurrentCell(self.paths.index(current), 1)
        self.search()
        self.message()

    def message(self):
        self.update_actions()
        self.status.setText(
            self.base.warning
            or (
                ("有未保存的修改   ·   " if self.dirty else "")
                + f"共 {len(self.base.entries)} 份    ·    指定启用 {sum(self.pending.values())} 份    ·    指定停用 {len(self.pending) - sum(self.pending.values())} 份    ·    启动前自动核对并保存"
            )
        )

    def previous(self):
        self.pending, self.exclusive = self.journal.plan(1)
        self.populate()
        self.status.setText("已载入上一版。核对并保存后，下次从这里启动时生效。")

    @staticmethod
    def style_rule(combo, index):
        combo.setProperty("rule", ("inherit", "on", "off")[index])
        combo.style().unpolish(combo)
        combo.style().polish(combo)

    def change(self, path, index):
        if index:
            self.pending[path] = index == 1
        else:
            self.pending.pop(path, None)
        self.clear_verification()

    def clear_verification(self):
        with QSignalBlocker(self.grid):
            for i in range(self.grid.rowCount()):
                item = self.grid.item(i, 4)
                item.setText("待核对")
                item.setForeground(QColor(MUTED))
        self.search()
        self.message()

    def filter_changed(self, *_):
        if self.query.text().strip().casefold() != self.exact_name:
            self.exact_name = ""
        with QSignalBlocker(self.grid):
            for i in range(self.grid.rowCount()):
                self.grid.item(i, 0).setCheckState(Qt.CheckState.Unchecked)
        self.search()

    def search(self, *_):
        term = self.query.text().strip().casefold()
        first = None
        for i in range(self.grid.rowCount()):
            row = self.grid.item(i, 1)
            match = (
                self.exact_name == row.data(Qt.ItemDataRole.UserRole)[0].casefold()
                if self.exact_name
                else term in row.text().casefold()
            )
            visible = match and (not self.only.isChecked() or self.paths[i] in self.pending)
            self.grid.setRowHidden(i, not visible)
            if visible and first is None:
                first = i
        if first is not None and (
            self.grid.currentRow() < 0 or self.grid.isRowHidden(self.grid.currentRow())
        ):
            self.grid.setCurrentCell(first, 1)

        self.selection()

    def selection(self, *_):
        count = len(checked(self.grid))
        visible = sum(not self.grid.isRowHidden(i) for i in range(self.grid.rowCount()))
        self.select.sync(count, visible)
        self.count.setText(str(visible))
        self.count.setToolTip(f"当前显示 {visible} 份来源，共 {self.grid.rowCount()} 份")
        self.batch_label.setText(f"已选 {count} 份来源")
        self.batch_bar.setVisible(bool(count))
        self.density_toggle.setEnabled(bool(visible))
        for btn in self.bulk:
            btn.setVisible(count > 0)
            btn.setEnabled(not getattr(self, "busy", False))
        self.grid.setVisible(bool(visible))
        self.empty.setVisible(not visible)
        if not visible:
            self.empty.display(
                "未能读取清单" if self.base.warning else "没有符合条件的技能",
                self.base.warning
                or (
                    "此项目还没有单独指定的技能。取消「只看已指定」可查看所有来源。"
                    if self.only.isChecked() and not self.query.text()
                    else "请调整搜索内容或选择其他项目。"
                ),
            )

    def uncheck(self):
        from .widgets import mark_visible

        mark_visible(self.grid, False)
        self.selection()

    def select_visible(self):
        if self.busy:
            return
        from .widgets import mark_visible

        mark_visible(
            self.grid,
            len(checked(self.grid))
            < sum(not self.grid.isRowHidden(i) for i in range(self.grid.rowCount())),
        )

        self.selection()

    def batch(self, index):
        if self.busy:
            return
        indices = checked(self.grid)
        if not indices:
            self.status.setText("请勾选要批量设置的来源。")
            return
        for i in indices:
            combo = self.grid.cellWidget(i, 3)
            with QSignalBlocker(combo):
                combo.setCurrentIndex(index)
            self.style_rule(combo, index)
            if index:
                self.pending[self.paths[i]] = index == 1
            else:
                self.pending.pop(self.paths[i], None)
        self.clear_verification()
