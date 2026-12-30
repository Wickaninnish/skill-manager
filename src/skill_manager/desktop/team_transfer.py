"""Team package previews and the two explicit directions of data transfer."""

from codecs import getincrementaldecoder
from dataclasses import dataclass, field
from difflib import unified_diff
from hashlib import sha256
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from skill_manager.library.packages import LibraryError, Package
from skill_manager.team.bundle import evaluate, pack, read_archive, safe_text, verified_files
from skill_manager.team.integration import installed, origin, prepare_install, shareable, source
from skill_manager.team.protocol import TeamError, decode_bundle, encode_bundle

from .dialogs import confirm_plan, scroll, short_label, text_area, writable
from .widgets import (
    AMBER,
    MUTED,
    TEAL,
    DirectoryChecks,
    Panel,
    button,
    cell,
    label,
    line,
    run_busy,
    table,
)

TEXT_LIMIT = 128 * 1024


@dataclass
class PackageFiles:
    package: Package
    files: dict[str, bytes]
    checks: list
    executable: dict[str, int] = field(default_factory=dict)

    @classmethod
    def read(cls, raw, release=None, cases=None):
        with read_archive(raw) as archive:
            folder, package = archive.folder, archive.package
            if release and (package.name, package.slug, package.digest) != (
                release["name"],
                release["slug"],
                release["digest"],
            ):
                raise TeamError("收到的内容与选定版本不一致，已停止预览", 409)
            checks = evaluate(folder, cases) if cases is not None else []
            files = verified_files(folder, archive.local.digest, directories=True)
            return cls(package, files, checks, archive.executable)


def _text(raw):
    if raw is None:
        return ""
    try:
        if b"\0" not in raw[:TEXT_LIMIT]:
            decoder = getincrementaldecoder("utf-8-sig")("strict")
            return decoder.decode(raw[:TEXT_LIMIT], final=len(raw) <= TEXT_LIMIT)
    except UnicodeError:
        pass
    return None


def file_view(new, old=None, *, changes=False):
    """Never render markup, run code, or interpret file references in shared content."""
    data = new if new is not None else old
    if data is None:
        return "没有文件"
    if changes and new != old:
        if new == b"" and old is None:
            return "新增了空文件。"
        if old == b"" and new is None:
            return "移除了空文件。"
        if any(x and len(x) > TEXT_LIMIT for x in (new, old)):
            return "大文件不生成逐行差异，请选择「文件内容」查看摘要和指纹。"
        current, previous = _text(new), _text(old)
        if current is not None and previous is not None:
            if current == previous:
                return "文本相同，但文件编码或字节内容不同。"
            a, b = previous.splitlines(keepends=True), current.splitlines(keepends=True)
            if max(len(a), len(b)) > 3500:
                return "文件行数较多，请选择「文件内容」逐项核对。"
            changeset = unified_diff(a, b, "对照版本", "所选版本")
            diff = "".join(
                line if line.endswith("\n") else line + "\n\\ 文件末尾无换行\n"
                for line in changeset
            )
            if len(diff) > 2 * TEXT_LIMIT:
                return diff[: 2 * TEXT_LIMIT] + "\n\n差异较长，后续内容已截断。"
            return diff
    content = _text(data)
    if content is None:
        return "二进制文件或非 UTF-8 文本，仅展示大小和 SHA-256 指纹。"
    return content + ("\n\n仅展示前 128 KiB。" if len(data) > TEXT_LIMIT else "")


class _Changes(QSyntaxHighlighter):
    """Mark additions, removals and context in a plain-text diff."""

    def highlightBlock(self, text):
        if text.startswith(("@@", "--- ", "+++ ")):
            color, background = MUTED, "#E9EEF4"
        elif text.startswith("+"):
            color, background = "#086257", "#DAF3EB"
        elif text.startswith("-"):
            color, background = "#94372B", "#FFE8E4"
        else:
            return
        style = QTextCharFormat()
        style.setForeground(QColor(color))
        style.setBackground(QColor(background))
        self.setFormat(0, self.currentBlock().length() - 1, style)


