"""Skill Manager's independent desktop library."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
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
    unregistered,
)
from skill_manager.library.health import order as issue_order
from skill_manager.library.manager import Library, Row
from skill_manager.library.packages import plugin_path
from skill_manager.library.paths import long_path
from skill_manager.library.projects import Journal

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
    text_area,
    writable,
)
from .insights import (
    ADVICE,
    ALL,
    COPIES,
    REASONS,
    WORK,
    Findings,
    Inspect,
    Inspector,
    status,
)
from .library_view import SelectAll, SkillCell, set_row_height
from .widgets import (
    AMBER,
    MUTED,
    NAV_ACTIVE,
    NAV_ICON,
    TEAL,
    Choice,
    Panel,
    Search,
    bind_row_check,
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


class Window(QMainWindow):
    verification_ready = Signal(object, object, object, bool)

    def __init__(self, lib: Library, home: Path, tray: bool = True, *, project: Path | None = None):
        super().__init__()
        self.lib = lib
        self.home = home
        self.rows = []
        self.filtered = []
        self.offers = {}
        self.update_errors = []
        self.view = "我的技能"
        self.category = None
        self.preview_enabled = True
        self.dense = False
        self.project = project
        self.pending_check = None
        self.generation = 0
        self.findings = Findings()
        self.scope = ALL
        self.tool = None
        self.toolname = ""
        self.team_client = None
        self.team_endpoint = ""
        QApplication.instance().aboutToQuit.connect(self.forget_team)
        self.picked = None
        self.chosen_issue = None
        self.scan_error = ""
        self.snapshot = Snapshot()
        self.has_plan = False
        self.profile_snapshot = None
        self.probe = CodexProbe(self)
        from .learner import Learner

        self.learner = Learner(self)
        QApplication.instance().aboutToQuit.connect(self.learner.stop)
        self.probe.ready.connect(self.runtime_ready)
        QApplication.instance().aboutToQuit.connect(self.probe.stop)
        self.tray = None
        self.setWindowTitle(f"Skill Manager · 技能库  {__version__}")
        self.setWindowIcon(icon("logo"))
        self.setMinimumSize(940, 590)
        self.resize(1340, 826)
        main = QWidget()
        main.setObjectName("main")
        self.setCentralWidget(main)
        outer = QHBoxLayout(main)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        side = QFrame()
        self.side = side
        side.setObjectName("nav")
        side.setFixedWidth(196)
        outer.addWidget(side)
        nav = QVBoxLayout(side)
        self.rail = nav
        nav.setContentsMargins(14, 21, 14, 12)
        nav.setSpacing(3)
        mark = label("")
        mark.setPixmap(icon("logo").pixmap(32, 32))
        nav.addLayout(line(mark, label("Skill Manager", "brand"), None))
        nav.addSpacing(14)
        self.project_button = button("  选择项目", self.choose_project, "project", "folder")
        self.project_button.setAccessibleName("选择 Codex 工作目录")
        self.project_button.setIcon(icon("folder", NAV_ACTIVE))
        caret = label("")
        caret.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        caret.setPixmap(icon("unfold", NAV_ICON).pixmap(16, 16))
        project_row = QHBoxLayout(self.project_button)
        project_row.setContentsMargins(0, 0, 8, 0)
        project_row.addStretch()
        project_row.addWidget(caret)
        nav.addWidget(self.project_button)
        self.footer = label("", "projectNote")
        self.footer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        nav.addWidget(self.footer)
        nav.addSpacing(10)
        self.tabs = {}
        for name, symbol in [
            ("我的技能", "library"),
            ("当前项目", "folder"),
            ("技能诊断", "pulse"),
            ("项目方案", "sliders"),
            ("能力进化", "growth"),
            ("团队技能", "team"),
            ("已启用", "check"),
            ("我的收藏", "star"),
            ("全部技能", "layers"),
            ("插件缓存", "archive"),
            ("发现技能", "compass"),
            ("可用更新", "download"),
            ("待同步", "sync"),
            ("操作历史", "history"),
        ]:
            caption = {
                "技能诊断": "技能体检",
                "项目方案": "CLI 启动方案",
                "待同步": "同步与分发",
            }.get(name, name)
            b = button("  " + caption, partial(self.navigate, name), "side", symbol)
            self.tabs[name] = (b, symbol)
            if name == "操作历史":
                continue
            if name in ("已启用", "发现技能"):
                nav.addSpacing(9)
                nav.addWidget(label("浏览" if name == "已启用" else "管理", "section"))
                nav.addSpacing(3)
            nav.addWidget(b)
        self.tabs["我的技能"][0].setToolTip("个人目录与本地仓库，隐藏内置技能和插件缓存")
        self.tabs["团队技能"][0].setToolTip("共享技能、评测和审批版本，管理成员权限")
        self.tabs["当前项目"][0].setToolTip("当前项目的普通 Codex 清单，包括未登记的只读来源")
        self.tabs["项目方案"][0].setToolTip("选择项目，核对并启动该项目的 Codex CLI")
        self.tabs["已启用"][0].setToolTip("当前项目的 Codex 清单中已启用的来源")
        self.tabs["插件缓存"][0].setToolTip("查看未加载、未核实的插件文件和历史备份")
        nav.addSpacing(5)
        self.add_category = button("", self.new_category, "quiet", "plus")
        self.add_category.setIcon(icon("plus", NAV_ICON))
        self.add_category.setToolTip("新建分类")
        self.add_category.setAccessibleName("新建分类")
        nav.addLayout(line(label("我的分类", "section"), None, self.add_category))
        area = self.categories_area = QScrollArea()
        area.setWidgetResizable(True)
        area.setMinimumHeight(30)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        cat = QWidget()
        cat.setObjectName("folders")
        self.catbox = QVBoxLayout(cat)
        self.catbox.setContentsMargins(0, 0, 0, 0)
        self.catbox.setSpacing(3)
        area.setWidget(cat)
        self.active_category = None
        area.verticalScrollBar().rangeChanged.connect(self.show_active_category)
        nav.addWidget(area, 1)
        nav.addWidget(divider())
        nav.addWidget(self.tabs["操作历史"][0])
        self.directory = button("  平台目录", self.platforms, "side", "platform")
        self.directory.setIcon(icon("platform", NAV_ICON))
        nav.addWidget(self.directory)
        self.nav_gaps = [
            (spacer, spacer.sizeHint().height())
            for i in range(nav.count())
            if (spacer := nav.itemAt(i).spacerItem())
        ]
        self.workspace = QStackedWidget()
        outer.addWidget(self.workspace, 1)
        self.library_page = QWidget()
        self.workspace.addWidget(self.library_page)
        box = self.page_layout = QVBoxLayout(self.library_page)
        box.setContentsMargins(26, 22, 24, 12)
        box.setSpacing(12)
        header = QVBoxLayout()
        header.setSpacing(5)
        box.addLayout(header)
        self.heading = label(self.view, "title")
        self.number = label("0", "count")
        self.distribution = Choice()
        self.distribution.addItems(["待同步", "可分发到其他平台"])
        self.distribution.setAccessibleName("同步和分发范围")
        self.distribution.currentIndexChanged.connect(self.change_distribution)
        self.filters = {}
        for name in (ALL, WORK, ADVICE, COPIES):
            b = button(name, partial(self.set_scope, name), "tab")
            b.setCheckable(True)
            self.filters[name] = b
        self.copies = self.filters[COPIES]
        self.copies.setToolTip("按名称归并，比较不同来源和版本")
        self.cat_edit = button("", self.edit_category, "quiet", "edit")
        self.cat_delete = button("", self.delete_category, "quiet", "trash")
        self.cat_edit.setToolTip("重命名分类")
        self.cat_delete.setToolTip("删除分类，保留技能")
        self.cat_edit.setAccessibleName("重命名分类")
        self.cat_delete.setAccessibleName("删除分类，保留技能")
        header.addLayout(
            line(
                self.heading,
                self.number,
                self.distribution,
                self.cat_edit,
                self.cat_delete,
                None,
                button("刷新", self.refresh, "", "sync"),
                button("检查更新", self.check, "", "download"),
                button("安装技能", self.install, "primary", "plus"),
            )
        )
        self.recovery = QFrame()
        recovery = QHBoxLayout(self.recovery)
        recovery.setContentsMargins(0, 0, 0, 0)
        self.recovery_summary = label("", "warn")
        recovery.addWidget(self.recovery_summary, 1)
        self.recovery_details = button("查看完整路径", self.view_errors, "", "folder")
        self.recovery_history = button(
            "核对操作历史", lambda: self.view_history(read_only=True), "link", "history"
        )
        recovery.addWidget(self.recovery_details)
        recovery.addWidget(self.recovery_history)
        box.addWidget(self.recovery)
        self.context = QFrame()
        self.context.setObjectName("context")
        strip = QHBoxLayout(self.context)
        strip.setContentsMargins(0, 0, 0, 0)
        strip.setSpacing(12)
        self.context_text = label("", "caption")
        strip.addWidget(self.context_text)
        self.project_work = button("查看项目问题", self.show_project_work, "projectWork")
        self.project_work.setIcon(icon("alert", AMBER))
        self.project_work.setToolTip("只查看当前项目中已启用且待处理的技能")
        self.check_profile = button(
            "核对启动方案", lambda: self.diagnostics(profile=True), "link", "compare"
        )
        strip.addWidget(self.project_work)
        strip.addWidget(self.check_profile)
        strip.addStretch()
        header.addWidget(self.context)
        self.search = Search()
        self.search.setPlaceholderText("搜索技能、版本、来源或标签")
        self.search.setAccessibleName(self.search.placeholderText())
        self.root = Choice()
        self.root.setMinimumWidth(132)
        self.root.setMaximumWidth(195)
        self.origin = Choice()
        self.origin.setAccessibleName("按技能来源筛选")
        self.origin.addItems(["全部来源", "仓库", "原地", "只读"])
        self.state_filter = Choice()
        self.state_filter.setAccessibleName("按普通 Codex 启用状态筛选")
        self.state_filter.setToolTip(
            "启用状态按左上角的 Codex 项目核对。\n"
            "仅缓存 · 在插件目录中，当前项目的清单未列出\n"
            "历史缓存 · 插件备份或已被更高版本替代\n"
            "未核实 · 其他平台或查询不完整"
        )
        self.state_filter.addItems(
            ["全部状态", "已启用", "已停用", "未加载", "仅缓存", "历史缓存", "未核实", "仅仓库"]
        )
        for combo in (self.root, self.origin, self.state_filter):
            combo.setProperty("filterBox", True)
        self.reset_filters = button("", self.reset_search, "reset", "reset")
        self.reset_filters.setAccessibleName("重置筛选")
        self.reset_filters.setToolTip("重置搜索、分类和筛选条件，保留当前视图")
        self.preview_toggle = button("", self.toggle_preview, "preview", "preview")
        self.preview_toggle.setCheckable(True)
        self.preview_toggle.setAccessibleName("显示技能详情栏")
        self.filter_toggle = button("筛选", self.toggle_filters, "preview", "filter")
        self.filter_toggle.setCheckable(True)
        self.filter_toggle.setAccessibleName("按平台、来源和启用状态筛选")
        self.filter_toggle.setToolTip("展开或收起筛选条件    Ctrl+Shift+F")
        self.density_toggle = button("紧凑", self.toggle_density, "preview", "density")
        self.density_toggle.setCheckable(True)
        self.density_toggle.setAccessibleName("紧凑列表")
        self.density_toggle.setToolTip("切换为单行列表    Ctrl+Shift+L")
        self.search_bar = QWidget()
        self.search_bar.setObjectName("libraryTools")
        self.tab_strip = QWidget()
        self.tabline = line(*self.filters.values())
        self.tabline.setContentsMargins(0, 0, 0, 0)
        self.tabline.setSpacing(1)
        self.tab_strip.setLayout(self.tabline)
        self.search.setMinimumWidth(126)
        self.search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        search_bar = line(
            self.tab_strip,
            self.search,
            self.reset_filters,
            self.filter_toggle,
            self.density_toggle,
            self.preview_toggle,
        )
        search_bar.setContentsMargins(0, 0, 0, 0)
        search_bar.setSpacing(8)
        search_bar.setStretch(1, 1)
        self.search_bar.setLayout(search_bar)
        box.addWidget(self.search_bar)
        self.filter_bar = QWidget()
        self.filter_bar.setObjectName("filterBar")
        self.filter_layout = line()
        self.filter_layout.setContentsMargins(0, 0, 0, 0)
        self.filter_bar.setLayout(self.filter_layout)
        self.filter_chips = {}
        for combo in (self.root, self.origin, self.state_filter):
            self.filter_layout.addWidget(combo)
            chip = button("", partial(combo.setCurrentIndex, 0), "chip")
            self.filter_layout.addWidget(chip)
            self.filter_chips[combo] = chip
        self.filter_layout.addStretch()
        self.fold_filters = button("收起筛选", self.filter_toggle.click, "quiet", "up")
        self.filter_layout.addWidget(self.fold_filters)
        box.addWidget(self.filter_bar)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(18)
        self.list_panel = QWidget()
        self.list_panel.setMinimumWidth(510)
        self.list_area = QVBoxLayout(self.list_panel)
        self.list_area.setContentsMargins(0, 0, 0, 0)
        self.list_area.setSpacing(6)
        self.split.addWidget(self.list_panel)
        self.inspector = Inspector(self)
        self.split.addWidget(self.inspector)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setSizes([730, 350])
        self.split.handle(1).setToolTip("拖动调整详情栏宽度")
        box.addWidget(self.split, 1)
        self.grid = table([], [], 58)
        self.all = SelectAll(self.grid)
        self.all.clicked.connect(self.select_all)
        self.grid.setMouseTracking(True)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.row_menu)
        delegate = SkillCell(self.grid)
        for column in (0, 2, 6, 7):
            self.grid.setItemDelegateForColumn(column, delegate)
        self.grid.cellDoubleClicked.connect(
            lambda i, j: self.details(self.filtered[i]) if j > 1 and not self.narrow else None
        )
        self.grid.itemChanged.connect(self.selection)
        self.grid.currentCellChanged.connect(self.pick)
        self.grid.cellClicked.connect(self.click_skill)
        self.grid.setAccessibleName("技能清单")
        self.grid.setAccessibleDescription("上下键选择技能，回车查看，空格勾选，Ctrl+D 切换收藏。")
        self.grid.setObjectName("skills")
        self.grid.installEventFilter(self)
        self.grid.horizontalHeader().setSectionsClickable(False)
        self.grid.setTabKeyNavigation(False)
        bind_row_check(self.grid)
        for key in ("Return", "Enter", "Ctrl+D", "Escape", "Ctrl+Shift+C", "Shift+F10"):
            shortcut = QShortcut(QKeySequence(key), self.grid)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(partial(self.grid_key, key))
        self.list_area.addWidget(self.grid, 1)
        self.empty = QFrame()
        empty = QVBoxLayout(self.empty)
        empty.addStretch()
        pic = self.empty_icon = label("")
        empty.addLayout(line(None, pic, None))
        self.empty_name = label("", "name")
        self.empty_hint = label("", "muted", True)
        self.empty_hint.setMinimumWidth(410)
        self.empty_hint.setMaximumWidth(460)
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addSpacing(9)
        empty.addLayout(line(None, self.empty_name, None))
        empty.addLayout(line(None, self.empty_hint, None))
        empty.addSpacing(9)
        self.start = button("添加平台目录", self.platforms, "", "platform")
        self.find = button("发现技能", lambda: self.install(True), "", "compass")
        self.scan_folder = button("扫描项目目录", self.scan_project, "primary", "folder")
        self.browse_enabled = button("查看已启用", lambda: self.navigate("已启用"), "", "check")
        self.clear = button("重置筛选", self.reset_search, "", "reset")
        empty.addLayout(
            line(
                None, self.scan_folder, self.browse_enabled, self.start, self.find, self.clear, None
            )
        )
        empty.addStretch()
        self.list_area.addWidget(self.empty, 1)
        self.batch = QFrame()
        self.batch.setObjectName("batch")
        self.summary = label("", "good")
        self.batch_cat = button("分类", self.batch_category, "", "folder")
        self.batch_sync = button("同步", self.sync, "", "sync")
        self.batch_remove = button("卸载", self.uninstall, "danger", "trash")
        self.batch_update = button("查看更新", self.update_selected, "primary")
        cancel = button("取消", lambda: self.select_all(False), "link")
        cancel.setToolTip("取消勾选全部技能")
        bar = line(
            self.summary,
            cancel,
            None,
            self.batch_update,
            self.batch_cat,
            self.batch_sync,
            self.batch_remove,
        )
        bar.setContentsMargins(12, 6, 6, 6)
        bar.setSpacing(6)
        self.batch.setLayout(bar)
        self.list_area.addWidget(self.batch)
        self.status = label("", "sub")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.issues = button("扫描提示", self.view_errors, "link")
        self.repaired_scope = None
        self.result_link = button("查看修复验证", self.open_repair_result, "link", "history")
        self.result_link.hide()
        self.verification_ready.connect(self.remember_repair)
        self.keys = button("快捷键", self.show_shortcuts, "quiet", "keyboard")
        self.keys.setToolTip("查看技能库快捷键   F1")
        self.scan_status = button("正在检查…", self.diagnostics, "link", "pulse")
        self.more_actions = button("当前操作", self.current_menu, "quiet", "options")
        self.more_actions.setToolTip("显示选中技能的可用操作    Shift+F10")
        footer = line(
            self.status,
            self.result_link,
            self.issues,
            self.scan_status,
            self.more_actions,
            self.keys,
        )
        footer.setStretch(0, 1)
        box.addLayout(footer)
        self.search.textChanged.connect(self.render)
        self.root.currentIndexChanged.connect(self.render)
        self.origin.currentIndexChanged.connect(self.render)
        self.state_filter.currentIndexChanged.connect(self.render)
        for key, handler in (("Down", self.focus_results), ("Escape", self.escape_search)):
            shortcut = QShortcut(QKeySequence(key), self.search, activated=handler)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        for key, handler in (
            ("F1", self.show_shortcuts),
            ("Ctrl+Shift+D", self.toggle_preview),
            ("Ctrl+Shift+L", self.density_toggle.click),
            ("Ctrl+Shift+F", self.filter_toggle.click),
        ):
            shortcut = QShortcut(QKeySequence(key), self.library_page, activated=handler)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.focus_search)
        QShortcut(QKeySequence("Ctrl+I"), self, activated=self.install)
        QShortcut(QKeySequence("F5"), self, activated=self.refresh_page)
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
            if not self.leave_tool():
                event.ignore()
                return
            self.generation += 1
            self.probe.stop()
            self.learner.stop()
            self.learner.timer.stop()
            self.forget_team()
            if getattr(self, "team_host", None):
                self.team_host.shutdown()
            super().closeEvent(event)

    def note(self, value):
        self.status.setText(value)
        self.status.setToolTip(value)

    def show_scan_notices(self, *, failed=False):
        blocked = set(self.lib.recovery_warnings)
        self.recovery.setVisible(bool(blocked))
        self.recovery_summary.setText(f"文件操作待核对，相关写入已暂停  ·  {len(blocked)} 条提示")
        count = sum(message not in blocked for message in self.lib.errors)
        self.issues.setVisible(failed or count > 0)
        self.issues.setText("查看读取错误" if failed else f"{count} 条扫描提示")

    def read_inventory(self):
        try:
            self.rows = self.lib.inventory()
        except Exception as exc:
            # Drop stale writable selections if the library can no longer be read safely.
            self.probe.stop()
            self.generation += 1
            self.rows = []
            self.sources = {}
            self.by_name = {}
            self.offers = {}
            self.update_errors = []
            self.has_plan = False
            self.profile_snapshot = None
            self.findings = Findings()
            self.snapshot = Snapshot(warning="技能库读取失败，请检查目录后按 F5 重试")
            self.scan_error = str(exc)
            self.lib.errors = [self.scan_error]
            self.footer.setText("技能库不可用")
            self.show_scan_notices(failed=True)
            self.navigation()
            self.render()
            self.note(self.snapshot.warning)
            return False
        self.show_scan_notices()
        return True

    def refresh(self, *, query=True):
        if not self.read_inventory():
            return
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
        if query and self.project:
            self.snapshot = Snapshot(warning="正在核对 Codex…")
        self.runtime_ready(self.snapshot)
        if query and self.project:
            self.probe.request(self.project)

    def show_shortcuts(self):
        panel = Panel(self, "技能库快捷键", 400)
        panel.box.setSpacing(8)
        for name, keys in (
            ("搜索当前页面", "Ctrl + K"),
            ("从搜索框进入列表", "↓"),
            ("清除搜索词或返回列表", "Esc"),
            ("勾选当前技能的可见来源", "Space"),
            ("在列表中取消批量勾选", "Esc"),
            ("查看当前技能", "Enter"),
            ("收藏或取消收藏", "Ctrl + D"),
            ("复制当前技能名", "Ctrl + C"),
            ("复制当前技能的可见来源路径", "Ctrl + Shift + C"),
            ("打开当前技能菜单", "Shift + F10"),
            ("展开或收起详情栏（宽窗口）", "Ctrl + Shift + D"),
            ("展开或收起筛选条件", "Ctrl + Shift + F"),
            ("切换紧凑列表", "Ctrl + Shift + L"),
            ("安装技能", "Ctrl + I"),
            ("刷新当前页面", "F5"),
        ):
            panel.box.addLayout(line(label(name), None, label(keys, "key")))
        panel.box.addLayout(line(None, button("关闭", panel.accept, "primary")))
        panel.exec()
        panel.deleteLater()

    def focus_results(self):
        if self.groups:
            if self.grid.currentRow() < 0:
                self.grid.setCurrentCell(0, 2)
            self.grid.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def escape_search(self):
        if self.search.text():
            self.search.clear()
        else:
            self.focus_results()

    def focus_search(self):
        if self.tool:
            field = getattr(self.tool, "query", None) or getattr(self.tool, "filter", None)
            if self.toolname == "技能诊断" and self.tool.task.isVisible():
                field = self.tool.task
            if field is None or not field.isVisible():
                return
        else:
            field = self.search
            if not field.isVisible():
                return
        field.setFocus()
        field.selectAll()

    def refresh_page(self):
        if self.toolname == "团队技能":
            self.tool.reload()
        elif self.toolname == "能力进化":
            self.reload_learning()
        elif self.toolname == "项目方案":
            self.tool.run("verify")
        elif self.toolname == "技能诊断":
            if self.tool.reload.isEnabled():
                self.tool.refresh()
        else:
            self.refresh()

    def choose_project(self):
        if self.toolname == "项目方案":
            self.tool.browse()
            return
        folder = QFileDialog.getExistingDirectory(
            self, "选择用于查询 Codex 启用状态的项目", str(self.project or self.home)
        )
        if folder:
            old = self.toolname
            if not self.leave_tool():
                return
            self.learner.stop()
            self.project = Path(folder).resolve()
            self.refresh()
            if old == "技能诊断":
                self.diagnostics()
            elif old == "能力进化":
                self.evolution()
            elif old == "团队技能":
                self.team()

    def scan_project(self):
        folder = QFileDialog.getExistingDirectory(
            self, "扫描并登记项目中的技能目录", str(self.project or self.home)
        )
        if folder:
            self.learner.stop()
            self.project = Path(folder).resolve()
            try:
                self.lib.discover(self.home, self.project)
            except Exception as exc:
                notice(self, "项目扫描未完成", exc)
            self.refresh()

    def use_project(self, project, snapshot, verified=None):
        self.probe.stop()
        if project != self.project:
            self.learner.stop()
        self.project = project
        if self.read_inventory():
            self.runtime_ready(snapshot, verified)

    def change_distribution(self):
        self.scope = ALL
        self.picked = None
        self.chosen_issue = None
        self.root.blockSignals(True)
        self.root.setCurrentIndex(0)
        self.root.blockSignals(False)
        self.navigation()
        self.render()

    def show_project_work(self):
        self.navigate("当前项目")
        self.state_filter.setCurrentText("已启用")
        self.set_scope(WORK)

    def leave_tool(self, confirmed=False):
        if not self.tool:
            return True
        panel = self.tool
        if not confirmed and hasattr(panel, "can_discard") and not panel.can_discard():
            return False
        if hasattr(panel, "probe"):
            panel.probe.stop()
        if self.toolname == "团队技能":
            panel.shutdown()
        self.tool = None
        self.toolname = ""
        self.workspace.setCurrentIndex(0)
        self.workspace.removeWidget(panel)
        panel.deleteLater()
        self.navigation()
        self.setWindowTitle(f"Skill Manager {__version__}  ·  {self.heading.text()}")
        return True

    def show_tool(self, panel, title):
        self.tool = panel
        self.toolname = title
        panel.setWindowFlags(Qt.WindowType.Widget)
        panel.use_page_layout()
        self.workspace.addWidget(panel)
        self.workspace.setCurrentWidget(panel)
        if hasattr(panel, "update_actions"):
            panel.update_actions()
        panel.finished.connect(self.tool_finished)
        self.navigation()
        self.setWindowTitle(f"Skill Manager {__version__}  ·  {panel.headline.text()}")

    def tool_finished(self, *_):
        if self.tool is self.sender():
            self.leave_tool(confirmed=True)

    def open_governance(self, name, factory, *args, **kwargs):
        try:
            panel = factory(self, *args, **kwargs)
        except Exception as exc:
            notice(
                self, "无法打开" + name, f"{exc}\n请检查技能库目录中的项目记录，按 F5 刷新后重试。"
            )
            return None
        self.show_tool(panel, name)
        return panel

    def projects(self, term="", draft=None):
        from .profiles import Projects

        if not self.leave_tool():
            return
        if not self.project:
            self.choose_project()
        if self.project:
            panel = self.open_governance(
                "项目方案", Projects, draft=draft, only_name=term if draft else ""
            )
            if panel:
                panel.query.setText(term)

    def diagnostics(self, term="", *, profile=False, signature=None):
        from .diagnosis import Diagnosis

        if not self.leave_tool():
            return
        panel = self.open_governance("技能诊断", Diagnosis, self.findings.report, profile=profile)
        if not panel:
            return
        panel.filter.setText(term)
        if signature:
            for row, case in enumerate(panel.visible_cases):
                for index, issue in enumerate(case.issues):
                    if issue.signature == signature:
                        panel.list.setCurrentCell(row, 1)
                        panel.pair.setCurrentIndex(index)
                        return

    def evolution(self, term="", *, source_paths=None):
        from .evolution import Evolution

        if not self.leave_tool():
            return
        if not self.project:
            self.choose_project()
        if self.project:
            try:
                panel = Evolution(self)
                self.show_tool(panel, "能力进化")
                if term or source_paths is not None:
                    panel.performance(skill_name=term, source_paths=source_paths)
            except Exception as exc:
                notice(self, "无法打开能力进化", exc)

    def team(self):
        from .team_setup import TeamSetup

        if not self.leave_tool():
            return
        panel = self.open_governance("团队技能", TeamSetup)
        if panel and self.team_client:
            panel.connect_to(self.team_client)

    def open_team_panel(self, setup, client, data):
        from skill_manager.team.client import LocalClient

        from .team_panel import TeamPanel

        if self.tool is not setup:
            return
        try:
            panel = TeamPanel(self, client, data)
        except Exception as exc:
            client.close()
            self.team_client = None
            setup.show_error(exc)
            return
        self.team_client = client
        self.team_endpoint = "" if isinstance(client, LocalClient) else client.endpoint
        self.leave_tool(confirmed=True)
        panel.disconnect_requested.connect(self.disconnect_team)
        self.show_tool(panel, "团队技能")

    def forget_team(self):
        if self.team_client:
            self.team_client.close()
        self.team_client = None

    def disconnect_team(self):
        if self.sender() is not None and self.sender() is not self.tool:
            return
        self.forget_team()
        self.leave_tool(confirmed=True)
        self.team()

    def team_submit(self, panel):
        from .team_transfer import submit

        submit(self, panel)

    def team_install(self, panel, release):
        from .team_transfer import install

        install(self, panel, release)

    def team_inspect(self, panel, release):
        from .team_transfer import inspect_release

        inspect_release(self, panel, release)

    def remember_repair(self, project, report, record, pending):
        if not pending:
            self.repaired_scope = (project or self.lib.folder, self.lib.rev)
            self.result_link.setVisible(project == self.project)

    def open_repair_result(self):
        from .diagnosis import CHANGES, Diagnosis

        if not self.findings.report or not self.leave_tool():
            return
        panel = self.open_governance("技能诊断", Diagnosis, self.findings.report, history_only=True)
        if not panel:
            return
        panel.switch(CHANGES)
        for row, (_, record) in enumerate(panel.records):
            if record.get("verification"):
                panel.history.setCurrentCell(row, 0)
                break

    def start_scan(self):
        job = Inspect(self, self.generation)
        job.ready.done.connect(self.receive_findings, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    @Slot(int, object, str)
    def receive_findings(self, generation, findings, error):
        if generation != self.generation:
            return
        self.scan_error = error
        self.findings = findings or Findings()
        self.render_preserving_selection()

    def render_preserving_selection(self):
        selected = {r.key for r in self.selected()}
        scroll = self.grid.verticalScrollBar().value()
        self.render()
        self.grid.blockSignals(True)
        for i, rows in enumerate(self.groups):
            if all(r.key in selected for r in rows):
                self.grid.item(i, 0).setCheckState(Qt.CheckState.Checked)
        self.grid.blockSignals(False)
        self.grid.verticalScrollBar().setValue(scroll)
        self.selection()

    def set_scope(self, name):
        if self.scope == name == ALL:
            self.filters[ALL].setChecked(True)
            return
        self.scope = ALL if self.scope == name else name
        self.picked = None
        self.chosen_issue = None
        self.render()

    def pick(self, i, column, *_):
        self.more_actions.setEnabled(0 <= i < len(self.groups))
        if 0 <= i < len(self.groups):
            name = self.groups[i][0].pkg.name.casefold()
            if self.picked == name and (self.compact or self.inspector.row is self.groups[i][0]):
                return
            self.chosen_issue = None
            self.picked = name
            self.inspect_row(i)

    def row_menu(self, point):
        row = self.grid.rowAt(point.y())
        if not 0 <= row < len(self.groups):
            return
        self.grid.setCurrentCell(row, 2)
        self.current_menu(self.grid.viewport().mapToGlobal(point))

    def current_menu(self, anchor=None):
        row = self.grid.currentRow()
        if not 0 <= row < len(self.groups):
            return
        group = self.groups[row]
        menu = QMenu(self.grid)
        menu.setObjectName("skillMenu")
        if anchor is None:
            caption = menu.fontMetrics().elidedText(
                group[0].pkg.name, Qt.TextElideMode.ElideMiddle, 180
            )
            menu.addAction(caption.replace("&", "&&")).setEnabled(False)
            menu.addSeparator()
        inspect = menu.addAction(icon("preview"), "检查与来源")
        details = menu.addAction(icon("file"), "查看详情")
        starred = all(r.favorite for r in group)
        favorite = menu.addAction(icon("star"), "取消收藏" if starred else "加入收藏")
        favorite.setEnabled(self.grid.cellWidget(row, 1).isEnabled())
        menu.addSeparator()
        name = menu.addAction(icon("copy"), "复制技能名")
        paths = menu.addAction(icon("folder"), "复制可见来源路径")
        for action, keys in ((favorite, "Ctrl+D"), (name, "Ctrl+C"), (paths, "Ctrl+Shift+C")):
            action.setShortcut(QKeySequence(keys))
            action.setShortcutVisibleInContextMenu(True)
        if anchor is None:
            corner = self.more_actions.rect().topRight()
            corner.setX(corner.x() - menu.sizeHint().width())
            corner.setY(-menu.sizeHint().height() - 4)
            anchor = self.more_actions.mapToGlobal(corner)
        chosen = menu.exec(anchor)
        menu.deleteLater()
        # A background scan can reorder the list while the native menu is open.
        if not chosen or row >= len(self.groups) or group is not self.groups[row]:
            return
        if chosen == details:
            self.details(group[0])
        elif chosen == inspect:
            self.inspect_row(row, True)
        elif chosen == favorite:
            self.grid_key("Ctrl+D")
        elif chosen == name or chosen == paths:
            self.copy_current(group, paths=chosen == paths)

    def copy_current(self, group, *, paths):
        if paths:
            locations = dict.fromkeys(
                str(path)
                for row in group
                for path in (
                    self.visible_locations(row).values()
                    if self.sources[row.key].locations
                    else [row.folder]
                )
            )
            text = "\n".join(locations)
            message = f"已复制 {len(locations)} 个来源路径"
        else:
            text = group[0].pkg.name
            message = "已复制技能名"
        QApplication.clipboard().setText(text)
        self.note(message)

    def grid_key(self, key):
        if key == "Escape":
            if self.selected():
                self.select_all(False)
            return
        i = self.grid.currentRow()
        if not 0 <= i < len(self.groups):
            return
        if key == "Ctrl+D":
            self.grid.cellWidget(i, 1).click()
        elif key in ("Ctrl+C", "Ctrl+Shift+C"):
            self.copy_current(self.groups[i], paths=key == "Ctrl+Shift+C")
        elif key == "Shift+F10":
            item = self.grid.item(i, 2)
            self.grid.scrollToItem(item)
            self.row_menu(self.grid.visualItemRect(item).center())
        elif self.compact:
            self.inspect_row(i, True)
        else:
            self.inspector.focus_action()

    def click_skill(self, i, column):
        if column >= 2 and self.narrow:
            self.inspect_row(i, True)

    def inspect_row(self, i, dialog=False):
        if not 0 <= i < len(self.groups):
            return
        rows = self.groups[i]
        issues = self.visible_findings(rows)
        if dialog:
            if self.grid.currentRow() != i:
                self.grid.setCurrentCell(i, 2)
            panel = Panel(self, "技能详情", 430, min(640, self.height() - 36))
            inspector = Inspector(self, dialog=panel)
            inspector.setFixedWidth(380)
            panel.box.addWidget(inspector)
            inspector.show_rows(rows, issues, i)
            panel.box.addLayout(line(None, button("返回列表", panel.accept)))
            panel.exec()
            panel.deleteLater()
        elif not self.compact:
            self.inspector.show_rows(rows, issues, i)

    def source_details(self, row):
        if Details(self, self.lib, row, self.snapshot).exec():
            self.refresh()

    def finish_check(self, snapshot):
        from skill_manager.library.diagnostics import diagnose, inventory
        from skill_manager.library.validation import receipt

        project, plan, record_id = self.pending_check
        self.pending_check = None
        switched = project != self.project
        if switched:
            snapshot = Snapshot(warning="已切换项目，需重新核对")
        units = inventory(self.lib, [r for r in self.rows if not r.observed], snapshot, project)
        actual = diagnose(units, snapshot.warning, self.lib.errors, home=self.home)
        actual.project = project.resolve() if project else None
        record = receipt(plan, actual)
        journal = Journal(self.lib.folder, project)
        journal.finalize(record_id, record)
        if switched:
            self.start_scan()
            return
        count = len(record["delta"]["新增问题"])
        state = "文件已复查，Codex 状态未核实" if snapshot.warning else "变更验证完成"
        self.receive_findings(self.generation, Findings(actual, journal.ignored()), "")
        if record.get("verification"):
            from skill_manager.library.validation import verification_summary

            state = verification_summary(record)
            self.verification_ready.emit(project, actual, record, False)
        self.note(f"{state}   ·   新增 {count} 条提示    请在「技能体检 → 变更验证」查看")

    def runtime_ready(self, snapshot: Snapshot, verified=None):
        snapshot = snapshot.for_project(self.project)
        if verified is not None:
            verified = verified.for_project(self.project)
        self.generation += 1
        self.findings = Findings()
        self.scan_error = ""
        self.snapshot = snapshot
        try:
            self.has_plan = bool(
                self.project
                and long_path(self.lib.folder / "governance.db").exists()
                and any(Journal(self.lib.folder, self.project).plan())
            )
        except Exception as exc:
            self.has_plan = False
            self.scan_error = f"项目记录读取失败，请核对技能库目录后按 F5 重试。{exc}"
        self.profile_snapshot = (
            verified
            if self.has_plan and verified and not verified.warning and not snapshot.warning
            else None
        )
        if self.pending_check and snapshot.warning != "正在核对 Codex…":
            # File contents may have changed while the asynchronous host check ran.
            if not self.read_inventory():
                return
        self.rows = [r for r in self.rows if not r.observed]
        self.rows += list(unregistered(self.lib.roots, self.rows, snapshot, self.project))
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
            .elidedText(name, Qt.TextElideMode.ElideMiddle, 100)
            .replace("&", "&&")
        )
        self.project_button.setToolTip(
            f"点击切换 Codex 项目\n{self.project or '尚未选择'}\n"
            f"{snapshot.warning or '已通过本地 skills/list 核对，仅代表当前项目'}"
        )
        self.project_button.setAccessibleDescription(self.project_button.toolTip())
        note = snapshot.warning or f"普通 Codex · 启用 {sum(snapshot.entries.values())} 份"
        self.footer.setText(
            self.footer.fontMetrics().elidedText(note, Qt.TextElideMode.ElideRight, 156)
        )
        self.footer.setToolTip(f"{note}\n{self.lib.folder}")
        self.navigation()
        self.render_preserving_selection()
        if self.scan_error:
            self.note(self.scan_error)
        if snapshot.warning != "正在核对 Codex…":
            if self.pending_check:
                try:
                    self.finish_check(snapshot)
                except Exception as exc:
                    notice(
                        self,
                        "文件已写入，未能完成项目复查",
                        f"{exc}\n请按 F5 刷新，可在操作历史中恢复。",
                    )
                    if self.rows and not self.scan_error:
                        self.start_scan()
            elif self.rows and not self.scan_error:
                self.start_scan()
            # A project can finish loading after its learning page has appeared.
            if self.toolname == "能力进化":
                self.reload_learning()

    def reload_learning(self):
        if self.tool.project != self.project:
            self.evolution()
            return
        try:
            self.tool.reload()
        except Exception as exc:
            notice(self, "未能更新能力进化", exc)

    def show_active_category(self):
        if self.active_category:
            self.categories_area.ensureWidgetVisible(self.active_category, 0, 0)

    def navigation(self):
        for name, (b, symbol) in self.tabs.items():
            selected = (self.toolname or self.view) == name
            b.setObjectName("selected" if selected else "side")
            b.setIcon(icon(symbol, NAV_ACTIVE if selected else NAV_ICON))
            b.style().unpolish(b)
            b.style().polish(b)
        self.active_category = None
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
                "selected" if name == self.category and not self.tool else "side",
            )
            b.setIcon(icon("folder", NAV_ACTIVE if name == self.category else NAV_ICON))
            b.setText(
                "  "
                + b.fontMetrics()
                .elidedText(title, Qt.TextElideMode.ElideRight, 82)
                .replace("&", "&&")
            )
            b.setAccessibleName(f"{title}，{count} 个技能")
            count_label = label(str(count), "categoryCount")
            count_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout = QHBoxLayout(b)
            layout.setContentsMargins(0, 0, 10, 0)
            layout.addStretch()
            layout.addWidget(count_label)
            b.setToolTip(title)
            self.catbox.addWidget(b)
            if name == self.category and not self.tool:
                self.active_category = b
                QTimer.singleShot(0, b, self.show_active_category)
        self.catbox.addStretch()
        self.size_navigation()
        self.cat_edit.setVisible(bool(self.category))
        self.cat_delete.setVisible(bool(self.category))

    def navigate(self, view, category=None):
        if view == self.toolname:
            return
        if self.tool and view == self.view and category is None:
            self.leave_tool()
            return
        if not self.leave_tool():
            return
        if view == "当前项目" and not self.project:
            self.choose_project()
            if not self.project:
                return
        if view == "项目方案":
            self.projects()
            return
        if view == "能力进化":
            self.evolution()
            return
        if view == "团队技能":
            self.team()
            return
        if view == "技能诊断":
            self.diagnostics()
            return
        if view == "发现技能":
            self.install(True)
            return
        if view == "操作历史":
            self.view_history()
            return
        self.view = view
        self.distribution.blockSignals(True)
        self.distribution.setCurrentIndex(0)
        self.distribution.blockSignals(False)
        self.reset_search(category)

    def reset_search(self, category=None):
        self.category = category
        self.scope = ALL
        self.picked = None
        self.chosen_issue = None
        for combo in (self.origin, self.root, self.state_filter):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.navigation()
        if self.search.text():
            self.search.clear()  # Also resets Qt's built-in clear action and calls render.
        else:
            self.render()

    def in_view(self, row: Row):
        if self.view == "我的技能":
            return personal(row)
        if self.view == "当前项目":
            return any(p in self.snapshot.entries for p in self.sources[row.key].locations.values())
        if self.view == "已启用":
            return "已启用" in self.sources[row.key].states.values()
        if self.view == "插件缓存":
            return plugin_path(row.folder) is not None and self.sources[row.key].summary != "已启用"
        if self.view == "我的收藏":
            return row.favorite
        if self.view == "可用更新":
            return row.key in self.offers
        if self.view == "待同步":
            if self.distribution.currentIndex():
                return row.managed and bool(self.writable_ids.difference(row.targets))
            return row.needs_sync()
        return True

    def matches(self, r: Row):
        source = self.sources[r.key]
        rid = self.root.currentData()
        if self.distributing and rid:
            if rid not in self.writable_ids or rid in r.targets:
                return False
            rid = None
        if not self.in_view(r) or (rid and rid not in r.targets):
            return False
        if self.view == "当前项目" and rid and source.locations[rid] not in self.snapshot.entries:
            return False
        if self.view == "待同步" and not self.distribution.currentIndex() and not r.needs_sync(rid):
            return False
        if self.view == "已启用" and (
            (rid and source.states[rid] != "已启用")
            or self.state_filter.currentText() not in ("全部状态", "已启用")
        ):
            return False
        if self.state_filter.currentIndex():
            states = [source.states[rid]] if rid else list(source.states.values()) or ["仅仓库"]
            if self.view == "当前项目" and not rid:
                states = [
                    self.snapshot.status(p)
                    for p in source.locations.values()
                    if p in self.snapshot.entries
                ]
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

    @property
    def distributing(self):
        return self.view == "待同步" and self.distribution.currentIndex() == 1

    def visible_locations(self, row):
        """A managed row may span more installations than the current filter includes."""
        source = self.sources[row.key]
        rid = None if self.distributing else self.root.currentData()
        state = self.state_filter.currentText() if self.state_filter.currentIndex() else None
        return {
            key: path
            for key, path in source.locations.items()
            if (not rid or rid == key)
            and (self.view != "当前项目" or path in self.snapshot.entries)
            and (self.view != "已启用" or source.states[key] == "已启用")
            and (not state or source.states[key] == state)
        }

    def visible_findings(self, rows):
        paths = {
            path
            for r in rows
            for path in (
                self.visible_locations(r).values() if self.sources[r.key].locations else [r.folder]
            )
        }
        return self.findings.for_rows(rows, paths=paths)

    def render(self, *_):
        self.writable_ids = set(writable(self.lib))
        self.root.blockSignals(True)
        self.root.setItemText(0, "全部目标" if self.distributing else "全部平台")
        self.root.setAccessibleName("按分发目标筛选" if self.distributing else "按平台筛选")
        self.root.blockSignals(False)
        matches = [r for r in self.rows if self.matches(r)]
        groups = list(group_rows(matches).values())
        findings = {g[0].key: self.visible_findings(g) for g in groups}

        def bucket(g):
            return status(findings[g[0].key])

        def order(g):
            issues = findings[g[0].key]
            return issue_order(self.findings.report, issues[0])[:5] if issues else (4,)

        if self.view in ("我的技能", "当前项目"):
            groups.sort(key=order)
        by_scope = {
            ALL: groups,
            COPIES: [g for g in groups if len(g) > 1],
            WORK: [g for g in groups if bucket(g) == WORK],
            ADVICE: [g for g in groups if bucket(g) == ADVICE],
        }
        scanning = bool(self.rows and not self.findings.report and not self.scan_error)
        self.result_link.setVisible(
            self.repaired_scope == (self.project or self.lib.folder, self.lib.rev)
            and bool(self.findings.report)
        )
        for name, b in self.filters.items():
            waiting = (scanning or self.scan_error) and name in (WORK, ADVICE)
            number = "…" if waiting else str(len(by_scope[name]))
            b.setText(f"{name}  {number}")
            b.setChecked(self.scope == name)
            b.setEnabled(not waiting)
        self.filters[WORK].setIcon(icon("alert", AMBER) if by_scope[WORK] else QIcon())
        self.scan_status.setText(
            "检查未完成" if self.scan_error else "正在检查…" if scanning else "技能体检"
        )
        self.scan_status.setToolTip(self.scan_error or "按项目检查文件、依赖和启用冲突")
        self.scan_status.setVisible(bool(self.rows and (scanning or self.scan_error)))
        self.groups = by_scope[self.scope]
        # Only the display is grouped. Selection and writes retain the individual keys.
        self.filtered = [group[0] for group in self.groups]
        self.distribution.setVisible(self.view == "待同步")
        self.update_context(scanning)
        title = "同步与分发" if self.view == "待同步" else self.view
        if self.category is not None:
            title = self.category or "未分类"
        self.heading.setText(
            self.heading.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 198)
        )
        self.heading.setToolTip(title)
        self.heading.setAccessibleName(title)
        count = sum(map(len, self.groups))
        self.number.setText(str(len(self.groups)))
        self.number.setVisible(bool(self.rows))
        if not self.tool:
            self.setWindowTitle(
                f"Skill Manager {__version__}  ·  {self.heading.text()} ({len(self.filtered)})  ·  {self.footer.text()}"
            )
        self.number.setToolTip(f"当前显示 {len(self.groups)} 个技能，合计 {count} 份来源")
        priority = self.view in ("我的技能", "当前项目") and self.scope == ALL
        message = f"共 {count} 份来源"
        if count > len(self.filtered):
            message += "    同名来源已合并"
        if priority and by_scope[WORK] and not scanning and not self.scan_error:
            message += "    待处理项优先"
        self.note(message if self.rows else "")
        self.search_bar.setVisible(bool(self.rows))
        self.density_toggle.setEnabled(bool(self.rows))
        self.filter_toggle.setEnabled(bool(self.rows))
        filtered = self.scope != ALL or self.category is not None or bool(self.search.text())
        for combo in (self.root, self.origin, self.state_filter):
            active = combo.currentIndex() > 0
            if combo.property("filtered") != active:
                combo.setProperty("filtered", active)
                combo.style().unpolish(combo)
                combo.style().polish(combo)
            filtered |= active
        self.reset_filters.setEnabled(filtered)
        self.reset_filters.setVisible(filtered)
        self.update_filter_bar()
        self.all.setChecked(False)
        self.grid.blockSignals(True)
        # Reset Qt's index-widget bookkeeping too. Removing rows alone can leave old
        # button addresses registered as editors and clear the row on a focus change.
        self.grid.clearContents()
        self.layout_preview()
        headers = ["", "", "技能名称", "分类", "来源", "版本", "普通 Codex", "检查结果", ""]
        self.grid.setColumnCount(len(headers))
        self.grid.setHorizontalHeaderLabels(headers)
        self.grid.horizontalHeaderItem(6).setToolTip(self.state_filter.toolTip())
        header = self.grid.horizontalHeader()
        widths = [34, 30, 0, 78, 118, 87, 91, 124, 35]
        for c, width in enumerate(widths):
            if not width:
                header.setSectionResizeMode(c, header.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(c, header.ResizeMode.Fixed)
                self.grid.setColumnWidth(c, width)
        self.grid.setColumnHidden(3, True)
        self.update_columns()
        self.grid.setRowCount(len(self.groups))
        for i, rows in enumerate(self.groups):
            self.render_group(i, rows, findings[rows[0].key])
        self.grid.clearSelection()
        if self.groups and (not self.compact or self.picked is not None):
            index = next(
                (i for i, g in enumerate(self.groups) if g[0].pkg.name.casefold() == self.picked), 0
            )
            self.grid.setCurrentCell(index, 2)
            if not self.compact:
                self.inspect_row(index)
        else:
            self.grid.setCurrentCell(-1, -1)
        self.grid.blockSignals(False)
        self.more_actions.setVisible(bool(self.groups))
        self.more_actions.setEnabled(self.grid.currentRow() >= 0)
        self.empty.setVisible(not self.filtered)
        self.grid.setVisible(bool(self.filtered))
        initial = not self.rows
        no_personal = (
            self.view == "我的技能"
            and not initial
            and self.category is None
            and self.scope == ALL
            and not any(personal(r) for r in self.rows)
        )
        self.empty_name.setText(
            "从一个技能目录开始"
            if initial
            else "暂无待更新技能"
            if self.view == "可用更新"
            else "没有匹配的技能"
        )
        if no_personal:
            self.empty_name.setText("尚未发现个人技能")
            hint = f"已发现 {len(self.rows)} 份其他来源。可以扫描项目目录，或从「全部技能」查看。"
        elif initial:
            hint = "扫描项目或添加已有技能目录，也可以从 GitHub、ZIP 和文件夹安装。"
            if self.lib.recovery_warnings:
                self.empty_name.setText("请先核对文件操作")
                hint = "打开上方「查看完整路径」，核对原件和目标。等待其他窗口完成后按 F5 刷新。"
            elif self.lib.errors:
                self.empty_name.setText("尚未读到技能")
                hint = "请查看读取或扫描提示，核对目录位置和访问权限后按 F5 刷新。"
        elif self.view == "待同步" and not any(self.in_view(r) for r in self.rows):
            self.empty_name.setText(
                "暂无可分发的技能" if self.distribution.currentIndex() else "暂无待同步的技能"
            )
            hint = (
                "仓库中没有可分发到其他可写目录的技能。"
                if self.distribution.currentIndex()
                else "仅检查已选目标。要增加安装位置，请切换到「可分发到其他平台」。"
            )
        elif self.view == "可用更新":
            if self.offers:
                self.empty_name.setText("没有匹配的更新")
                hint = "清除筛选条件，查看其他可用更新。"
            elif self.update_errors:
                self.empty_name.setText("部分来源未能检查")
                hint = "请核对更新来源后重新检查。已安装的技能保持不变。"
            else:
                hint = "点击「检查更新」读取已记录的来源。"
            if any(r.team_version for r in self.rows):
                hint += " 团队版本请在「团队技能」中核对。"
        elif self.view in ("已启用", "当前项目") and self.snapshot.warning:
            hint = self.snapshot.warning + "   ·   可在左上角选择项目，或按 F5 刷新。"
        else:
            hint = "试试其他分类或调整搜索条件。"
        if self.view in ("当前项目", "已启用") and self.snapshot.warning and not self.filtered:
            self.empty_name.setText("当前项目清单尚未核实")
            hint = self.snapshot.warning + "   ·   可选择其他项目或按 F5 刷新。"
        elif self.scope in (WORK, ADVICE) and not initial:
            self.empty_name.setText(
                "正在检查技能…"
                if scanning
                else "检查未完成"
                if self.scan_error
                else "当前范围没有待处理的技能"
                if self.scope == WORK
                else "当前范围没有优化建议"
            )
            hint = self.scan_error or (
                "检查完成后自动显示结果。"
                if scanning
                else "可切回全部查看，或打开技能体检查看未核实的线索。"
            )
        if initial or no_personal:
            self.empty_icon.setPixmap(icon("logo").pixmap(60, 60))
        else:
            symbol = "search" if filtered else self.tabs[self.view][1]
            self.empty_icon.setPixmap(icon(symbol, TEAL).pixmap(42, 42))
            if self.view == "我的收藏" and not filtered:
                self.empty_name.setText("还没有收藏的技能")
                hint = "点击技能名称旁的星标，或在列表中按 Ctrl + D 收藏。"
        self.empty_hint.setText(hint)
        self.find.setVisible(initial and self.view not in ("当前项目", "已启用"))
        self.start.setVisible(initial and self.view not in ("当前项目", "已启用"))
        self.scan_folder.setVisible(
            no_personal or (initial and self.view in ("我的技能", "当前项目", "已启用"))
        )
        self.browse_enabled.setVisible(no_personal and any(self.snapshot.entries.values()))
        self.clear.setVisible(not initial and not no_personal and filtered)
        self.selection()

    def update_context(self, scanning):
        self.context.setVisible(
            self.view in ("我的技能", "当前项目", "已启用", "待同步")
            and (bool(self.rows) or bool(self.project))
        )
        wrap = bool(self.snapshot.warning and self.view != "待同步")
        self.context_text.setWordWrap(wrap)
        self.context.layout().setStretch(0, int(wrap))
        self.context.layout().setStretch(3, int(not wrap))
        self.project_work.hide()
        self.check_profile.hide()
        if self.view == "待同步":
            self.context_text.setText(
                "仅列出可增加安装位置的仓库技能。勾选后选择「同步」指定目标。"
                if self.distribution.currentIndex()
                else "只显示已选目标中缺失、被修改或需检查的副本。未选的目录无需同步。"
            )
            return
        if self.snapshot.warning:
            self.context_text.setText(
                f"{self.snapshot.warning}   ·   文件检查与项目启用状态分开显示"
            )
            return
        tally = sum(self.snapshot.entries.values())
        scope = "个人目录、项目与本地仓库" if self.view == "我的技能" else "当前项目清单"
        text = scope
        if self.view != "我的技能" or self.has_plan or self.height() < 680:
            text += f"    ·    普通 Codex 启用 {tally} 份"
        if self.has_plan:
            text += (
                f"    ·    启动方案启用 {sum(self.profile_snapshot.entries.values())} 份"
                if self.profile_snapshot
                else "    ·    已保存方案待核对"
            )
            self.check_profile.setText("查看方案诊断" if self.profile_snapshot else "核对启动方案")
            self.check_profile.show()
        self.context_text.setText(text)
        if self.view == "我的技能" and not scanning and self.findings.report:
            work = {
                r.pkg.name.casefold()
                for r in self.rows
                if "已启用" in self.sources[r.key].states.values()
                and status(self.findings.for_rows([r], {"已启用"})) == WORK
            }
            self.project_work.setText(f"查看项目问题  {len(work)}")
            self.project_work.setVisible(bool(work))

    def render_group(self, i, rows, issues):
        row = rows[0]
        sources = [self.sources[r.key] for r in rows]
        all_rows = self.by_name[row.pkg.name.casefold()]
        tip = "\n\n".join(self.sources[r.key].info for r in all_rows)
        checkbox = cell(self.grid, i, 0, "", check=False)
        checkbox.setData(
            Qt.ItemDataRole.AccessibleTextRole, f"勾选 {row.pkg.name} 的 {len(rows)} 份来源"
        )
        fav = button("", partial(self.favorite, rows), "quiet")
        fav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        starred = all(r.favorite for r in rows)
        fav.setIcon(icon("star", "#ca8509" if starred else "#a5b4c2"))
        fav.setAccessibleName(
            ("取消收藏" if starred else "收藏") + f" {row.pkg.name} 的 {len(rows)} 份来源"
        )
        fav.setToolTip(fav.accessibleName() + "    Ctrl+D")
        if any(r.observed for r in rows):
            fav.setEnabled(False)
            fav.setToolTip("包含未登记的只读来源，请先登记目录再整理资料")
        self.grid.setCellWidget(i, 1, fav)
        item = cell(self.grid, i, 2, row.pkg.name)
        item.setData(Qt.ItemDataRole.UserRole, row.pkg)
        item.setData(Qt.ItemDataRole.UserRole + 1, len(rows))
        if len(rows) > 1:
            subtitle = f"{len(rows)} 份来源"
            paths = self.snapshot.named(row.pkg.name)
            if paths and not self.snapshot.warning:
                subtitle += f"   ·   普通启用 {sum(self.snapshot.entries[p] for p in paths)} 份"
                if self.profile_snapshot:
                    active = self.profile_snapshot
                    subtitle += f"   ·   方案启用 {sum(active.entries[p] for p in active.named(row.pkg.name))} 份"
            item.setData(Qt.ItemDataRole.UserRole + 2, subtitle)
        item.setToolTip(f"{row.pkg.name}\n{row.pkg.description}\n\n{tip}")
        categories = {r.category or "未分类" for r in rows}
        cell(self.grid, i, 3, next(iter(categories)) if len(categories) == 1 else "多个分类", MUTED)
        locations = {r.key: self.visible_locations(r) for r in rows}
        title = "、".join(sources[0].platforms[k] for k in locations[row.key]) or sources[0].title
        if len(rows) > 1:
            title = f"{len(rows)} 份来源"
        if len(rows) < len(all_rows):
            title += f"  +{len(all_rows) - len(rows)}"
        cell(self.grid, i, 4, title, TEAL if len(all_rows) > 1 else MUTED).setToolTip(tip)
        versions = list(dict.fromkeys(s.version for s in sources))
        version = versions[0]
        if any(
            problem for r in rows for k, (_, problem) in r.copies.items() if k in locations[r.key]
        ):
            version = "副本待核对"
        elif len(versions) > 1:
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
        rid = None if self.distributing else self.root.currentData()
        state = status_summary(
            value
            for s in sources
            for value in ([s.states[rid]] if rid else list(s.states.values()) or ["仅仓库"])
        )
        if self.view == "已启用":
            state = "已启用"
        elif self.view == "当前项目" and not self.state_filter.currentIndex():
            state = status_summary(
                self.snapshot.status(p)
                for s in sources
                for k, p in s.locations.items()
                if p in self.snapshot.entries and (not rid or k == rid)
            )
        elif self.state_filter.currentIndex():
            state = self.state_filter.currentText()
        current = state in ("已启用", "部分启用")
        badge = cell(self.grid, i, 6, state, TEAL if current else MUTED)
        badge.setToolTip(tip)
        problem = next(
            (
                value
                for r in rows
                for k, value in r.status.items()
                if k in locations[r.key] and value not in {"已同步", "原地", "只读"}
            ),
            "",
        )
        update = any(r.key in self.offers for r in rows)
        kinds = {r.kind for r in rows}
        if self.view in ("已启用", "当前项目"):
            problem = ""
        kind = status(issues)
        text = (
            REASONS.get(issues[0].rule, issues[0].title)
            if issues
            else problem or ("可更新" if update else "—")
        )
        result = cell(self.grid, i, 7, text, AMBER if kind == WORK or problem else MUTED)
        result.setToolTip("\n".join(i.title for i in issues) or "、".join(kinds))
        detail = button("", partial(self.inspect_row, i, True), "quiet", "next")
        detail.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        detail.setToolTip("查看检查结果和来源")
        detail.setAccessibleName(detail.toolTip() + " " + row.pkg.name)
        self.grid.setCellWidget(i, 8, detail)

    def size_navigation(self):
        # Reapply heights after polishing the active button as well as after a resize.
        h = self.height()
        small = h < 810
        self.footer.setVisible(h >= 680)
        self.rail.setSpacing(1 if small else 2)
        self.rail.setContentsMargins(12, 11 if small else 20, 12, 8 if small else 12)
        for spacer, pixels in self.nav_gaps:
            spacer.changeSize(0, (pixels + 2) // 3 if h < 680 else pixels)
        self.rail.invalidate()
        height = min(38, max(25, 25 + (h - 630) // 26))
        for b, _ in self.tabs.values():
            b.setFixedHeight(height)
        self.directory.setFixedHeight(height)

    def toggle_filters(self):
        self.update_filter_bar()
        if self.filter_toggle.isChecked():
            self.root.setFocus(Qt.FocusReason.ShortcutFocusReason)
        else:
            self.filter_toggle.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def update_filter_bar(self):
        expanded = self.filter_toggle.isChecked()
        count = 0
        for combo, chip in self.filter_chips.items():
            active = combo.currentIndex() > 0
            combo.setVisible(expanded)
            chip.setVisible(active and not expanded)
            if active:
                count += 1
                value = combo.currentText()
                brief = chip.fontMetrics().elidedText(value, Qt.TextElideMode.ElideMiddle, 115)
                kind = {
                    self.root: "目标" if self.distributing else "平台",
                    self.origin: "来源",
                    self.state_filter: "状态",
                }[combo]
                chip.setText(f"{kind} · {brief.replace('&', '&&')}   ×")
                hint = f"移除{kind}筛选「{value}」"
                chip.setAccessibleName(hint)
                chip.setToolTip(hint)
        self.filter_toggle.setText(f"筛选  {count}" if count else "筛选")
        self.filter_toggle.setIcon(icon("filter", TEAL if count or expanded else MUTED))
        self.fold_filters.setVisible(expanded)
        self.filter_bar.setVisible(bool(self.rows and (expanded or count)))

    def toggle_density(self):
        self.dense = self.density_toggle.isChecked()
        self.density_toggle.setIcon(icon("density", TEAL if self.dense else MUTED))
        action = "切换为双行列表" if self.dense else "切换为单行列表"
        self.density_toggle.setToolTip(action + "    Ctrl+Shift+L")
        self.size_rows()

    def size_rows(self):
        self.density_toggle.setText("紧凑" if self.width() >= 1100 else "")
        self.search.setPlaceholderText(
            "搜索技能、版本、来源或标签" if self.width() >= 1100 else "搜索技能"
        )
        height = 38 if self.dense else 54 if self.height() < 700 else 58
        set_row_height(self.grid, height)

    def toggle_preview(self):
        if self.narrow or not self.groups:
            return
        self.preview_enabled = not self.preview_enabled
        self.layout_preview()
        if not self.compact:
            self.ensure_preview()

    def ensure_preview(self):
        if self.groups:
            if self.grid.currentRow() < 0:
                self.grid.setCurrentCell(0, 2)
            self.inspect_row(self.grid.currentRow())

    def layout_preview(self):
        self.narrow = self.width() < 1140
        self.compact = self.narrow or not self.preview_enabled
        self.preview_toggle.setVisible(not self.narrow)
        self.preview_toggle.setEnabled(bool(self.groups))
        self.preview_toggle.setChecked(self.preview_enabled)
        text = "收起详情栏" if self.preview_enabled else "展开详情栏"
        self.preview_toggle.setToolTip(text + "    Ctrl+Shift+D")
        self.preview_toggle.setIcon(icon("preview", TEAL if self.preview_enabled else MUTED))
        self.inspector.setVisible(bool(self.groups) and not self.compact)

    def update_columns(self):
        # Reserve room for the two-line skill name before showing optional metadata.
        width = self.grid.width() - (35 if self.compact else 0)
        self.grid.setColumnHidden(4, width < 835)
        self.grid.setColumnHidden(5, width < 646)
        self.grid.setColumnHidden(8, not self.compact)

    def eventFilter(self, watched, event):
        if watched is getattr(self, "grid", None):
            if event.type() == QEvent.Type.Resize:
                self.update_columns()
            # QTableWidget handles Copy itself before application shortcuts.
            elif event.type() == QEvent.Type.KeyPress and event.matches(
                QKeySequence.StandardKey.Copy
            ):
                self.grid_key("Ctrl+C")
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "narrow"):
            return
        self.size_navigation()
        small = self.height() < 700
        self.page_layout.setSpacing(8 if small else 12)
        self.page_layout.setContentsMargins(
            20 if self.width() < 1100 else 26,
            14 if small else 22,
            20 if self.width() < 1100 else 24,
            8 if small else 12,
        )
        self.size_rows()
        if (event.oldSize().height() < 680) != (self.height() < 680):
            self.update_context(
                bool(self.rows and not self.findings.report and not self.scan_error)
            )
        if self.narrow != (self.width() < 1140):
            self.layout_preview()
            self.update_columns()
            if not self.compact:
                self.ensure_preview()

    def selected(self):
        return [r for i in checked(self.grid) for r in self.groups[i]]

    def selection(self, item=None):
        # Clicking a native check indicator may toggle it without moving the current cell.
        if item is not None and item.column() == 0 and item.row() != self.grid.currentRow():
            self.grid.setCurrentCell(item.row(), 0)
        rows = self.selected()
        groups = group_rows(rows)
        self.all.sync(len(groups), len(self.groups))
        self.all.setVisible(bool(self.groups))
        self.batch.setVisible(bool(rows))
        if rows and item is not None:
            self.list_area.activate()
            self.grid.scrollToItem(item)
        self.summary.setText(f"已选 {len(groups)} 项 · {len(rows)} 份")
        editable = bool(rows) and all(any(not r.readonly for r in g) for g in groups.values())
        self.batch_cat.setEnabled(bool(rows) and not any(r.observed for r in rows))
        self.batch_sync.setEnabled(editable)
        self.batch_remove.setEnabled(editable)
        self.batch_update.setVisible(any(r.key in self.offers for r in rows))
        self.all.setEnabled(bool(self.filtered))

    def select_all(self, on):
        mark_visible(self.grid, on)
        self.selection()

    def favorite(self, rows):
        value = not all(r.favorite for r in rows)
        try:
            self.lib.label([r.key for r in rows], favorite=value)
        except Exception as exc:
            notice(self, "收藏未更新", exc)
            return
        for row in rows:
            row.favorite = value
        self.navigation()
        self.render_preserving_selection()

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
        if not self.leave_tool():
            return
        Platforms(self, self.lib).exec()
        self.refresh()

    def install(self, discover=False):
        if not self.leave_tool():
            return
        if ImportPanel(self, self.lib, discover).exec():
            self.refresh()
            self.navigate("我的技能")
            self.note("安装已写入，可在「操作历史」核对")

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
        if not rows:
            return
        dialog = Distribution(self, self.lib, rows)
        if self.distributing:
            destination = self.root.currentData()
            for rid, box in dialog.roots.checks.items():
                box.setChecked(rid == destination)
                box.setEnabled(not all(rid in row.targets for row in rows))
        if dialog.exec():
            self.refresh()
            self.note("同步完成，原始技能已保留")

    def uninstall(self):
        rows = self.choose_sources("卸载")
        if rows and Distribution(self, self.lib, rows, True).exec():
            self.refresh()
            self.note("已卸载。可在「操作历史」中恢复")

    def check(self):
        rows = [r for r in self.rows if r.origin and r.managed and not r.team_version]
        team_count = sum(bool(r.team_version) for r in self.rows)
        team_note = (
            f"另有 {team_count} 项团队技能，请在「团队技能」核对版本。" if team_count else ""
        )
        if not rows:
            notice(
                self,
                "暂无可检查的来源",
                team_note
                or "从文件夹、ZIP 或 Git 安装的技能支持重新读取来源。原地技能不自动追踪上游。",
            )
            return
        try:
            self.offers, self.update_errors = run_busy(
                self, "正在按来源检查更新…", lambda: self.lib.check(rows)
            )
        except Exception as exc:
            self.offers, self.update_errors = {}, [str(exc)]
        self.navigate("可用更新")
        self.note(
            f"检查了 {len(rows)} 项，发现 {len(self.offers)} 项更新，{len(self.update_errors)} 条异常。{team_note}"
        )
        if self.update_errors:
            notice(self, "部分来源未能检查", "\n".join(self.update_errors))

    def update_selected(self):
        if Updates(self, self.lib, self.selected(), self.offers).exec():
            self.refresh()
            self.note("更新完成，旧版本已备份")

    def view_history(self, *, read_only=False, parent=None):
        try:
            history = History(parent or self, self.lib, read_only=read_only)
        except Exception as exc:
            notice(parent or self, "无法读取操作历史", exc)
            return
        if history.exec() and not read_only:
            self.offers.clear()
            self.refresh()
            self.note("恢复已写入，可在「操作历史」核对")

    def view_errors(self):
        blocked = self.lib.recovery_warnings
        panel = Panel(self, "文件操作待核对" if blocked else "扫描提示", 780, 530)
        if blocked:
            panel.box.addWidget(
                label(
                    "请先等其他窗口完成操作，再回到技能库按 F5 刷新。若提示仍在，先备份所有版本，"
                    "保留原件和清单。对照操作历史核实目标，不要覆盖现有文件。",
                    "warn",
                    True,
                )
            )
        messages = list(dict.fromkeys([*blocked, *self.lib.errors]))
        content = "\n\n".join(messages)
        details = text_area(content)
        details.setAccessibleName("完整提示和文件路径")
        panel.box.addWidget(details, 1)

        def copy_all():
            QApplication.clipboard().setText(content)
            copy.setText("已复制全部")

        copy = button("复制全部", copy_all)
        actions = line(copy)
        if blocked:
            actions.addWidget(
                button(
                    "核对操作历史",
                    lambda: self.view_history(read_only=True, parent=panel),
                    "link",
                    "history",
                )
            )
        actions.addStretch()
        actions.addWidget(button("关闭", panel.reject, "primary"))
        panel.box.addLayout(actions)
        panel.exec()

    def new_category(self):
        if not self.leave_tool():
            return
        value = choose_category(self, self.lib)
        if value:
            self.refresh(query=False)

    def edit_category(self):
        self.category = choose_category(self, self.lib, self.category)
        self.refresh(query=False)

    def delete_category(self):
        if confirm(self, "删除此分类？", "分类中的技能会移回未分类，原文件保持不变。", "删除分类"):
            try:
                self.lib.organize(self.category, rename="")
            except Exception as exc:
                notice(self, "分类未删除", exc)
                return
            self.refresh(query=False)
            self.navigate(self.view)

    def batch_category(self):
        rows = self.selected()
        d = Panel(self, "设置分类", 395)
        box = Choice()
        box.setAccessibleName("批量设置分类")
        box.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.addItems(["未分类", *self.lib.state["categories"]])
        d.box.addWidget(
            label(f"本次将修改 {len(group_rows(rows))} 个技能的 {len(rows)} 份来源。", "sub")
        )
        categories = {row.category for row in rows}
        if len(categories) == 1:
            box.setCurrentText(next(iter(categories)) or "未分类")
        else:
            box.setPlaceholderText("多个分类，请选择")
            box.setCurrentIndex(-1)
        d.box.addWidget(box)

        def add():
            name = choose_category(d, self.lib)
            if name:
                box.addItem(name)
                box.setCurrentText(name)

        d.actions("保存分类", extra=button("新分类", add, "", "plus"))
        d.action.setEnabled(box.currentIndex() >= 0)
        box.currentIndexChanged.connect(lambda index: d.action.setEnabled(index >= 0))
        if d.exec() and box.currentIndex() >= 0:
            try:
                self.lib.label(
                    [r.key for r in rows], category=box.currentText() if box.currentIndex() else ""
                )
            except Exception as exc:
                notice(self, "分类未保存", exc)
                return
            self.refresh(query=False)
