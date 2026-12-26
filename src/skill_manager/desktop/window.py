"""Skill Manager's independent desktop library."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QMenu,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from skill_manager import __version__
from skill_manager.library.availability import (
    Snapshot,
    Source,
    group_rows,
    personal,
    status_summary,
)
from skill_manager.library.manager import Library, Row
from skill_manager.library.packages import plugin_path

from .codex import CodexProbe
from .dialogs import (
    Details,
    Distribution,
    History,
    ImportPanel,
    Platforms,
    Updates,
    Versions,
    choose_category,
    writable,
)
from .widgets import (
    AMBER,
    INK,
    MUTED,
    TEAL,
    button,
    cell,
    checked,
    confirm,
    divider,
    icon,
    label,
    line,
    mark_visible,
    notice,
    run_busy,
    table,
)


class SkillName(QStyledItemDelegate):
    """Two-line name and package glyph. Paint only visible cells."""

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        painter.setClipRect(rect)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor("#e9f6f4"))
        painter.setPen(QColor("#ebeff3"))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        pkg = index.data(Qt.ItemDataRole.UserRole)
        if not pkg:
            painter.restore()
            return
        color, bg = [
            ("#14776b", "#e0f3ef"),
            ("#3268af", "#e8f0fc"),
            ("#8363aa", "#f2edfc"),
            ("#aa681f", "#fcf1e2"),
            ("#536c81", "#e8eff4"),
        ][sum(pkg.name.encode()) % 5]
        tile = QRect(rect.left() + 4, rect.center().y() - 17, 35, 35)
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(tile, 9, 9)
        icon("box", color).paint(painter, tile.adjusted(7, 7, -7, -7))
        painter.setFont(QFont(option.font))
        area = rect.adjusted(50, 0, -10, 0)
        for value, dy, size, weight, fg in (
            (pkg.name, -11, 14, 600, INK),
            (pkg.description or "暂无说明", 11, 12, 400, MUTED),
        ):
            font = QFont(option.font)
            font.setPixelSize(size)
            font.setWeight(QFont.Weight(weight))
            painter.setFont(font)
            painter.setPen(QColor(fg))
            text = painter.fontMetrics().elidedText(
                value, Qt.TextElideMode.ElideRight, max(0, area.width())
            )
            painter.drawText(area.translated(0, dy), Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()


class Window(QMainWindow):
    def __init__(self, lib: Library, home: Path, tray: bool = True, *, project: Path | None = None):
        super().__init__()
        self.lib = lib
        self.home = home
        self.rows = []
        self.filtered = []
        self.offers = {}
        self.view = "我的技能"
        self.category = None
        self.project = project
        self.snapshot = Snapshot()
        self.probe = CodexProbe(self)
        self.probe.ready.connect(self.runtime_ready)
        QApplication.instance().aboutToQuit.connect(self.probe.stop)
        self.tray = None
        self.setWindowTitle(f"Skill Manager · 技能库  {__version__}")
        self.setWindowIcon(icon("logo"))
        self.setMinimumSize(940, 590)
        self.resize(1240, 785)
        main = QWidget()
        main.setObjectName("main")
        self.setCentralWidget(main)
        outer = QHBoxLayout(main)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        side = QFrame()
        side.setObjectName("nav")
        side.setFixedWidth(206)
        outer.addWidget(side)
        nav = QVBoxLayout(side)
        nav.setContentsMargins(15, 24, 15, 18)
        nav.setSpacing(3)
        mark = label("")
        mark.setPixmap(icon("logo").pixmap(30, 30))
        nav.addLayout(line(mark, label("Skill Manager", "brand"), None))
        nav.addSpacing(15)
        self.tabs = {}
        for name, symbol in [
            ("我的技能", "library"),
            ("已启用", "check"),
            ("插件缓存", "archive"),
            ("全部技能", "layers"),
            ("我的收藏", "star"),
            ("可用更新", "download"),
            ("待同步", "sync"),
            ("发现技能", "compass"),
            ("操作历史", "history"),
        ]:
            if name == "我的收藏":
                nav.addWidget(divider())
            b = button("  " + name, partial(self.navigate, name), "side", symbol)
            self.tabs[name] = (b, symbol)
            nav.addWidget(b)
        self.tabs["我的技能"][0].setToolTip("个人目录与本地仓库，隐藏内置技能和插件缓存")
        self.tabs["已启用"][0].setToolTip("当前项目的 Codex 清单中已启用的来源")
        self.tabs["插件缓存"][0].setToolTip("查看未加载、未核实的插件文件和历史备份")
        nav.addSpacing(5)
        nav.addWidget(divider())
        nav.addLayout(
            line(label("  我的分类", "sub"), None, button("", self.new_category, "quiet", "plus"))
        )
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        cat = QWidget()
        cat.setStyleSheet("QWidget#folders {background:#f3f6f9;}")
        cat.setObjectName("folders")
        self.catbox = QVBoxLayout(cat)
        self.catbox.setContentsMargins(0, 0, 0, 0)
        self.catbox.setSpacing(3)
        area.setWidget(cat)
        nav.addWidget(area, 1)
        nav.addWidget(divider())
        self.project_button = button("  选择项目", self.choose_project, "side", "folder")
        nav.addWidget(self.project_button)
        nav.addWidget(button("  平台目录", self.platforms, "side", "platform"))
        self.footer = label("", "sub", True)
        self.footer.setMargin(7)
        self.footer.setToolTip(str(self.lib.folder))
        nav.addWidget(self.footer)

        content = QWidget()
        outer.addWidget(content, 1)
        box = QVBoxLayout(content)
        box.setContentsMargins(26, 24, 26, 15)
        box.setSpacing(15)
        self.heading = label(self.view, "title")
        self.number = label("0", "badge")
        self.copies = button("", self.render, "copies", "layers")
        self.copies.setCheckable(True)
        self.copies.setToolTip("只看筛选范围内有多份来源的技能，再点一次返回")
        self.cat_edit = button("", self.edit_category, "quiet", "edit")
        self.cat_delete = button("", self.delete_category, "quiet", "trash")
        self.cat_edit.setToolTip("重命名分类")
        self.cat_delete.setToolTip("删除分类，保留技能")
        box.addLayout(
            line(
                self.heading,
                self.number,
                self.copies,
                self.cat_edit,
                self.cat_delete,
                None,
                button("刷新", self.refresh, "", "sync"),
                button("检查更新", self.check, "", "download"),
                button("安装技能", self.install, "primary", "plus"),
            )
        )
        self.search = QLineEdit()
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索技能、版本、来源或标签    Ctrl + K")
        self.root = QComboBox()
        self.root.setMinimumWidth(132)
        self.root.setMaximumWidth(195)
        self.origin = QComboBox()
        self.origin.addItems(["全部来源", "仓库", "原地", "只读"])
        self.state_filter = QComboBox()
        self.state_filter.setToolTip(
            "启用状态按左下角的 Codex 项目核对。\n"
            "仅缓存 · 在插件目录中，当前项目的清单未列出\n"
            "历史缓存 · 插件备份或已被更高版本替代\n"
            "未核实 · 其他平台或查询不完整"
        )
        self.state_filter.addItems(
            ["全部状态", "已启用", "已停用", "未加载", "仅缓存", "历史缓存", "未核实", "仅仓库"]
        )
        box.addLayout(line(self.search, self.root, self.origin, self.state_filter))
        self.all = QCheckBox("全选")
        self.all.clicked.connect(self.select_all)
        self.summary = label("", "sub")
        self.batch_cat = button("分类", self.batch_category, "", "folder")
        self.batch_sync = button("同步", self.sync, "", "sync")
        self.batch_remove = button("卸载", self.uninstall, "", "trash")
        self.batch_update = button("查看更新", self.update_selected, "primary")
        box.addLayout(
            line(
                self.all,
                self.summary,
                None,
                self.batch_update,
                self.batch_cat,
                self.batch_sync,
                self.batch_remove,
            )
        )
        self.grid = table([], [], 67)
        self.grid.setMouseTracking(True)
        self.grid.setItemDelegateForColumn(2, SkillName(self.grid))
        self.grid.cellDoubleClicked.connect(
            lambda i, j: self.details(self.filtered[i]) if j > 1 else None
        )
        self.grid.itemChanged.connect(self.selection)
        self.grid.currentCellChanged.connect(self.selection)
        self.grid.setAccessibleName("技能清单")
        box.addWidget(self.grid, 1)
        self.empty = QFrame()
        empty = QVBoxLayout(self.empty)
        empty.addStretch()
        pic = label("")
        pic.setPixmap(icon("logo").pixmap(56, 56))
        empty.addLayout(line(None, pic, None))
        self.empty_name = label("", "heading")
        self.empty_hint = label("", "muted")
        empty.addSpacing(9)
        empty.addLayout(line(None, self.empty_name, None))
        empty.addLayout(line(None, self.empty_hint, None))
        empty.addSpacing(9)
        self.start = button("添加平台目录", self.platforms, "", "platform")
        self.find = button("发现技能", lambda: self.install(True), "primary", "compass")
        self.clear = button("查看全部技能", lambda: self.navigate("全部技能"))
        empty.addLayout(line(None, self.start, self.find, self.clear, None))
        empty.addStretch()
        box.addWidget(self.empty, 1)
        self.status = label("", "sub")
        self.status.setMinimumWidth(0)
        self.issues = button("扫描提示", self.view_errors, "link")
        box.addLayout(line(self.status, None, self.issues))
        self.search.textChanged.connect(self.render)
        self.root.currentIndexChanged.connect(self.render)
        self.origin.currentIndexChanged.connect(self.render)
        self.state_filter.currentIndexChanged.connect(self.render)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.search.setFocus)
        QShortcut(QKeySequence("Ctrl+I"), self, activated=self.install)
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        if tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(icon("logo"), self)
            self.tray.setToolTip("Skill Manager")
            menu = QMenu(self)
            menu.addAction("打开技能库", self.reopen)
            menu.addAction("退出", QApplication.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(
                lambda reason: (
                    self.reopen()
                    if reason
                    in (
                        QSystemTrayIcon.ActivationReason.Trigger,
                        QSystemTrayIcon.ActivationReason.DoubleClick,
                    )
                    else None
                )
            )
            self.tray.show()
        self.refresh()

    def reopen(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.tray and self.tray.isVisible():
            event.ignore()
            self.hide()
        else:
            self.probe.stop()
            super().closeEvent(event)

    def note(self, value):
        self.status.setText(value)
        self.status.setToolTip(value)

    def refresh(self, *, query=True):
        self.rows = self.lib.inventory()
        self.offers = {
            r.key: self.offers[r.key]
            for r in self.rows
            if r.key in self.offers and self.offers[r.key].package.digest != r.pkg.digest
        }
        last = self.root.currentData()
        self.root.blockSignals(True)
        self.root.clear()
        self.root.addItem("全部平台", None)
        self.active = {k: v for k, v in self.lib.roots.items() if v["active"]}
        for k, v in self.active.items():
            self.root.addItem(v["name"], k)
        self.root.setCurrentIndex(max(0, self.root.findData(last)))
        self.root.blockSignals(False)
        self.issues.setVisible(bool(self.lib.errors))
        self.issues.setText(f"{len(self.lib.errors)} 条扫描提示")
        if query and self.project:
            self.snapshot = Snapshot(warning="正在核对 Codex…")
        self.runtime_ready(self.snapshot)
        if query and self.project:
            self.probe.request(self.project)

    def choose_project(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择用于查询 Codex 启用状态的项目", str(self.project or self.home)
        )
        if folder:
            self.project = Path(folder).resolve()
            self.refresh()

    def runtime_ready(self, snapshot: Snapshot):
        previous = {r.key for r in self.selected()}
        position = self.grid.verticalScrollBar().value()
        self.snapshot = snapshot
        self.sources = {r.key: Source.describe(r, self.lib.roots, snapshot) for r in self.rows}
        # Prefer a personal, enabled source over a stale backup for the list description.
        self.rows.sort(
            key=lambda r: (
                r.pkg.name.casefold(),
                not personal(r),
                "已启用" not in self.sources[r.key].states.values(),
                self.sources[r.key].title,
                r.key,
            )
        )
        self.by_name = group_rows(self.rows)
        name = (self.project.name or str(self.project)) if self.project else "选择项目"
        self.project_button.setText(
            "  "
            + self.project_button.fontMetrics()
            .elidedText(name, Qt.TextElideMode.ElideRight, 125)
            .replace("&", "&&")
        )
        self.project_button.setToolTip(
            f"点击切换 Codex 项目\n{self.project or '尚未选择'}\n"
            f"{snapshot.warning or '已通过本地 skills/list 核对，仅代表当前项目'}"
        )
        self.footer.setText(snapshot.warning or f"Codex 已启用 {sum(snapshot.entries.values())} 份")
        self.navigation()
        self.render()
        self.grid.verticalScrollBar().setValue(position)
        for i, rows in enumerate(self.groups):
            if all(r.key in previous for r in rows):
                self.grid.item(i, 0).setCheckState(Qt.CheckState.Checked)

    def navigation(self):
        for name, (b, symbol) in self.tabs.items():
            selected = self.view == name
            b.setObjectName("selected" if selected else "side")
            b.setIcon(icon(symbol, TEAL if selected else MUTED))
            b.style().unpolish(b)
            b.style().polish(b)
        while self.catbox.count():
            child = self.catbox.takeAt(0).widget()
            if child:
                child.hide()
                child.deleteLater()
        self.writable_ids = set(writable(self.lib))
        scoped = [r for r in self.rows if self.in_view(r)]
        for name in ["", *self.lib.state["categories"]]:
            count = len(group_rows([r for r in scoped if r.category == name]))
            title = name or "未分类"
            b = button(
                "",
                partial(self.navigate, self.view, name),
                "selected" if name == self.category else "side",
                "folder",
            )
            b.setText(
                "  "
                + b.fontMetrics()
                .elidedText(title, Qt.TextElideMode.ElideRight, 82)
                .replace("&", "&&")
                + f"   {count}"
            )
            b.setToolTip(title)
            self.catbox.addWidget(b)
        self.catbox.addStretch()
        self.cat_edit.setVisible(bool(self.category))
        self.cat_delete.setVisible(bool(self.category))

    def navigate(self, view, category=None):
        if view == "发现技能":
            self.install(True)
            return
        if view == "操作历史":
            if History(self, self.lib).exec():
                self.offers.clear()
                self.refresh()
                self.note("已恢复并校验文件")
            return
        self.view, self.category = view, category
        self.copies.setChecked(False)
        for w in [self.search, self.origin, self.root, self.state_filter]:
            w.blockSignals(True)
        self.search.clear()
        self.origin.setCurrentIndex(0)
        self.root.setCurrentIndex(0)
        self.state_filter.setCurrentIndex(0)
        for w in [self.search, self.origin, self.root, self.state_filter]:
            w.blockSignals(False)
        self.navigation()
        self.render()

    def in_view(self, row: Row):
        if self.view == "我的技能":
            return personal(row)
        if self.view == "已启用":
            return "已启用" in self.sources[row.key].states.values()
        if self.view == "插件缓存":
            return plugin_path(row.folder) is not None and self.sources[row.key].summary != "已启用"
        if self.view == "我的收藏":
            return row.favorite
        if self.view == "可用更新":
            return row.key in self.offers
        if self.view == "待同步":
            return row.managed and (
                row.problem or not row.targets or self.writable_ids.difference(row.targets)
            )
        return True

    def matches(self, r: Row):
        source = self.sources[r.key]
        rid = self.root.currentData()
        if not self.in_view(r) or (rid and rid not in r.targets):
            return False
        if self.view == "已启用" and (
            (rid and source.states[rid] != "已启用")
            or self.state_filter.currentText() not in ("全部状态", "已启用")
        ):
            return False
        if self.state_filter.currentIndex():
            states = [source.states[rid]] if rid else list(source.states.values()) or ["仅仓库"]
            if self.state_filter.currentText() not in states:
                return False
        text = " ".join(
            [r.pkg.name, r.pkg.description, r.category, source.info, source.fingerprint, *r.tags]
        ).casefold()
        return (
            all(q in text for q in self.search.text().casefold().split())
            and (not self.origin.currentIndex() or self.origin.currentText() == r.kind)
            and (self.category is None or r.category == self.category)
        )

    def render(self, *_):
        self.writable_ids = set(writable(self.lib))
        matches = [r for r in self.rows if self.matches(r)]
        self.groups = list(group_rows(matches).values())
        duplicates = [g for g in self.groups if len(g) > 1]
        self.copies.setVisible(bool(duplicates) or self.copies.isChecked())
        self.copies.setText(
            f"同名多份  {len(duplicates)}" + ("   ×" if self.copies.isChecked() else "")
        )
        if self.copies.isChecked():
            self.groups = duplicates
        # Only the display is grouped. Selection and writes retain the individual keys.
        self.filtered = [group[0] for group in self.groups]
        self.heading.setText(
            self.heading.fontMetrics().elidedText(
                self.view if self.category is None else (self.category or "未分类"),
                Qt.TextElideMode.ElideRight,
                198,
            )
        )
        self.number.setText(str(len(self.filtered)))
        count = sum(map(len, self.groups))
        self.setWindowTitle(
            f"Skill Manager {__version__}  ·  {self.heading.text()} ({len(self.filtered)})  ·  {self.footer.text()}"
        )
        self.number.setToolTip(f"按名称合并显示，共 {count} 份来源")
        self.note(f"{len(self.filtered)} 个技能   ·   {count} 份来源     双击查看来源与版本")
        self.all.setChecked(False)
        self.grid.blockSignals(True)
        self.grid.setRowCount(0)
        self.narrow = self.compact = self.width() < 1100
        headers = ["", "", "技能名称", "分类", "来源", "版本", "启用状态", "管理状态", ""]
        self.grid.setColumnCount(len(headers))
        self.grid.setHorizontalHeaderLabels(headers)
        self.grid.horizontalHeaderItem(6).setToolTip(self.state_filter.toolTip())
        header = self.grid.horizontalHeader()
        widths = [34, 32, 0, 82, 134, 116, 101, 88, 40]
        if self.narrow:
            widths[4:7] = [100, 90, 90]
        for c, width in enumerate(widths):
            if not width:
                header.setSectionResizeMode(c, header.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(c, header.ResizeMode.Fixed)
                self.grid.setColumnWidth(c, width)
        self.grid.setColumnHidden(3, self.narrow)
        self.grid.setColumnHidden(7, self.narrow)
        self.grid.setRowCount(len(self.groups))
        for i, rows in enumerate(self.groups):
            self.render_group(i, rows)
        self.grid.clearSelection()
        self.grid.setCurrentCell(-1, -1)
        self.grid.blockSignals(False)
        self.empty.setVisible(not self.filtered)
        self.grid.setVisible(bool(self.filtered))
        initial = not self.rows
        self.empty_name.setText(
            "从一个技能目录开始"
            if initial
            else "暂无待更新技能"
            if self.view == "可用更新"
            else "没有匹配的技能"
        )
        if initial:
            hint = "识别已有技能，或从 GitHub、ZIP 和文件夹安装。"
        elif self.view == "可用更新":
            hint = "点击「检查更新」读取已记录的来源。"
        elif self.view == "已启用" and self.snapshot.warning:
            hint = self.snapshot.warning + "   ·   可在左下角选择项目，或按 F5 刷新。"
        else:
            hint = "试试其他分类或调整搜索条件。"
        self.empty_hint.setText(hint)
        self.find.setVisible(initial)
        self.start.setVisible(initial)
        self.clear.setVisible(not initial)
        self.selection()

    def render_group(self, i, rows):
        row = rows[0]
        sources = [self.sources[r.key] for r in rows]
        all_rows = self.by_name[row.pkg.name.casefold()]
        tip = "\n\n".join(self.sources[r.key].info for r in all_rows)
        cell(self.grid, i, 0, "", check=False)
        fav = button("", partial(self.favorite, rows), "quiet")
        starred = all(r.favorite for r in rows)
        fav.setIcon(icon("star", "#ca8509" if starred else "#a5b4c2"))
        fav.setToolTip(("取消收藏" if starred else "收藏") + f"当前筛选的 {len(rows)} 份来源")
        fav.setAccessibleName(fav.toolTip() + row.pkg.name)
        self.grid.setCellWidget(i, 1, fav)
        item = cell(self.grid, i, 2, row.pkg.name)
        item.setData(Qt.ItemDataRole.UserRole, row.pkg)
        item.setToolTip(f"{row.pkg.name}\n{row.pkg.description}\n\n{tip}")
        categories = {r.category or "未分类" for r in rows}
        cell(self.grid, i, 3, next(iter(categories)) if len(categories) == 1 else "多个分类", MUTED)
        title = sources[0].title if len(rows) == 1 else f"{len(rows)} 份来源"
        if len(rows) < len(all_rows):
            title += f"  +{len(all_rows) - len(rows)}"
        cell(self.grid, i, 4, title, TEAL if len(all_rows) > 1 else MUTED).setToolTip(tip)
        versions = list(dict.fromkeys(s.version for s in sources))
        version = versions[0]
        if len(versions) > 1:
            version = f"{len(versions)} 个版本"
        elif (
            len(rows) > 1
            and all(r.pkg.digest for r in rows)
            and len({r.pkg.digest for r in rows}) > 1
        ):
            version = "内容不同"
        elif version == "未标版本":
            version = "内容一致" if len(rows) > 1 and all(r.pkg.digest for r in rows) else "—"
        cell(self.grid, i, 5, version, MUTED).setToolTip(tip)
        rid = self.root.currentData()
        state = status_summary(
            value
            for s in sources
            for value in ([s.states[rid]] if rid else list(s.states.values()) or ["仅仓库"])
        )
        if self.view == "已启用":
            state = "已启用"
        elif self.state_filter.currentIndex():
            state = self.state_filter.currentText()
        current = state in ("已启用", "部分启用")
        badge = cell(self.grid, i, 6, state, TEAL if current else MUTED)
        if current:
            badge.setIcon(icon("check", TEAL))
        badge.setToolTip(tip)
        problem = next((r.problem for r in rows if r.problem), "")
        update = any(r.key in self.offers for r in rows)
        kinds = {r.kind for r in rows}
        management = problem or (
            "可更新" if update else row.kind if len(kinds) == 1 else "多种方式"
        )
        cell(self.grid, i, 7, management, AMBER if problem or update else MUTED).setToolTip(tip)
        detail = button("", partial(self.details, row), "quiet", "next")
        detail.setToolTip(
            f"查看全部 {len(all_rows)} 份来源与版本" if len(all_rows) > 1 else "查看详情"
        )
        detail.setAccessibleName(detail.toolTip() + " " + row.pkg.name)
        self.grid.setCellWidget(i, 8, detail)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "narrow") and (self.width() < 1100) != self.narrow:
            selected = {r.key for r in self.selected()}
            self.render()
            for i, row in enumerate(self.filtered):
                if row.key in selected:
                    self.grid.item(i, 0).setCheckState(Qt.CheckState.Checked)

    def selected(self):
        indices = checked(self.grid)
        if (
            not indices
            and self.grid.currentColumn() > 1
            and 0 <= self.grid.currentRow() < len(self.filtered)
        ):
            indices = [self.grid.currentRow()]
        return [r for i in indices for r in self.groups[i]]

    def selection(self, *_):
        rows = self.selected()
        groups = group_rows(rows)
        self.summary.setText(
            f"已选 {len(groups)} 项 · {len(rows)} 份" if rows else "选择技能进行批量操作"
        )
        editable = bool(rows) and all(any(not r.readonly for r in g) for g in groups.values())
        self.batch_cat.setEnabled(bool(rows))
        self.batch_sync.setEnabled(editable)
        self.batch_remove.setEnabled(editable)
        self.batch_update.setVisible(any(r.key in self.offers for r in rows))
        self.all.setEnabled(bool(self.filtered))

    def select_all(self, on):
        mark_visible(self.grid, on)
        if not on:
            self.grid.setCurrentCell(-1, -1)
        self.selection()

    def favorite(self, rows):
        value = not all(r.favorite for r in rows)
        self.lib.label([r.key for r in rows], favorite=value)
        for row in rows:
            row.favorite = value
        self.navigation()
        self.render()

    def details(self, row):
        copies = self.by_name[row.pkg.name.casefold()]
        if len(copies) > 1:
            ordered = [row, *(r for r in copies if r.key != row.key)]
            d = Versions(self, self.lib, [self.sources[r.key] for r in ordered])
        else:
            d = Details(self, self.lib, row, self.snapshot)
        if d.exec():
            if d.row.problem:
                self.offers.pop(d.row.key, None)
            self.refresh()

    def platforms(self):
        Platforms(self, self.lib).exec()
        self.refresh()

    def install(self, discover=False):
        if ImportPanel(self, self.lib, discover).exec():
            self.refresh()
            self.navigate("我的技能")
            self.note("安装完成，已校验技能包")

    def choose_sources(self, action):
        selected = []
        for rows in group_rows(self.selected()).values():
            if len(rows) == 1:
                selected.append(rows[0])
                continue
            chooser = Versions(self, self.lib, [self.sources[r.key] for r in rows], action)
            if not chooser.exec():
                return []
            selected.append(chooser.row)
        return selected

    def sync(self):
        rows = self.choose_sources("同步")
        if rows and Distribution(self, self.lib, rows).exec():
            self.refresh()
            self.note("同步完成，原始技能已保留")

    def uninstall(self):
        rows = self.choose_sources("卸载")
        if rows and Distribution(self, self.lib, rows, True).exec():
            self.refresh()
            self.note("已卸载。可在「操作历史」中恢复")

    def check(self):
        rows = [r for r in self.rows if r.origin and r.managed]
        if not rows:
            notice(
                self,
                "暂无可检查的来源",
                "从文件夹、ZIP 或 Git 安装的技能支持重新读取来源。原地技能不自动追踪上游。",
            )
            return
        self.offers, errors = run_busy(self, "正在按来源检查更新…", lambda: self.lib.check(rows))
        self.navigate("可用更新")
        self.note(
            f"检查了 {len(rows)} 项，发现 {len(self.offers)} 项更新，{len(errors)} 个来源异常"
        )
        if errors:
            notice(self, "部分来源未能检查", "\n".join(errors))

    def update_selected(self):
        if Updates(self, self.lib, self.selected(), self.offers).exec():
            self.refresh()
            self.note("更新完成，旧版本已备份")

    def view_errors(self):
        notice(self, "扫描提示", "\n".join(self.lib.errors))

    def new_category(self):
        value = choose_category(self, self.lib)
        if value:
            self.refresh(query=False)

    def edit_category(self):
        self.category = choose_category(self, self.lib, self.category)
        self.refresh(query=False)

    def delete_category(self):
        if confirm(self, "删除此分类？", "分类中的技能会移回未分类，原文件保持不变。", "删除分类"):
            self.lib.organize(self.category, rename="")
            self.refresh(query=False)
            self.navigate(self.view)

    def batch_category(self):
        rows = self.selected()
        from .widgets import Panel

        d = Panel(self, "设置分类", 395)
        box = QComboBox()
        box.addItems(["未分类", *self.lib.state["categories"]])
        d.box.addWidget(box)

        def add():
            name = choose_category(d, self.lib)
            if name:
                box.addItem(name)
                box.setCurrentText(name)

        d.actions("保存分类", extra=button("新分类", add, "", "plus"))
        if d.exec():
            self.lib.label(
                [r.key for r in rows], category=box.currentText() if box.currentIndex() else ""
            )
            self.refresh(query=False)