class FileList(QWidget):
    """Read literal contents from one verified in-memory snapshot, including deleted files."""

    def __init__(self, selected, previous=None):
        super().__init__()
        self.current = selected.files
        self.old = previous.files if previous else {}
        self.modes = selected.executable
        self.old_modes = previous.executable if previous else {}
        self.names = sorted(
            self.current.keys() | self.old.keys(), key=lambda x: (x != "SKILL.md", x)
        )
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.path = label("", "heading")
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.diff = button("查看差异", self.display, "small", "compare")
        self.diff.setCheckable(True)
        self.diff.setVisible(previous is not None)
        top = line(self.path, self.diff)
        top.setStretch(0, 1)
        box.addLayout(top)
        self.grid = table(["包内路径", "变化" if previous else "大小"], [0, 76], 35)
        self.grid.setAccessibleName("包内文件")
        self.grid.setRowCount(len(self.names))
        for i, name in enumerate(self.names):
            new = self.current.get(name)
            old = self.old.get(name)
            if name.endswith("/") and not previous:
                tag = "目录"
            elif not previous:
                tag = f"{len(new)} B" if len(new) < 1024 else f"{len(new) / 1024:.1f} K"
            elif new is None:
                tag = "移除"
            elif old is None:
                tag = "新增"
            else:
                tag = (
                    "一致"
                    if old == new and self.old_modes.get(name) == self.modes.get(name)
                    else "有改动"
                )
            cell(self.grid, i, 0, name).setToolTip(escape(name))
            cell(
                self.grid,
                i,
                1,
                tag,
                AMBER if tag in ("有改动", "移除") else TEAL if tag == "新增" else MUTED,
            )
        self.text = text_area()
        self.text.setAccessibleName("只读文件内容")
        self.highlight = _Changes(self.text)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.grid)
        split.addWidget(self.text)
        split.setChildrenCollapsible(False)
        split.setSizes([244, 480])
        box.addWidget(split, 1)
        self.hash = label("", "sub")
        self.hash.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hash.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        box.addWidget(self.hash)
        self.grid.currentCellChanged.connect(self.display)
        self.grid.setCurrentCell(0, 0)

    def display(self, *_):
        index = self.grid.currentRow()
        if index < 0:
            return
        name = self.names[index]
        new, old = self.current.get(name), self.old.get(name)
        data = new if new is not None else old
        self.path.setText(
            self.path.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 580)
        )
        self.path.setToolTip(escape(name))
        bits, old_bits = self.modes.get(name, 0), self.old_modes.get(name, 0)
        self.diff.setEnabled((new != old or bits != old_bits) and not name.endswith("/"))
        self.diff.setText("文件内容" if self.diff.isChecked() else "查看差异")
        if name.endswith("/"):
            self.text.setPlainText(("移除目录" if new is None else "包内目录") + "\n\n" + name)
            self.hash.setText("目录名会随技能包一同提交。")
            self.hash.setToolTip("")
            return
        text = file_view(new, old, changes=self.diff.isChecked())
        if self.diff.isChecked() and bits != old_bits:
            text = f"POSIX 执行位  {old_bits:03o} → {bits:03o}\n\n" + text
        diff = self.diff.isChecked() and new != old and text.startswith("--- 对照版本\n")
        self.highlight.setDocument(self.text.document() if diff else None)
        self.text.setPlainText(text)
        kind = "已移除文件" if new is None else "当前文件"
        if shown_bits := old_bits if new is None else bits:
            kind += f" · POSIX 执行位 {shown_bits:03o}"
        self.hash.setText(f"{kind}  {len(data):,} 字节    SHA-256  {sha256(data).hexdigest()}")
        self.hash.setToolTip(self.hash.text())


def _shareable_to(row, team_id):
    return shareable(row) and (not row.team_version or row.origin == origin(team_id))


