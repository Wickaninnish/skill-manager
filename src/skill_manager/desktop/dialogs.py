"""Dialog flows. Filesystem changes are always explicit and previewable."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
)

from skill_manager.library.availability import Snapshot, Source
from skill_manager.library.diagnostics import compare, in_package, render_delta
from skill_manager.library.manager import Library, Row, effective_undos, preview, row_names
from skill_manager.library.packages import linked
from skill_manager.library.paths import long_path
from skill_manager.library.projects import Journal
from skill_manager.library.sources import CATALOGS, Catalog
from skill_manager.library.storage import protected
from skill_manager.library.validation import new_warnings, prepare, receipt

from .library_view import RowSteps, SelectAll, SkillCell
from .widgets import (
    AMBER,
    MUTED,
    TEAL,
    Choice,
    DirectoryChecks,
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
    mark_visible,
    notice,
    run_busy,
    table,
)


def scroll(widget, height=125):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setMaximumHeight(height)
    area.setMinimumHeight(min(90, height))
    return area


def fixed_readonly(path):
    try:
        path = long_path(path)
        return protected(path) or linked(path) or path.resolve() != path
    except (OSError, RuntimeError):
        return True


def writable(library: Library) -> dict:
    return {
        rid: root
        for rid, root in library.roots.items()
        if root["active"]
        and not root["readonly"]
        and long_path(Path(root["path"])).is_dir()
        and not fixed_readonly(Path(root["path"]))
    }


def text_area(value=""):
    area = QPlainTextEdit(value)
    area.setReadOnly(True)
    area.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    return area


def manifest_preview(folder):
    """The selected source can have changed since the scan."""
    path = in_package(folder.absolute(), "SKILL.md")
    if not path or not path.is_file():
        raise ValueError("SKILL.md 不可用或路径已重定向")
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("SKILL.md 超过 1 MB")
    return raw.decode("utf-8-sig")


def check_header(grid, select_all):
    grid.horizontalHeader().setSectionsClickable(False)
    grid.setItemDelegateForColumn(0, SkillCell(grid))
    header = SelectAll(grid)
    header.clicked.connect(select_all)
    bind_row_check(grid)
    return header


def check_selection(grid, all_box, action, item=None):
    if item is not None and item.column() == 0 and item.row() != grid.currentRow():
        grid.setCurrentCell(item.row(), 0)
    visible = sum(not grid.isRowHidden(i) for i in range(grid.rowCount()))
    count = len(checked(grid))
    all_box.setEnabled(visible > 0)
    all_box.sync(count, visible)
    action.setEnabled(count > 0)
    return count, visible


def short_label(text, kind, width):
    widget = label("", kind)
    widget.ensurePolished()
    widget.setText(widget.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, width))
    widget.setToolTip(text)
    widget.setAccessibleName(text)
    return widget


def review(parent, plan):
    before = plan.before.serialize()
    delta = compare(before, plan.predicted.serialize())
    warnings = new_warnings(before, plan.predicted)
    existing = {i["identity"] for i in before["issues"]}
    suggestions = sum(
        i.level == "建议" and i.identity not in existing for i in plan.predicted.issues
    )
    unknown = sum(i.level == "未核实" and i.identity not in existing for i in plan.predicted.issues)
    panel = Panel(parent, "变更前检查", 800, 570)
    panel.box.addWidget(short_label(plan.title, "heading", 730))
    panel.box.addWidget(
        label(
            f"预计新增   严重或警告 {len(warnings)} 条   ·   建议 {suggestions} 条   ·   未核实 {unknown} 条"
            f"      预计不再检出 {len(delta['不再检出'])} 条",
            "warn" if warnings else "scope",
        )
    )
    scope = []
    if plan.pending[3] is not None:
        scope.append(f"将恢复到操作 #{plan.pending[3]} 之前。")
    if plan.title.startswith("卸载 "):
        scope.append(
            "同时移除所选仓库条目和全部关联副本。"
            if isinstance(parent, Distribution) and parent.remove.isChecked()
            else "仅卸载下列位置。已纳入仓库的技能会保留仓库条目。"
        )
    contents = "\n".join([plan.title, *scope, *plan.details]) + "\n\n" + render_delta(delta)
    preview = text_area(contents)
    preview.setAccessibleName("变更路径与预计影响")
    if plan.goals:
        files = Choice()
        files.setAccessibleName("查看补齐文件的内容")
        files.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        files.addItem("全部文件与预计影响")
        for goal in plan.goals:
            files.addItem(f"{plan.before.units[goal.uid].name}  ·  {goal.issue.missing}")

        def show_file(index):
            if not index:
                preview.setPlainText(contents)
                return
            goal = plan.goals[index - 1]
            unit = plan.predicted.units[goal.uid]
            try:
                path = in_package(unit.source, goal.issue.missing)
                if not path:
                    raise ValueError("文件路径不可用")
                with path.open("rb") as stream:
                    data = stream.read(16384)
                text = data.decode("utf-8-sig") if b"\x00" not in data else "二进制文件"
            except UnicodeError:
                text = "非 UTF-8 文本或二进制文件，请在来源目录核对。"
            except (ValueError, OSError) as exc:
                text = str(exc)
            preview.setPlainText(
                f"来源  {plan.before.units[goal.donor].path}\n目标  {unit.path}\n"
                f"文件  {goal.issue.missing}  ·  预览前 16 KB\n\n{text}"
            )

        files.currentIndexChanged.connect(show_file)
        bar = line(label("查看内容"), files)
        bar.setStretch(1, 1)
        panel.box.addLayout(bar)
    panel.box.addWidget(preview, 1)
    panel.box.addWidget(
        label(
            "请确认来源可信。仅补齐所列文件，整批备份并逐项验证，可在「操作历史」整批恢复。"
            if plan.goals
            else "确认后备份原件并复查文件。结果可在「技能体检 → 变更验证」查看。",
            "sub",
            True,
        )
    )
    if plan.goals:
        panel.actions(f"确认补齐 {len(plan.goals)} 个文件")
    elif plan.title.startswith("卸载 "):
        panel.actions("确认卸载并验证", kind="danger")
    elif plan.title.startswith("撤销 "):
        panel.actions("确认恢复并验证")
    else:
        panel.actions("确认并验证")
    if plan.client_conflicts:
        ack = QCheckBox("已核对同名版本的来源，仍保留所选位置")
        panel.box.insertWidget(panel.box.count() - 1, ack)
        panel.action.setEnabled(False)
        ack.toggled.connect(panel.action.setEnabled)
    return panel.exec()


def perform(parent, action, *args, guard=None, **kwargs):
    window = parent
    while window.parent() is not None:
        window = window.parent()
    lib = parent.lib
    project = getattr(window, "project", None)
    snapshot = getattr(window, "snapshot", Snapshot())
    if getattr(window, "pending_check", None):
        notice(parent, "上一批变更正在验证", "请等项目清单回读完成，再提交下一批变更。")
        return False
    plan = run_busy(
        parent,
        "正在检查变更影响…",
        lambda: prepare(lib, snapshot, project, action, *args, **kwargs),
    )
    if plan is None:
        notice(parent, "没有变化", "选中的来源与目标已一致。")
        return False
    return confirm_plan(parent, window, plan, guard=guard)


def confirm_plan(parent, window, plan, *, guard=None):
    """One review, commit and receipt path for both personal and team operations."""
    lib = window.lib
    project = plan.before.project
    if getattr(window, "pending_check", None):
        notice(parent, "上一批变更正在验证", "请等项目清单回读完成，再提交下一批变更。")
        return False
    if not review(parent, plan):
        return False
    if guard:
        run_busy(parent, "正在重新核对变更依据…", guard)
    current_project = getattr(window, "project", None)
    current_snapshot = getattr(window, "snapshot", Snapshot())
    before_write = lib.rev
    try:
        actual = run_busy(
            parent,
            "正在备份、写入并核验文件…",
            lambda: plan.apply(lib, current_snapshot, current_project),
        )
        result = receipt(plan, actual)
        if project:
            result["warning"] = "项目启用状态待 Codex 回读。"
            for item in result.get("verification", []):
                item["state"] = "待回读"
            record_id = Journal(lib.folder, project).record(result)
            window.pending_check = (project, plan, record_id)
        else:
            Journal(lib.folder, lib.folder).record(result)
        if plan.goals:
            window.verification_ready.emit(project, actual, result, bool(project))
        if any(
            result["unexpected"][key] for key in ("新增来源", "移除来源", "内容变化", "新增问题")
        ):
            notice(parent, "写入完成，验证结果与预览存在差异", render_delta(result["unexpected"]))
    except Exception as exc:
        if lib.rev == before_write:
            raise
        notice(parent, "变更已写入，复查未完成", f"{exc}\n请刷新检查，可在操作历史中恢复。")
    return True


def choose_category(parent, lib, current=""):
    name, ok = QInputDialog.getText(parent, "管理分类", "分类名称", text=current)
    if ok and name.strip() != current:
        if not name.strip():
            notice(parent, "分类未保存", "请输入分类名称。")
            return current
        try:
            lib.organize(current, rename=name) if current else lib.organize(name)
            return name.strip()
        except Exception as exc:
            notice(parent, "分类未保存", exc)
    return current


def dialog_search(panel, grid, hint):
    search = Search()
    search.setPlaceholderText(hint)
    search.setAccessibleName(hint)
    search.bind_results(grid)

    def focus():
        if search.isVisible() and search.isEnabled():
            search.setFocus(Qt.FocusReason.ShortcutFocusReason)
            search.selectAll()

    QShortcut(QKeySequence("Ctrl+K"), panel, activated=focus)
    return search


class RecordFilter:
    """Keep row numbers and the actions bound to their original records."""

    def __init__(self, panel, grid, hint, empty_title, empty_hint, details=None):
        self.grid = grid
        self.details = details
        self.search = dialog_search(panel, grid, hint)
        self.count = label("", "sub")
        panel.box.addLayout(line(self.search, self.count))
        panel.box.addWidget(grid, 1)
        self.empty = EmptyMessage("search", empty_title, empty_hint)
        self.missing = EmptyMessage("search", "没有匹配的记录", "换个关键词，或清除搜索查看全部。")
        panel.box.addWidget(self.empty, 1)
        panel.box.addWidget(self.missing, 1)
        self.keys = []
        self.search.textChanged.connect(self.apply)

    def refresh(self, keys):
        self.keys = [key.casefold() for key in keys]
        self.search.setVisible(bool(self.keys))
        self.count.setVisible(bool(self.keys))
        self.empty.setVisible(not self.keys)
        if not self.keys:
            self.search.clear()
        self.apply()

    def apply(self):
        words = self.search.text().casefold().split()
        visible = []
        for row, key in enumerate(self.keys):
            match = all(word in key for word in words)
            self.grid.setRowHidden(row, not match)
            if match:
                visible.append(row)
        self.grid.setVisible(bool(visible))
        self.missing.setVisible(bool(self.keys) and not visible)
        self.count.setText(f"{len(visible)} / {len(self.keys)} 项")
        if self.details is not None:
            self.details.setVisible(bool(visible))
        if self.grid.currentRow() not in visible:
            self.grid.setCurrentCell(visible[0] if visible else -1, 0 if visible else -1)
        if visible:
            self.grid.doItemsLayout()
            self.grid.scrollToItem(self.grid.item(self.grid.currentRow(), 1))


class Platforms(Panel):
    def __init__(self, parent, lib):
        super().__init__(parent, "平台目录", 860, 520)
        self.lib = lib
        self.box.addWidget(
            label(
                "每行代表一个磁盘位置。同一目录可能被多个平台读取。停用仅隐藏原地技能，原文件会保留。",
                "muted",
                True,
            )
        )
        self.grid = table(["名称", "技能目录", "权限", "状态", ""], [138, 0, 100, 70, 86])
        self.grid.setAccessibleName("平台目录与权限")
        self.grid.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.records = RecordFilter(
            self,
            self.grid,
            "搜索名称、目录、权限或状态",
            "尚未登记目录",
            "扫描用户目录或项目，或手动添加存放技能的文件夹。",
        )
        self.status = label("", "sub", True)
        self.box.addWidget(self.status)
        self.box.addLayout(
            line(
                button("扫描用户目录", lambda: self.scan(None), "", "sync"),
                button("扫描项目…", self.project),
                button("添加目录…", self.add, "", "plus"),
                button("核对客户端…", self.probe),
                None,
                button("完成", self.accept, "primary"),
            )
        )
        self.render()

    def probe(self):
        from .platform_check import ClientCheck

        ClientCheck(self, self.lib, getattr(self.parent(), "project", None)).exec()

    def render(self):
        self.grid.setRowCount(0)
        self.status.clear()
        for i, (rid, root) in enumerate(self.lib.roots.items()):
            self.grid.insertRow(i)
            cell(self.grid, i, 0, root["name"])
            cell(self.grid, i, 1, root["path"], MUTED)
            readonly = root["readonly"] or fixed_readonly(Path(root["path"]))
            cell(
                self.grid,
                i,
                2,
                "只读" if readonly else "可管理",
                MUTED if readonly else TEAL,
            )
            online = long_path(Path(root["path"])).is_dir()
            cell(
                self.grid,
                i,
                3,
                ("已启用" if online else "离线") if root["active"] else "已停用",
                TEAL if root["active"] and online else AMBER,
            )
            settings = button("设置", lambda key=rid: self.edit(key), "link")
            settings.setAccessibleName(f"设置 {root['name']} 的目录权限")
            self.grid.setCellWidget(i, 4, settings)
        self.records.refresh(
            " ".join(self.grid.item(row, col).text() for col in range(4))
            for row in range(self.grid.rowCount())
        )

    def edit(self, rid):
        root = self.lib.roots[rid]
        d = Panel(self, root["name"], 470)
        d.box.addWidget(label(root["path"], "muted", True))
        active = QCheckBox("启用此目录")
        ro = QCheckBox("仅查看，不允许写入")
        active.setChecked(root["active"])
        ro.setChecked(root["readonly"])
        d.box.addWidget(active)
        d.box.addWidget(ro)
        if fixed_readonly(Path(root["path"])):
            ro.setChecked(True)
            ro.setEnabled(False)
            d.box.addWidget(label("系统、插件和重定向目录仅可查看。", "sub", True))
        d.actions("保存")
        if d.exec():
            try:
                self.lib.configure(rid, active=active.isChecked(), readonly=ro.isChecked())
                self.render()
                self.status.setText(f"已保存 {root['name']} 的目录设置。")
            except Exception as exc:
                notice(self, "设置未保存", exc)

    def scan(self, project):
        before = len(self.lib.roots)
        prior = len(self.lib.errors)
        try:
            self.lib.discover(self.parent().home, project)
            self.render()
            self.status.setText(
                f"扫描完成，新增 {len(self.lib.roots) - before} 个目录，现有 {len(self.lib.roots)} 个。"
            )
            if len(self.lib.errors) > prior:
                notice(self, "部分目录未登记", "\n".join(self.lib.errors[prior:]))
        except Exception as exc:
            self.render()
            notice(self, "扫描未完成", exc)

    def project(self):
        path = QFileDialog.getExistingDirectory(self, "选择项目根目录")
        if path:
            self.scan(Path(path))

    def add(self):
        path = QFileDialog.getExistingDirectory(self, "选择存放各个技能包的目录")
        if not path:
            return
        d = Panel(self, "添加平台目录", 490)
        d.box.addWidget(label(path, "muted", True))
        edit = QLineEdit()
        edit.setAccessibleName("平台或项目名称")
        edit.setPlaceholderText("平台或项目名称，例如 Claude Code")
        d.box.addWidget(edit)
        ro = QCheckBox("仅查看")
        d.box.addWidget(ro)
        if fixed_readonly(Path(path)):
            ro.setChecked(True)
            ro.setEnabled(False)
            d.box.addWidget(label("系统、插件和重定向目录仅可查看。", "sub", True))
        d.actions("添加")
        d.action.setEnabled(False)
        edit.textChanged.connect(lambda text: d.action.setEnabled(bool(text.strip())))
        if d.exec():
            try:
                before = len(self.lib.roots)
                self.lib.register(edit.text(), Path(path), readonly=ro.isChecked())
                if len(self.lib.roots) == before:
                    notice(self, "目录已存在", "可在对应行选择「设置」重新启用。")
                self.render()
                if len(self.lib.roots) > before:
                    self.status.setText(f"已添加 {edit.text().strip()}。")
            except Exception as exc:
                notice(self, "未添加目录", exc)


class ImportPanel(Panel):
    def __init__(self, parent, lib, discover=False):
        super().__init__(parent, "发现技能" if discover else "安装技能", 870, 690)
        self.lib = lib
        self.catalog = None
        self.path = QLineEdit()
        self.path.setAccessibleName("技能包来源路径或地址")
        self.path.setPlaceholderText(
            "本地技能目录、ZIP 路径、GitHub 仓库 / 子目录或 HTTPS Git 地址"
        )
        self.path.returnPressed.connect(self.load)
        self.box.addLayout(
            line(
                self.path,
                button("文件夹", lambda: self.browse(False), "", "folder"),
                button("ZIP", lambda: self.browse(True)),
                button("读取来源", self.load, "primary"),
            )
        )
        self.box.addLayout(
            line(
                label("公开技能库", "muted"),
                *[
                    button(name, lambda url=url: self.fill(url), "link")
                    for name, url in CATALOGS.items()
                ],
                None,
                label("仅在读取远程来源时联网", "sub"),
            )
        )
        self.grid = table(["", "名称", "版本", "说明"], [35, 190, 80, 0], 38)
        self.search = dialog_search(self, self.grid, "搜索来源中的技能")
        self.search.textChanged.connect(self.search_rows)
        self.box.addWidget(self.search)
        self.all = check_header(self.grid, self.select_all)
        self.all.setToolTip("仅勾选当前结果，筛选隐藏的技能会取消勾选。")
        self.grid.setAccessibleName("可安装的技能，按空格勾选当前行")
        self.grid.itemChanged.connect(self.count)
        self.grid.currentCellChanged.connect(self.show_package)
        self.grid.setMinimumWidth(395)
        self.details = text_area()
        self.details.setAccessibleName("所选来源的技能指令预览")
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        split.addWidget(self.grid)
        split.addWidget(self.details)
        split.handle(1).setToolTip("拖动调整列表和预览的宽度")
        split.setSizes([530, 270])
        self.preview = split
        self.box.addWidget(split, 1)
        self.welcome = EmptyMessage(
            "upload",
            "将技能文件夹、ZIP 或 SKILL.md 拖到这里",
            "也可以选择上方的公开技能库。读取后先预览内容，确认后才安装。",
        )
        self.welcome.setObjectName("start")
        self.welcome.setAcceptDrops(True)
        self.welcome.installEventFilter(self)
        self.box.addWidget(self.welcome, 1)
        self.status = label("", "sub", True)
        self.box.addWidget(self.status)
        self.box.addWidget(label("同步位置（可多选，不选则仅保存至本地仓库）", "heading"))
        self.roots = DirectoryChecks(writable(lib))
        self.box.addWidget(scroll(self.roots, 98))
        self.actions("安装所选", self.install, label("只安装信任的来源。不会运行包内脚本。", "sub"))
        self.action.setEnabled(False)
        self.search.setEnabled(False)
        self.all.setEnabled(False)
        self.path.textChanged.connect(self.change_source)
        self.finished.connect(self.release)
        self.show_preview(False)

    def eventFilter(self, watched, event):
        if watched is getattr(self, "welcome", None):
            kind = event.type()
            if kind == QEvent.Type.DragMove:
                if event.possibleActions() & Qt.DropAction.CopyAction:
                    event.setDropAction(Qt.DropAction.CopyAction)
                    event.accept()
                else:
                    event.ignore()
                return True
            if kind in (QEvent.Type.DragEnter, QEvent.Type.DragLeave, QEvent.Type.Drop):
                if kind != QEvent.Type.DragLeave:
                    urls = event.mimeData().urls()
                    if (
                        len(urls) != 1
                        or not urls[0].isLocalFile()
                        or urls[0].host()
                        or not event.possibleActions() & Qt.DropAction.CopyAction
                    ):
                        event.ignore()
                        return True
                    path = Path(urls[0].toLocalFile())
                    if not path.is_absolute() or not (
                        path.suffix.casefold() == ".zip"
                        or path.name.casefold() == "skill.md"
                        or long_path(path).is_dir()
                    ):
                        event.ignore()
                        return True
                    # Never tell Explorer to move the original, even with Shift held.
                    event.setDropAction(Qt.DropAction.CopyAction)
                    event.accept()
                    if kind == QEvent.Type.Drop:
                        QTimer.singleShot(0, self, lambda: self.fill(str(path)))
                self.welcome.setProperty("receiving", kind == QEvent.Type.DragEnter)
                self.welcome.style().unpolish(self.welcome)
                self.welcome.style().polish(self.welcome)
                self.welcome.update()
                return True
        return super().eventFilter(watched, event)

    def show_preview(self, loaded):
        self.welcome.setVisible(not loaded)
        self.preview.setVisible(loaded)
        self.all.setVisible(loaded)
        self.search.setVisible(loaded)
        self.status.setVisible(loaded or bool(self.status.text()))

    def change_source(self):
        self.reset_list()
        for box in self.roots.checks.values():
            box.setChecked(False)

    def release(self, *_):
        if self.catalog:
            self.catalog.close()
            self.catalog = None

    def reset_list(self):
        self.release()
        self.grid.setRowCount(0)
        self.details.setPlainText("读取来源后可在这里查看 SKILL.md。")
        self.search.clear()
        self.search.setEnabled(False)
        self.all.sync(0, 0)
        self.all.setEnabled(False)
        self.action.setEnabled(False)
        self.status.setText("点击「读取来源」预览技能包" if self.path.text().strip() else "")
        self.show_preview(False)

    def browse(self, archive):
        path = (
            QFileDialog.getOpenFileName(self, "选择 ZIP", filter="ZIP (*.zip)")[0]
            if archive
            else QFileDialog.getExistingDirectory(self, "选择技能包或包含多个技能的目录")
        )
        if path:
            self.fill(path)

    def fill(self, path):
        self.path.setText(path)
        self.load()

    def load(self):
        self.reset_list()
        location = self.path.text().strip()
        try:
            self.catalog = run_busy(
                self, "正在读取技能包…", lambda: Catalog(location, self.lib.folder)
            )
        except Exception as exc:
            self.status.setText("未读取到技能，请检查来源后重试。")
            self.status.show()
            notice(self, "无法读取来源", exc)
            return
        self.show_preview(True)
        self.search.setEnabled(True)
        self.grid.blockSignals(True)
        for i, c in enumerate(self.catalog.rows):
            self.grid.insertRow(i)
            item = cell(self.grid, i, 0, "", check=len(self.catalog.rows) == 1)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, "选择安装 " + c.package.name)
            cell(self.grid, i, 1, c.package.name)
            cell(self.grid, i, 2, c.package.version or "—", MUTED)
            cell(self.grid, i, 3, c.package.description, MUTED)
        self.grid.blockSignals(False)
        self.grid.selectRow(0)
        self.count()
        if self.catalog.errors:
            notice(self, "部分技能未能读取", "\n".join(self.catalog.errors[:8]))

    def show_package(self, i, *_):
        if self.catalog and 0 <= i < len(self.catalog.rows) and not self.grid.isRowHidden(i):
            candidate = self.catalog.rows[i]
            try:
                body = manifest_preview(candidate.path)
                self.details.setPlainText(candidate.subdir + "\n\n" + body)
            except (OSError, ValueError, RuntimeError) as exc:
                self.details.setPlainText(f"无法预览，请重新读取来源。\n{exc}")

    def count(self, item=None):
        amount, visible = check_selection(self.grid, self.all, self.action, item)
        self.status.setText(
            f"显示 {visible} / {self.grid.rowCount()} 项，已选择 {amount} 项。筛选隐藏的项会取消勾选。"
        )

    def select_all(self, on):
        mark_visible(self.grid, on)
        self.count()

    def search_rows(self, value):
        if not self.catalog:
            return
        visible = []
        self.grid.blockSignals(True)
        term = value.strip().casefold()
        for i, c in enumerate(self.catalog.rows):
            hidden = term not in f"{c.package.name} {c.package.description} {c.subdir}".casefold()
            self.grid.setRowHidden(i, hidden)
            if hidden:
                self.grid.item(i, 0).setCheckState(Qt.CheckState.Unchecked)
            else:
                visible.append(i)
        self.grid.blockSignals(False)
        if not visible:
            self.grid.setCurrentCell(-1, -1)
            self.details.setPlainText("没有匹配的技能。请修改或清空搜索条件。")
        elif self.grid.currentRow() not in visible:
            self.grid.setCurrentCell(visible[0], 1)
        if visible:
            self.grid.doItemsLayout()
            self.grid.scrollToItem(self.grid.item(self.grid.currentRow(), 1))
        self.count()

    def install(self):
        if not self.catalog:
            return
        rows = [self.catalog.rows[i] for i in checked(self.grid)]
        if not rows:
            return
        ids = self.roots.selected()
        try:
            if perform(self, "install", rows, ids):
                self.accept()
        except Exception as exc:
            notice(self, "安装未完成", exc)


class Distribution(Panel):
    def __init__(self, parent, lib, rows, uninstall=False):
        super().__init__(parent, "卸载技能" if uninstall else "同步到平台", 640)
        self.lib = lib
        self.rows = rows
        self.uninstall = uninstall
        self.box.addWidget(short_label(row_names(rows), "heading", 575))
        targets = {rid for r in rows for rid in r.targets}
        roots = writable(lib)
        if uninstall:
            roots = {rid: root for rid, root in roots.items() if rid in targets}
        self.box.addWidget(
            label(
                "仅移除选中位置的技能包，操作前会备份，可在历史中恢复。"
                if uninstall
                else "将完整副本写入选中目录。原地技能会同时纳入仓库，保留原件。遇到同名文件或本地修改会停止。",
                "muted",
                True,
            )
        )
        missing = (
            [rid for rid, state in rows[0].status.items() if state == "已缺失"]
            if not uninstall and len(rows) == 1
            else []
        )
        self.roots = DirectoryChecks(roots, missing)
        if roots or not uninstall:
            self.box.addWidget(scroll(self.roots, 185))
        self.remove = QCheckBox("从仓库移除，并卸载所有关联位置的副本")
        self.remove.setEnabled(False)
        self.allow_remove = (
            uninstall and all(r.managed for r in rows) and not targets.difference(roots)
        )
        if uninstall and any(r.managed for r in rows):
            self.box.addWidget(self.remove)
            self.remove.setEnabled(self.allow_remove)
            self.remove.toggled.connect(self.roots.setDisabled)
            if any(not r.managed for r in rows):
                self.box.addWidget(
                    label(
                        "本批包含原地技能，仅可按目录卸载。移除仓库条目时请单独选择仓库技能。",
                        "sub",
                        True,
                    )
                )
        if uninstall and targets.difference(roots):
            self.box.addWidget(
                label("只读、离线或停用的位置不可卸载。请在「平台目录」核对后再试。", "warn", True)
            )
        self.status = label("", "sub", True)
        self.box.addWidget(self.status)
        self.actions(
            "预览卸载" if uninstall else "预览同步",
            self.apply,
            kind="danger" if uninstall else "primary",
        )
        for box in self.roots.checks.values():
            box.toggled.connect(self.count)
        self.remove.toggled.connect(self.count)
        self.count()

    def count(self):
        chosen = self.roots.selected()
        remove = self.allow_remove and self.remove.isChecked()
        if self.uninstall:
            states = [r.status[k] for r in self.rows for k in r.targets if remove or k in chosen]
            missing = states.count("已缺失")
            text = f"将卸载 {len(states) - missing} 份副本"
            if missing:
                text += f"，另取消 {missing} 份缺失副本的安装登记"
            if remove:
                text += f"，移除 {len(self.rows)} 个仓库条目"
            elif not states:
                text = "请选择卸载位置。" if self.roots.checks else "没有可单独卸载的安装位置。"
            self.status.setText(text)
            self.action.setEnabled(bool(states) or remove)
        else:
            adopted = sum(not r.managed for r in self.rows)
            self.status.setText(
                f"已选 {len(chosen)} 个目标目录，下一步核对每份技能的写入位置。"
                if chosen
                else f"不新增安装位置，仅将 {adopted} 份原地技能纳入仓库。"
                if adopted
                else "请选择同步位置。"
            )
            self.action.setEnabled(bool(chosen or adopted))

    def apply(self):
        chosen = self.roots.selected()
        remove = self.allow_remove and self.remove.isChecked()
        if not chosen and not remove and (self.uninstall or all(r.managed for r in self.rows)):
            notice(self, "请选择目标", "请勾选至少一个平台目录。")
            return
        try:
            if self.uninstall:
                rows = [r for r in self.rows if remove or set(chosen).intersection(r.targets)]
                if not rows or not perform(self, "uninstall", rows, chosen, remove=remove):
                    return
            else:
                if not perform(self, "sync", self.rows, chosen):
                    return
            self.accept()
        except Exception as exc:
            notice(self, "操作未完成", exc)


def read_manifest(row: Row) -> str:
    if row.observed == "仅清单":
        return "未登记此目录。仅展示 Codex 返回的清单信息，不读取文件内容。"
    try:
        return manifest_preview(row.folder)
    except (OSError, ValueError, RuntimeError) as exc:
        return f"无法读取此副本，请刷新技能库。\n{exc}"


class Versions(Panel):
    """Inspect every same-name installation. Mutations require one named source."""

    def __init__(self, parent, lib: Library, sources: list[Source], action=""):
        super().__init__(parent, sources[0].row.pkg.name, 890, 640)
        self.lib = lib
        self.sources = sources
        self.snapshot = parent.snapshot
        digests = {s.row.pkg.digest for s in sources}
        comparison = (
            "部分内容未校验" if "" in digests else "内容一致" if len(digests) == 1 else "内容不同"
        )
        hint = f"选择一份用于{action}" if action else "选择来源查看文件与安装位置"
        summary = line(
            label(f"{len(sources)} 份  ·  {comparison}", "badge"), label(hint, "muted"), None
        )
        self.box.addLayout(summary)
        self.grid = table(
            ["来源", "版本", "内容指纹", "启用状态", "管理方式"],
            [0, 164, 130, 100, 92],
            41,
        )
        self.grid.setAccessibleName("同名技能的来源和版本")
        self.grid.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.grid.setFixedHeight(43 + min(4, len(sources)) * 41)
        self.grid.setRowCount(len(sources))
        for i, source in enumerate(sources):
            cell(self.grid, i, 0, source.source_label).setToolTip(source.info)
            cell(self.grid, i, 1, source.version)
            cell(self.grid, i, 2, source.fingerprint, MUTED).setToolTip(source.row.pkg.digest)
            cell(self.grid, i, 3, source.summary, TEAL if source.summary == "已启用" else MUTED)
            cell(self.grid, i, 4, source.row.kind, MUTED)
        self.box.addWidget(self.grid)
        self.location = QLineEdit()
        self.location.setAccessibleName("所选来源文件位置")
        self.location.setReadOnly(True)
        self.box.addLayout(line(label("文件位置", "muted"), self.location))
        self.source_note = label("", "sub", True)
        self.source_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.box.addWidget(self.source_note)
        self.body = text_area()
        self.body.setAccessibleName("当前来源的 SKILL.md")
        self.box.addWidget(self.body, 1)
        self.grid.currentCellChanged.connect(self.preview)
        if action:
            self.actions(f"使用这份{action}")
            self.action.setEnabled(False)
            self.body.setPlainText("请选择上方的一份技能，确认来源与版本后继续。")
            self.body.setFocus()
        else:
            self.steps = RowSteps(self.grid, "份来源")
            summary.addWidget(self.steps)
            self.sync = button("同步", lambda: self.distribute(False), "", "sync")
            self.remove = button("卸载", lambda: self.distribute(True), "", "trash")
            self.box.addLayout(
                line(
                    self.sync,
                    self.remove,
                    None,
                    button("关闭", self.reject),
                    button("查看此份详情", self.open_source, "primary"),
                )
            )
            self.grid.cellDoubleClicked.connect(lambda *_: self.open_source())
            self.grid.setCurrentCell(0, 0)

    def preview(self, i, *_):
        if not 0 <= i < len(self.sources):
            self.row = None
            self.location.clear()
            self.body.clear()
            self.source_note.clear()
            if hasattr(self, "action"):
                self.action.setEnabled(False)
            else:
                self.sync.setEnabled(False)
                self.remove.setEnabled(False)
            return
        source = self.sources[i]
        self.row = source.row
        self.location.setText(str(self.row.folder))
        self.location.setToolTip(source.info)
        self.location.setCursorPosition(0)
        note = (
            f"更新源  {self.row.origin}"
            if self.row.origin
            else f"{source.title}   ·   {source.summary}   ·   SKILL.md"
        )
        if self.row.readonly:
            note += "   ·   此来源只读，不能同步或卸载。"
        elif self.row.team_version:
            note = f"上次安装团队版本 {self.row.team_version}  ·  文件内版本 {self.row.pkg.version or '未标注'}  ·  前往「团队技能」核对更新"
        self.source_note.setText(
            self.source_note.fontMetrics().elidedText(note, Qt.TextElideMode.ElideMiddle, 830)
        )
        self.source_note.setToolTip(note)
        self.source_note.setAccessibleName(note)
        self.body.setPlainText(read_manifest(self.row))
        if hasattr(self, "action"):
            self.action.setEnabled(not self.row.readonly)
        else:
            self.sync.setEnabled(not self.row.readonly)
            self.remove.setEnabled(not self.row.readonly)

    def open_source(self):
        if self.row and Details(self, self.lib, self.row, self.snapshot).exec():
            self.accept()

    def distribute(self, remove):
        if (
            self.row
            and not self.row.readonly
            and Distribution(self, self.lib, [self.row], remove).exec()
        ):
            self.accept()


class Details(Panel):
    def __init__(self, parent, lib: Library, row: Row, snapshot: Snapshot | None = None):
        super().__init__(parent, row.pkg.name, 830, 670)
        self.lib, self.row = lib, row
        source = Source.describe(row, lib.roots, snapshot or Snapshot())
        self.box.addWidget(short_label(row.pkg.description or "暂无说明", "muted", 770))
        self.box.addWidget(
            short_label(
                f"{row.kind}   ·   {source.version}   ·   内容指纹 {source.fingerprint}   ·   {source.summary}",
                "sub",
                770,
            )
        )
        location = QLineEdit(row.origin or str(row.folder))
        location.setAccessibleName("更新来源" if row.origin else "技能目录")
        location.setReadOnly(True)
        location.setCursorPosition(0)
        location.setToolTip(str(row.folder))
        self.box.addLayout(line(label("更新源" if row.origin else "目录", "muted"), location))
        if row.team_version:
            self.box.addWidget(
                label(
                    f"上次安装团队版本 {row.team_version}（#{row.team_release_id}） · 文件内版本 {row.pkg.version or '未标注'}。请从「团队技能」核对当前版本。",
                    "sub",
                    True,
                )
            )
        self.category = Choice()
        self.category.setAccessibleName("技能分类")
        self.category.setSizeAdjustPolicy(
            Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.category.setMinimumContentsLength(8)
        self.category.setMaximumWidth(210)
        self.category.addItems(["未分类", *lib.state["categories"]])
        self.category.setCurrentIndex(self.category.findText(row.category) if row.category else 0)
        self.tags = QLineEdit(", ".join(row.tags))
        self.tags.setAccessibleName("技能标签，用逗号分隔")
        self.tags.setPlaceholderText("以逗号分隔")
        self.fav = QCheckBox("收藏")
        self.fav.setChecked(row.favorite)
        self.new_category = button("", self.add_category, "quiet", "plus")
        self.new_category.setAccessibleName("新建技能分类")
        self.new_category.setToolTip("新建分类")
        self.box.addLayout(
            line(
                label("分类"),
                self.category,
                self.new_category,
                label("标签"),
                self.tags,
                self.fav,
            )
        )
        self.grid = table(
            ["平台", "文件位置", "副本版本", "安装状态", "启用状态", ""],
            [113, 0, 94, 85, 92, 122],
            38,
        )
        self.grid.setAccessibleName("各平台副本的安装位置、版本和启用状态")
        self.grid.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.grid.setMinimumHeight(82)
        self.grid.setMaximumHeight(43 + min(3, max(1, len(row.targets))) * 38)
        self.grid.setColumnHidden(5, "本地修改" not in row.status.values())
        for i, (rid, leaf) in enumerate(row.targets.items()):
            root = lib.roots[rid]
            self.grid.insertRow(i)
            cell(self.grid, i, 0, root["name"])
            path = Path(root["path"]) / leaf
            cell(self.grid, i, 1, path, MUTED)
            cell(self.grid, i, 2, source.version_at(path)).setToolTip(source.info)
            state = row.status[rid]
            cell(
                self.grid,
                i,
                3,
                state,
                TEAL if state == "已同步" else AMBER if state == "本地修改" else MUTED,
            )
            runtime = source.states[rid]
            cell(self.grid, i, 4, runtime, TEAL if runtime == "已启用" else MUTED)
            if state == "本地修改":
                self.grid.setCellWidget(
                    i, 5, button("比较本地版本", lambda k=rid: self.local(k), "link")
                )
        if row.observed:
            self.box.addWidget(label(f"{row.observed} · 文件只读，目录未登记。", "sub"))
        elif row.targets:
            self.box.addWidget(self.grid)
        else:
            self.box.addWidget(label("仅存于仓库，尚未分发", "sub"))
        self.box.addWidget(label("SKILL.md", "heading"))
        body = text_area(read_manifest(row))
        body.setAccessibleName("技能主文件 SKILL.md")
        self.box.addWidget(body, 1)
        if row.observed:
            self.category.setEnabled(False)
            self.new_category.setEnabled(False)
            self.tags.setEnabled(False)
            self.fav.setEnabled(False)
            self.box.addLayout(line(None, button("关闭", self.reject)))
        else:
            self.actions("保存资料", self.save)

    def add_category(self):
        try:
            value = choose_category(self, self.lib)
            if value:
                self.category.addItem(value)
                self.category.setCurrentText(value)
        except Exception as exc:
            notice(self, "无法添加", exc)

    def save(self):
        try:
            self.lib.label(
                [self.row.key],
                category=self.category.currentText() if self.category.currentIndex() else "",
                tags=self.tags.text().replace("，", ",").split(","),
                favorite=self.fav.isChecked(),
            )
        except Exception as exc:
            notice(self, "技能资料未保存", exc)
            return
        self.accept()

    def local(self, rid):
        try:
            offer = self.lib.local_candidate(self.row, rid)
            d = Panel(self, "比较本地版本", 710, 530)
            d.box.addWidget(
                label(
                    "采用后会更新仓库以及其他已关联的副本。当前目录的本地修改将原样保留。",
                    "warn",
                    True,
                )
            )
            d.box.addWidget(text_area(preview(self.row, offer)))
            d.actions("采用本地版本", extra=button("备份并还原此副本", lambda: d.done(2)))
            result = d.exec()
            if result == 1:
                if perform(self, "update", [(self.row, offer)], local=rid):
                    self.accept()
            elif result == 2 and confirm(
                self,
                "用仓库版本还原此副本？",
                str(offer.path) + "\n本地版本可从操作历史恢复。",
                "备份并还原",
            ):
                if perform(self, "reset_copy", self.row, rid, offer):
                    self.accept()
        except Exception as exc:
            notice(self, "未采用本地版本", exc)


class Updates(Panel):
    def __init__(self, parent, lib, rows, offers):
        super().__init__(parent, "查看更新", 810, 650)
        self.pending = [(r, offers[r.key]) for r in rows if r.key in offers]
        self.lib = lib
        self.box.addWidget(
            label(
                "按整包内容比较。更新会同步到所有关联位置，若有本地改动则保留现状。", "muted", True
            )
        )
        self.grid = table(
            ["", "技能", "当前版本", "候选版本", "关联目录"], [35, 0, 118, 118, 83], 38
        )
        self.grid.setAccessibleName("候选更新，按空格勾选当前行")
        self.all = check_header(self.grid, self.select_all)
        self.grid.setMaximumHeight(min(185, 43 + len(self.pending) * 38))
        for i, (row, c) in enumerate(self.pending):
            self.grid.insertRow(i)
            item = cell(self.grid, i, 0, "", check=len(self.pending) == 1)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, "选择更新 " + row.pkg.name)
            cell(self.grid, i, 1, row.pkg.name)
            cell(self.grid, i, 2, row.pkg.version or row.pkg.digest[:8], MUTED)
            cell(self.grid, i, 3, c.package.version or c.package.digest[:8], TEAL)
            cell(self.grid, i, 4, len(row.targets))
        self.box.addWidget(self.grid)
        self.diff = text_area()
        self.diff.setAccessibleName("当前技能的更新差异和影响目录")
        self.grid.currentCellChanged.connect(self.show_diff)
        self.box.addWidget(self.diff, 1)
        self.status = label("", "sub")
        self.actions("备份并更新", self.apply, self.status)
        self.grid.itemChanged.connect(self.count)
        if self.pending:
            self.grid.selectRow(0)
        else:
            self.diff.setPlainText("当前没有可更新的技能。请返回技能库重新检查更新。")
        self.count()

    def count(self, item=None):
        count, total = check_selection(self.grid, self.all, self.action, item)
        self.status.setText(f"已选 {count} / {total} 项")

    def select_all(self, on):
        mark_visible(self.grid, on)
        self.count()

    def show_diff(self, i, *_):
        if not 0 <= i < len(self.pending):
            self.diff.clear()
            return
        row, offer = self.pending[i]
        locations = "\n".join(
            str(Path(self.lib.roots[k]["path"]) / leaf) for k, leaf in row.targets.items()
        )
        try:
            delta = preview(row, offer)
        except (OSError, ValueError) as exc:
            delta = f"无法读取差异，请返回技能库重新检查更新。\n{exc}"
        self.diff.setPlainText(
            f"{row.pkg.name}  ·  {offer.origin}\n{locations or '仅本地仓库'}\n\n{delta}"
        )

    def apply(self):
        try:
            selected = [self.pending[i] for i in checked(self.grid)]
            if selected and perform(self, "update", selected):
                self.accept()
        except Exception as exc:
            notice(self, "未更新", exc)


class History(Panel):
    def __init__(self, parent, lib, *, read_only=False):
        super().__init__(parent, "核对操作历史" if read_only else "操作历史与回收站", 810, 580)
        self.lib = lib
        self.box.addWidget(
            label(
                "此处仅供核对。未完成的操作可能没有历史记录，请对照清单和磁盘上的文件。"
                if read_only
                else "从最近一次相关操作开始撤销。恢复前会核对版本及本地文件。",
                "muted",
                True,
            )
        )
        self.grid = table(
            ["时间", "操作", "目录数", "状态" if read_only else ""], [175, 0, 74, 102], 44
        )
        self.grid.setAccessibleName("只读操作记录" if read_only else "操作记录与恢复")
        self.info = text_area()
        self.records = RecordFilter(
            self,
            self.grid,
            "搜索操作、时间、编号或受影响的位置",
            "暂无操作记录",
            "安装、同步、更新与卸载记录将显示在这里。",
            self.info,
        )
        self.info.setAccessibleName("操作编号和受影响位置")
        if not read_only:
            self.info.setFixedHeight(114)
        self.box.addWidget(self.info, 1 if read_only else 0)
        self.events = lib.history()
        undone = effective_undos(self.events)
        for i, e in enumerate(self.events):
            self.grid.insertRow(i)
            cell(self.grid, i, 0, e["time"].replace("T", " "), MUTED)
            cell(self.grid, i, 1, e["title"])
            cell(self.grid, i, 2, len(e["files"]))
            if e["id"] in undone:
                cell(self.grid, i, 3, "已撤销", MUTED)
            elif read_only:
                cell(self.grid, i, 3, "已记录", MUTED)
            else:
                action = button(
                    "恢复" if e["title"].startswith("卸载") else "撤销",
                    lambda event=e: self.revert(event),
                    "link",
                    "history",
                )
                action.setAccessibleName(f"{action.text()}操作 {e['id']}，{e['title']}")
                self.grid.setCellWidget(i, 3, action)
        self.grid.currentCellChanged.connect(self.details)
        self.records.refresh(
            f"{event['time'].replace('T', ' ')} {self.summary(event)}" for event in self.events
        )
        if not self.events:
            self.info.setPlainText("暂无操作。安装、同步、更新与卸载记录将显示在这里。")
        self.box.addLayout(line(None, button("关闭", self.reject)))

    def summary(self, e):
        return (
            f"#{e['id']}  {e['title']}"
            + "\n"
            + (
                "\n".join(
                    ("仅变更缺失副本登记  " if w["old"] is None and w["new"] is None else "")
                    + str(Path(self.lib.roots[w["root"]]["path"]) / w["leaf"])
                    for w in e["files"]
                )
                or "仅本地仓库"
            )
        )

    def details(self, i, *_):
        if 0 <= i < len(self.events):
            self.info.setPlainText(self.summary(self.events[i]))
        else:
            self.info.clear()

    def revert(self, event):
        self.grid.setCurrentCell(self.events.index(event), 1)
        try:
            if perform(self, "restore", event["id"]):
                self.accept()
        except Exception as exc:
            notice(self, "无法恢复", exc)
