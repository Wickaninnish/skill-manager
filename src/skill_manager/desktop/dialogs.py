"""Dialog flows. Filesystem changes are always explicit and previewable."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSplitter,
)

from skill_manager.library.availability import Snapshot, Source
from skill_manager.library.manager import Library, Row, preview, row_names
from skill_manager.library.sources import CATALOGS, Catalog

from .widgets import (
    AMBER,
    MUTED,
    TEAL,
    DirectoryChecks,
    Panel,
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


def writable(library: Library) -> dict:
    return {
        rid: root
        for rid, root in library.roots.items()
        if root["active"] and not root["readonly"] and Path(root["path"]).is_dir()
    }


def text_area(value=""):
    area = QPlainTextEdit(value)
    area.setReadOnly(True)
    area.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    return area


def choose_category(parent, lib, current=""):
    name, ok = QInputDialog.getText(parent, "管理分类", "分类名称", text=current)
    if ok and name.strip() and name.strip() != current:
        lib.organize(current, rename=name) if current else lib.organize(name)
        return name.strip()
    return current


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
        self.box.addWidget(self.grid)
        self.box.addLayout(
            line(
                button("扫描用户目录", lambda: self.scan(None), "", "sync"),
                button("扫描项目…", self.project),
                button("添加目录…", self.add, "", "plus"),
                None,
                button("完成", self.accept, "primary"),
            )
        )
        self.render()

    def render(self):
        self.grid.setRowCount(0)
        for i, (rid, root) in enumerate(self.lib.roots.items()):
            self.grid.insertRow(i)
            cell(self.grid, i, 0, root["name"])
            cell(self.grid, i, 1, root["path"], MUTED)
            cell(
                self.grid,
                i,
                2,
                "只读" if root["readonly"] else "可管理",
                MUTED if root["readonly"] else TEAL,
            )
            online = Path(root["path"]).is_dir()
            cell(
                self.grid,
                i,
                3,
                ("已启用" if online else "离线") if root["active"] else "已停用",
                TEAL if root["active"] and online else AMBER,
            )
            self.grid.setCellWidget(i, 4, button("设置", lambda key=rid: self.edit(key), "link"))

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
        d.actions("保存")
        if d.exec():
            try:
                self.lib.configure(rid, active=active.isChecked(), readonly=ro.isChecked())
                self.render()
            except Exception as exc:
                notice(self, "设置未保存", exc)

    def scan(self, project):
        self.lib.discover(self.parent().home, project)
        self.render()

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
        edit.setPlaceholderText("平台或项目名称，例如 Claude Code")
        d.box.addWidget(edit)
        ro = QCheckBox("仅查看")
        d.box.addWidget(ro)
        d.actions("添加")
        if d.exec():
            try:
                before = len(self.lib.roots)
                self.lib.register(edit.text(), Path(path), readonly=ro.isChecked())
                if len(self.lib.roots) == before:
                    notice(self, "目录已存在", "可在对应行选择「设置」重新启用。")
                self.render()
            except Exception as exc:
                notice(self, "未添加目录", exc)


class ImportPanel(Panel):
    def __init__(self, parent, lib, discover=False):
        super().__init__(parent, "发现技能" if discover else "安装技能", 870, 690)
        self.lib = lib
        self.catalog = None
        self.path = QLineEdit()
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
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索来源中的技能")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.search_rows)
        self.all = QCheckBox("全选可见项")
        self.all.clicked.connect(self.select_all)
        self.box.addLayout(line(self.all, self.search))
        self.grid = table(["", "名称", "版本", "说明"], [35, 190, 80, 0], 38)
        self.grid.itemChanged.connect(self.count)
        self.grid.currentCellChanged.connect(self.show_package)
        self.grid.setMinimumWidth(395)
        self.details = text_area(
            "选择文件夹或 ZIP，也可以点击上方的公开技能库。读取后在此预览技能指令。"
        )
        split = QSplitter()
        split.addWidget(self.grid)
        split.addWidget(self.details)
        split.setSizes([530, 270])
        self.box.addWidget(split, 1)
        self.status = label("尚未读取来源", "sub", True)
        self.box.addWidget(self.status)
        self.box.addWidget(label("同步位置（可多选，不选则仅保存至本地仓库）", "heading"))
        self.roots = DirectoryChecks(writable(lib))
        self.box.addWidget(scroll(self.roots, 98))
        self.actions("安装所选", self.install, label("只安装信任的来源。不会运行包内脚本。", "sub"))
        self.action.setEnabled(False)
        self.path.textChanged.connect(self.reset_list)
        self.finished.connect(self.release)

    def release(self, *_):
        if self.catalog:
            self.catalog.close()
            self.catalog = None

    def reset_list(self):
        self.release()
        self.grid.setRowCount(0)
        self.details.clear()
        self.all.setChecked(False)
        self.action.setEnabled(False)
        self.status.setText("点击「读取来源」预览技能包")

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
            notice(self, "无法读取来源", exc)
            return
        self.search.clear()
        self.grid.blockSignals(True)
        for i, c in enumerate(self.catalog.rows):
            self.grid.insertRow(i)
            cell(self.grid, i, 0, "", check=len(self.catalog.rows) == 1)
            cell(self.grid, i, 1, c.package.name)
            cell(self.grid, i, 2, c.package.version or "—", MUTED)
            cell(self.grid, i, 3, c.package.description, MUTED)
        self.grid.blockSignals(False)
        self.grid.selectRow(0)
        self.count()
        if self.catalog.errors:
            notice(self, "部分技能未能读取", "\n".join(self.catalog.errors[:8]))

    def show_package(self, i, *_):
        if self.catalog and i >= 0:
            candidate = self.catalog.rows[i]
            try:
                body = (candidate.path / "SKILL.md").read_text(encoding="utf-8-sig")
                self.details.setPlainText(candidate.subdir + "\n\n" + body)
            except OSError as exc:
                self.details.setPlainText(str(exc))

    def count(self, *_):
        amount = len(checked(self.grid))
        self.action.setEnabled(amount > 0)
        self.status.setText(f"发现 {self.grid.rowCount()} 项，已选择 {amount} 项")

    def select_all(self, on):
        mark_visible(self.grid, on)
        self.count()

    def search_rows(self, value):
        if self.catalog:
            for i, c in enumerate(self.catalog.rows):
                self.grid.setRowHidden(
                    i,
                    value.casefold()
                    not in f"{c.package.name} {c.package.description} {c.subdir}".casefold(),
                )
        self.all.setChecked(False)
        self.count()

    def install(self):
        rows = [self.catalog.rows[i] for i in checked(self.grid)]
        ids = self.roots.selected()
        try:
            run_busy(self, "正在校验并安装技能包…", lambda: self.lib.install(rows, ids))
            self.accept()
        except Exception as exc:
            notice(self, "安装未完成", exc)


class Distribution(Panel):
    def __init__(self, parent, lib, rows, uninstall=False):
        super().__init__(parent, "卸载技能" if uninstall else "同步到平台", 640)
        self.lib = lib
        self.rows = rows
        self.uninstall = uninstall
        self.box.addWidget(label(row_names(rows), "heading", True))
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
        self.roots = DirectoryChecks(roots)
        self.box.addWidget(scroll(self.roots, 210))
        self.remove = QCheckBox("从仓库移除，并卸载所有关联位置的副本")
        if uninstall and any(r.managed for r in rows):
            self.box.addWidget(self.remove)
            self.remove.toggled.connect(self.roots.setDisabled)
            self.box.addWidget(
                label(
                    "所有关联目录\n" + "\n".join(lib.roots[k]["path"] for k in targets), "sub", True
                )
            )
        self.actions(
            "卸载" if uninstall else "确认同步",
            self.apply,
            kind="danger" if uninstall else "primary",
        )

    def apply(self):
        chosen = self.roots.selected()
        remove = self.remove.isChecked()
        if not chosen and not remove and (self.uninstall or all(r.managed for r in self.rows)):
            notice(self, "请选择目标", "请勾选至少一个平台目录。")
            return
        if self.uninstall:
            paths = [
                str(Path(self.lib.roots[k]["path"]) / leaf)
                for r in self.rows
                for k, leaf in r.targets.items()
                if remove or k in chosen
            ]
            if not confirm(
                self,
                "确认移除以下位置的完整技能包？",
                ("同时移除仓库条目。\n" if remove else "") + "\n".join(paths),
                "备份并卸载",
            ):
                return
        try:
            if self.uninstall:
                self.lib.uninstall(self.rows, chosen, remove=remove)
            else:
                self.lib.sync(self.rows, chosen)
            self.accept()
        except Exception as exc:
            notice(self, "操作未完成", exc)


def read_manifest(row: Row) -> str:
    try:
        return (row.folder / "SKILL.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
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
        self.box.addLayout(
            line(label(f"{len(sources)} 份  ·  {comparison}", "badge"), label(hint, "muted"), None)
        )
        self.grid = table(
            ["来源", "版本", "内容指纹", "启用状态", "管理方式"],
            [0, 164, 130, 100, 92],
            41,
        )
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
        self.location.setReadOnly(True)
        self.box.addLayout(line(label("文件位置", "muted"), self.location))
        self.source_note = label("", "sub", True)
        self.box.addWidget(self.source_note)
        self.body = text_area()
        self.box.addWidget(self.body, 1)
        self.grid.currentCellChanged.connect(self.preview)
        if action:
            self.actions(f"使用这份{action}")
            self.action.setEnabled(False)
            self.body.setPlainText("请选择上方的一份技能，确认来源与版本后继续。")
            self.body.setFocus()
        else:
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
        if i < 0:
            return
        source = self.sources[i]
        self.row = source.row
        self.location.setText(str(self.row.folder))
        self.location.setToolTip(source.info)
        self.location.setCursorPosition(0)
        self.source_note.setText(
            f"更新源  {self.row.origin}"
            if self.row.origin
            else f"{source.title}   ·   {source.summary}   ·   SKILL.md"
        )
        self.body.setPlainText(read_manifest(self.row))
        if hasattr(self, "action"):
            self.action.setEnabled(not self.row.readonly)
        else:
            self.sync.setEnabled(not self.row.readonly)
            self.remove.setEnabled(not self.row.readonly)

    def open_source(self):
        if Details(self, self.lib, self.row, self.snapshot).exec():
            self.accept()

    def distribute(self, remove):
        if Distribution(self, self.lib, [self.row], remove).exec():
            self.accept()


class Details(Panel):
    def __init__(self, parent, lib: Library, row: Row, snapshot: Snapshot | None = None):
        super().__init__(parent, row.pkg.name, 830, 670)
        self.lib, self.row = lib, row
        source = Source.describe(row, lib.roots, snapshot or Snapshot())
        self.box.addWidget(label(row.pkg.description or "暂无说明", "muted", True))
        self.box.addWidget(
            label(
                f"{row.kind}   ·   {source.version}   ·   内容指纹 {source.fingerprint}   ·   {source.summary}",
                "sub",
            )
        )
        location = QLineEdit(row.origin or str(row.folder))
        location.setReadOnly(True)
        location.setCursorPosition(0)
        location.setToolTip(str(row.folder))
        self.box.addLayout(line(label("更新源" if row.origin else "目录", "muted"), location))
        self.category = QComboBox()
        self.category.addItems(["未分类", *lib.state["categories"]])
        self.category.setCurrentIndex(self.category.findText(row.category) if row.category else 0)
        self.tags = QLineEdit(", ".join(row.tags))
        self.tags.setPlaceholderText("以逗号分隔")
        self.fav = QCheckBox("收藏")
        self.fav.setChecked(row.favorite)
        self.box.addLayout(
            line(
                label("分类"),
                self.category,
                button("", self.add_category, "quiet", "plus"),
                label("标签"),
                self.tags,
                self.fav,
            )
        )
        self.grid = table(
            ["平台", "文件位置", "安装状态", "启用状态", ""], [113, 0, 85, 92, 122], 38
        )
        self.grid.setMinimumHeight(82)
        self.grid.setMaximumHeight(150)
        for i, (rid, leaf) in enumerate(row.targets.items()):
            root = lib.roots[rid]
            self.grid.insertRow(i)
            cell(self.grid, i, 0, root["name"])
            cell(self.grid, i, 1, Path(root["path"]) / leaf, MUTED)
            state = row.status[rid]
            cell(
                self.grid,
                i,
                2,
                state,
                TEAL if state == "已同步" else AMBER if state == "本地修改" else MUTED,
            )
            runtime = source.states[rid]
            cell(self.grid, i, 3, runtime, TEAL if runtime == "已启用" else MUTED)
            if state == "本地修改":
                self.grid.setCellWidget(
                    i, 4, button("比较本地版本", lambda k=rid: self.local(k), "link")
                )
        if row.targets:
            self.box.addWidget(self.grid)
        else:
            self.box.addWidget(label("仅存于仓库，尚未分发", "sub"))
        self.box.addWidget(label("SKILL.md", "heading"))
        self.box.addWidget(text_area(read_manifest(row)), 1)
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
        self.lib.label(
            [self.row.key],
            category=self.category.currentText() if self.category.currentIndex() else "",
            tags=self.tags.text().replace("，", ",").split(","),
            favorite=self.fav.isChecked(),
        )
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
                self.lib.update([(self.row, offer)], local=rid)
                self.accept()
            elif result == 2 and confirm(
                self,
                "用仓库版本还原此副本？",
                str(offer.path) + "\n本地版本可从操作历史恢复。",
                "备份并还原",
            ):
                self.lib.reset_copy(self.row, rid, offer)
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
        self.grid.setMaximumHeight(185)
        for i, (row, c) in enumerate(self.pending):
            self.grid.insertRow(i)
            cell(self.grid, i, 0, "", check=len(self.pending) == 1)
            cell(self.grid, i, 1, row.pkg.name)
            cell(self.grid, i, 2, row.pkg.version or row.pkg.digest[:8], MUTED)
            cell(self.grid, i, 3, c.package.version or c.package.digest[:8], TEAL)
            cell(self.grid, i, 4, len(row.targets))
        self.box.addWidget(self.grid)
        self.diff = text_area()
        self.grid.currentCellChanged.connect(self.show_diff)
        self.box.addWidget(self.diff, 1)
        self.grid.selectRow(0)
        cb = QCheckBox("全选")
        cb.clicked.connect(lambda on: mark_visible(self.grid, on))
        self.actions("备份并更新", self.apply, cb)

    def show_diff(self, i, *_):
        row, offer = self.pending[i]
        locations = "\n".join(
            str(Path(self.lib.roots[k]["path"]) / leaf) for k, leaf in row.targets.items()
        )
        self.diff.setPlainText(offer.origin + "\n" + locations + "\n\n" + preview(row, offer))

    def apply(self):
        try:
            selected = [self.pending[i] for i in checked(self.grid)]
            self.lib.update(selected)
            self.accept()
        except Exception as exc:
            notice(self, "未更新", exc)


class History(Panel):
    def __init__(self, parent, lib):
        super().__init__(parent, "操作历史与回收站", 810, 580)
        self.lib = lib
        self.box.addWidget(
            label("从最近一次相关操作开始撤销。恢复前会核对版本及本地文件。", "muted")
        )
        self.grid = table(["时间", "操作", "目录数", ""], [175, 0, 74, 102], 44)
        self.box.addWidget(self.grid, 1)
        self.info = text_area()
        self.info.setFixedHeight(114)
        self.box.addWidget(self.info)
        self.events = lib.history()
        undone = {e["undo"] for e in self.events}
        for i, e in enumerate(self.events):
            self.grid.insertRow(i)
            cell(self.grid, i, 0, e["time"].replace("T", " "), MUTED)
            cell(self.grid, i, 1, e["title"])
            cell(self.grid, i, 2, len(e["files"]))
            if e["id"] in undone:
                cell(self.grid, i, 3, "已撤销", MUTED)
            else:
                self.grid.setCellWidget(
                    i,
                    3,
                    button(
                        "恢复" if e["title"].startswith("卸载") else "撤销",
                        lambda event=e: self.revert(event),
                        "link",
                        "history",
                    ),
                )
        self.grid.currentCellChanged.connect(self.details)
        if self.events:
            self.grid.selectRow(0)
        else:
            self.info.setPlainText("暂无操作。安装、同步、更新与卸载记录将显示在这里。")
        self.box.addLayout(line(None, button("关闭", self.reject)))

    def summary(self, e):
        return (
            e["title"]
            + "\n"
            + (
                "\n".join(
                    str(Path(self.lib.roots[w["root"]]["path"]) / w["leaf"]) for w in e["files"]
                )
                or "仅本地仓库"
            )
        )

    def details(self, i, *_):
        self.info.setPlainText(self.summary(self.events[i]))

    def revert(self, event):
        if confirm(self, "恢复到此操作之前？", self.summary(event), "恢复"):
            try:
                self.lib.restore(event["id"])
                self.accept()
            except Exception as exc:
                notice(self, "无法恢复", exc)