class ChooseSource(Panel):
    def __init__(self, panel, rows):
        super().__init__(panel, "选择要提交的来源", 788, 544)
        self.rows = sorted(
            [row for row in rows if _shareable_to(row, panel.snapshot["team_id"])],
            key=lambda r: (r.pkg.name.casefold(), r.key),
        )
        self.box.addWidget(
            label(
                "仅列出可写的个人来源和副本正常的仓库技能。其他团队的版本不能直接转发。",
                "muted",
                True,
            )
        )
        self.search = QLineEdit()
        self.search.setPlaceholderText("按名称、版本或来源路径查找")
        self.search.setAccessibleName("查找待提交的技能")
        self.box.addWidget(self.search)
        self.grid = table(["技能名称", "版本", "来源", "目录"], [190, 95, 72, 0], 38)
        self.grid.setAccessibleName("可提交的来源")
        self.box.addWidget(self.grid, 1)
        self.info = label("", "sub", True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.box.addWidget(self.info)
        self.actions("本机检查并预览")
        self.grid.currentCellChanged.connect(self.select)
        self.grid.cellDoubleClicked.connect(lambda *_: self.accept() if self.selected else None)
        self.search.textChanged.connect(self.filter)
        self.filter()
        self.search.setFocus()

    def filter(self, *_):
        q = self.search.text().strip().casefold()
        self.items = [
            r
            for r in self.rows
            if q in f"{r.pkg.name} {r.pkg.version} {r.folder} {r.origin}".casefold()
        ]
        self.grid.blockSignals(True)
        self.grid.setRowCount(len(self.items))
        for i, row in enumerate(self.items):
            for j, value in enumerate(
                (row.pkg.name, row.pkg.version or "—", row.kind, str(row.folder))
            ):
                cell(self.grid, i, j, value).setToolTip(escape(value))
        if self.items:
            self.grid.setCurrentCell(0, 0)
        self.grid.blockSignals(False)
        self.select()

    def select(self, *_):
        i = self.grid.currentRow()
        self.selected = self.items[i] if 0 <= i < len(self.items) else None
        row = self.selected
        self.action.setEnabled(bool(row))
        self.info.setText(
            f"{row.folder}\n内容指纹  {row.pkg.digest}"
            if row
            else "没有匹配的可提交来源。请先在「我的技能」安装或导入技能，并核对副本状态。"
        )


class Submission(Panel):
    def __init__(self, parent, snapshot, contents, base):
        super().__init__(parent, "提交团队审批", 855, 690)
        self.box.setSpacing(9)
        pkg = contents.package
        count = sum(not name.endswith("/") for name in contents.files)
        self.box.addWidget(
            short_label(
                f"{snapshot['team']['name']}    /    {pkg.name}    ·    {count} 个文件",
                "heading",
                775,
            )
        )
        self.version = QLineEdit()
        self.version.setMaxLength(64)
        self.version.setPlaceholderText("例如 1.0.0")
        self.version.setAccessibleName("团队版本号")
        self.version.setMaximumWidth(182)
        if (
            pkg.version
            and len(pkg.version) <= 64
            and not any(
                r["slug"] == pkg.slug and r["version"] == pkg.version for r in snapshot["releases"]
            )
        ):
            self.version.setText(pkg.version)
        baseline = ("当前版本  " + base["version"]) if base else "当前没有已发布版本"
        self.box.addLayout(
            line(label("团队版本号"), self.version, short_label(baseline, "sub", 234), None)
        )
        self.notes = QPlainTextEdit()
        self.notes.setMaximumHeight(66)
        self.notes.setPlaceholderText("变更说明（必填）  说明适用场景、主要变化和验证方法")
        self.notes.setAccessibleName("变更说明")
        self.box.addWidget(self.notes)
        cases = snapshot["suites"].get(pkg.slug, [])
        manual = {i + 3 for i, case in enumerate(cases) if case["kind"] == "manual"}
        failed = [
            r["name"] for i, r in enumerate(contents.checks) if not r["passed"] and i not in manual
        ]
        summary = f"本机预检通过 {len(contents.checks) - len(manual)} 项"
        if manual:
            summary += f"，另有 {len(manual)} 项需人工验收"
        feedback = (
            (
                "本机预检未通过  "
                + "、".join(failed[:3])
                + "。可提交供核对，须通过服务端评测才能发布。"
            )
            if failed
            else (f"{summary}。请确认有权共享下列所有文件，检查脚本和敏感内容。")
        )
        self.status = label(feedback, "warn" if failed else "scope", True)
        self.box.addWidget(self.status)
        self.files = FileList(contents)
        self.box.addWidget(self.files, 1)
        self.actions(
            "提交审批", self.validate, label("仅提交所列目录与文件、团队版本号及变更信息。", "sub")
        )

    def validate(self):
        try:
            self.label_version = safe_text(self.version.text(), 64)
            self.change_notes = safe_text(self.notes.toPlainText(), 1000)
        except TeamError as exc:
            self.status.setText("请核对团队版本号和变更说明。" + str(exc))
            self.status.setObjectName("warn")
            self.status.style().polish(self.status)
            return
        self.accept()


def _pack_selected(row, lib):
    folder = source(row, lib)
    item = lib.state["items"].get(row.key, {})
    if item.get("team_digest") and item.get("upstream_digest") == row.pkg.digest:
        return pack(folder, row.pkg.digest, retained=(item["team_digest"], item["team_execute"]))
    return pack(folder, row.pkg.digest)


def _pack_source(row, lib, snapshot):
    if not _shareable_to(row, snapshot["team_id"]):
        raise TeamError("请重新选择个人技能或本团队的可用来源")
    raw = _pack_selected(row, lib)
    cases = snapshot["suites"].get(row.pkg.slug, [])
    return raw, PackageFiles.read(raw, cases=cases)


def _current(snapshot, slug):
    return next((r for r in snapshot["releases"] if r["slug"] == slug and r["current"]), None)


def submit(window, panel):
    if panel.busy or panel.stale or panel.me["role"] not in ("admin", "publisher"):
        return
    choice = ChooseSource(panel, window.rows)
    if not choice.exec() or not choice.selected:
        choice.deleteLater()
        return
    row = choice.selected
    choice.deleteLater()
    snapshot = panel.snapshot
    try:
        lib = window.lib
        raw, contents = run_busy(
            panel, "正在本机核对文件和评测规则…", lambda: _pack_source(row, lib, snapshot)
        )
        pkg = contents.package
        base = _current(snapshot, pkg.slug)
        dialog = Submission(panel, snapshot, contents, base)
        if not dialog.exec():
            dialog.deleteLater()
            return
        fields = dict(
            version=dialog.label_version,
            notes=dialog.change_notes,
            digest=pkg.digest,
            base=base["id"] if base else 0,
            bundle=encode_bundle(raw),
        )
        dialog.deleteLater()
        if raw != run_busy(panel, "正在复核预览过的文件…", lambda: _pack_selected(row, lib)):
            raise TeamError("预览后来源已改变，请重新提交")
        panel.request(
            "submit",
            fields,
            lambda result: panel.reload(
                focus_id=result["release"]["id"], message="已提交，请由其他成员审批。"
            ),
            writing=True,
            message="正在向团队提交已预览的文件…",
        )
    except (OSError, RuntimeError, ValueError) as exc:
        panel.note(f"未提交。{exc}", True)


def _verified(selected, data):
    release = data["release"]
    keys = ("id", "slug", "name", "version", "digest", "state", "revision", "current", "passed")
    if any(selected[k] != release[k] for k in keys):
        raise TeamError("团队版本、评测或发布状态已变化，请刷新后重新选择", 409)
    return release


def _payload(release):
    return {"id": release["id"], "digest": release["digest"]}


def inspect_release(window, panel, release):
    """Compare pending, historical and published versions without writing into the library."""
    base = _current(panel.snapshot, release["slug"])
    if base and base["id"] == release["id"]:
        base = next(
            (
                r
                for r in panel.snapshot["releases"]
                if r["slug"] == release["slug"]
                and r["state"] == "published"
                and r["id"] < release["id"]
            ),
            None,
        )

    def show(selected, prior=None):
        raw = decode_bundle(selected["bundle"])
        previous = decode_bundle(prior["bundle"]) if prior else None

        def unpack():
            return (
                PackageFiles.read(raw, release),
                PackageFiles.read(previous, base) if previous else None,
            )

        current, old = run_busy(panel, "正在核对包内指纹…", unpack)
        dlg = Panel(panel, "核对版本内容", 856, 644)
        title = f"{release['name']}    ·    {release['version']}"
        if base:
            title += "    对照版本  " + base["version"]
        dlg.box.addWidget(short_label(title, "heading", 774))
        dlg.box.addWidget(FileList(current, old), 1)
        dlg.box.addLayout(
            line(
                label("内容已核对指纹，文件按纯文本显示，不运行脚本。", "sub"),
                None,
                button("关闭", dlg.accept, "primary"),
            )
        )
        dlg.exec()
        dlg.deleteLater()
        panel.note("已核对所选版本内容。")

    def got(data):
        _verified(release, data)
        if base:

            def compared(previous):
                _verified(base, previous)
                show(data, previous)

            panel.request("inspect", _payload(base), compared, message="正在读取对照版本…")
        else:
            show(data)

    panel.request("inspect", _payload(release), got, message="正在读取所选版本…")


class InstallTargets(Panel):
    def __init__(self, panel, release, roots, row):
        super().__init__(panel, "选择本机安装位置", 670, 500)
        current = "当前发布" if release["current"] else "历史发布"
        self.box.addWidget(
            short_label(f"{release['name']}  ·  {release['version']}  ·  {current}", "heading", 604)
        )
        self.box.addWidget(
            label(
                f"审批者  {release['reviewer']}    ·    包指纹  {release['digest'][:16]}",
                "muted",
                True,
            )
        )
        existing = row.targets if row else {}
        self.targets = DirectoryChecks(roots, existing)
        for rid, box in self.targets.checks.items():
            if rid in existing:
                box.setEnabled(False)
        if row:
            text = f"本机团队版本  {row.team_version}。保留已有的 {len(existing)} 个安装位置，可增加新目标。"
        else:
            text = "不勾选平台时仅保存到仓库，后续可从「同步与分发」安装。"
        self.box.addWidget(label(text, "scope", True))
        if roots:
            self.box.addWidget(scroll(self.targets, 205), 1)
        else:
            self.box.addWidget(label("暂时没有可写的平台目录。", "muted"))
            self.box.addStretch()
        self.box.addWidget(
            label("选择历史版本会切换本机副本。确认前可核对实际路径和新增问题。", "sub", True)
        )
        self.actions("预览变更")


def install(window, panel, selected):
    if selected["state"] != "published" or not selected["passed"]:
        panel.note("仅可安装评测通过、仍处于发布状态的版本。", True)
        return
    if window.pending_check:
        panel.note("上一项操作正在验证，请稍后再试。", True)
        return
    team_id = panel.snapshot["team"]["id"]
    lib = window.lib
    client = panel.client

    def downloaded(data):
        release = _verified(selected, data)
        raw = decode_bundle(data["bundle"])
        try:
            row = run_busy(panel, "正在核对已安装来源…", lambda: installed(lib, team_id, release))
            dlg = InstallTargets(panel, release, writable(lib), row)
            if not dlg.exec():
                dlg.deleteLater()
                panel.note("已取消，未更改安装位置。")
                return
            roots = dlg.targets.selected()
            dlg.deleteLater()
            snapshot, project = window.snapshot, window.project
            plan = run_busy(
                panel,
                "正在验证团队包和本地影响…",
                lambda: prepare_install(lib, snapshot, project, team_id, release, raw, roots),
            )
            if not plan:
                panel.note("当前版本及已选位置的内容一致，无需重复安装。")
                return

            def guard():
                _verified(release, client.call("detail", id=release["id"]))

            if not confirm_plan(panel, window, plan, guard=guard):
                panel.note("已取消，未更改安装位置。")
                return
            window.refresh()
            message = (
                f"临时目录已切换到 {release['version']}。关闭演练后自动清除。"
                if getattr(window, "walkthrough", False)
                else "本机已写入。验证见「技能体检」，可从「操作历史」恢复。"
            )
            panel.reload(focus_id=release["id"], message=message)
        except TeamError:
            raise
        except (OSError, RuntimeError, LibraryError) as exc:
            panel.note(f"安装未完成。{exc}", True)

    panel.request("download", _payload(selected), downloaded, message="正在获取已发布的技能包…")
