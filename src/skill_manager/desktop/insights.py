"""Per-skill actions over a read-only copy of the current library inventory."""

from __future__ import annotations

from collections import defaultdict
from functools import partial
from types import SimpleNamespace

from PySide6.QtCore import QObject, QRect, QRunnable, Qt, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from skill_manager.library.diagnostics import diagnose, inventory
from skill_manager.library.health import PRIORITIES, batch_reason, order, priority
from skill_manager.library.paths import long_path
from skill_manager.library.projects import Journal
from skill_manager.library.validation import donors

from .widgets import AMBER, MUTED, Choice, button, divider, icon, label, line, notice, skill_tile

ALL = "全部"
WORK = "待处理"
ADVICE = "可优化"
COPIES = "同名多份"
REASONS = {
    "missing": "缺少引用文件",
    "collision": "同名冲突",
    "listed-duplicate": "同名启用",
    "variants": "内容不同",
    "exact": "内容相同",
    "near": "指令相近",
    "trigger": "触发重叠",
    "cycle": "循环引用",
    "package": "检查文件",
    "dependency": "缺少依赖",
    "metadata": "描述不全",
    "instruction": "指令疑点",
    "resource": "资源重叠",
    "skill-dependency": "技能依赖",
}


class Findings:
    """One visible status per name. Keep every underlying issue and source."""

    def __init__(self, report=None, ignored=()):
        self.report = report
        self.by_row = defaultdict(list)
        self._matches = {}
        if not report:
            return
        for issue in report.issues:
            if issue.level == "未核实" or issue.signature in ignored:
                continue
            for owner in {report.units[uid].owner for uid in issue.ids}:
                self.by_row[owner].append(issue)

    def for_rows(self, rows, states=None, *, paths=None):
        # Text edits often leave most groups unchanged. Keep only the last visible
        # scope and the last project scope per owner, for this report alone.
        if not rows:
            return []
        slot = (rows[0].key, bool(states))
        scope = (
            tuple(r.key for r in rows),
            frozenset(states or ()),
            None if paths is None else frozenset(paths),
        )
        previous = self._matches.get(slot)
        if previous and previous[0] == scope:
            return list(previous[1])
        found = {
            i.identity: i
            for r in rows
            for i in self.by_row.get(r.key, ())
            if (not states and paths is None)
            or any(
                u.owner == r.key
                and (not states or u.state in states)
                and (paths is None or u.path in paths)
                for u in (self.report.units[k] for k in i.ids)
            )
        }
        result = sorted(found.values(), key=lambda issue: order(self.report, issue))
        self._matches[slot] = (scope, tuple(result))
        return result


def status(issues):
    if not issues:
        return ""
    return WORK if issues[0].level in ("严重", "警告") else ADVICE


class Ready(QObject):
    done = Signal(int, object, str)


class Inspect(QRunnable):
    """Never touch the live Library, write history, invoke a model or run skill scripts."""

    def __init__(self, window, generation):
        super().__init__()
        self.ready = Ready()
        self.generation = generation
        self.project = window.project
        self.snapshot = window.snapshot
        self.home = window.home
        self.rows = list(window.rows)
        self.roots = window.lib.roots
        self.errors = list(window.lib.errors)
        self.folder = window.lib.folder

    def run(self):
        try:
            units = inventory(
                SimpleNamespace(roots=self.roots), self.rows, self.snapshot, self.project
            )
            report = diagnose(units, self.snapshot.warning, self.errors, home=self.home)
            report.project = self.project.resolve() if self.project else None
            ignored = (
                Journal(self.folder, self.project or self.folder).ignored()
                if long_path(self.folder / "governance.db").exists()
                else set()
            )
            result = Findings(report, ignored)
        except Exception as exc:
            self.ready.done.emit(self.generation, None, str(exc))
        else:
            self.ready.done.emit(self.generation, result, "")


def compact(text, width, widget, mode=Qt.TextElideMode.ElideMiddle):
    return widget.fontMetrics().elidedText(text, mode, width)


def wrap(text, kind="caption"):
    result = label(text, kind, True)
    result.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    result.setToolTip(text)
    return result


class ElidedLabel(QLabel):
    """The inspector can be dragged wider without reloading the selected evidence."""

    def __init__(self, kind="sub"):
        super().__init__()
        self.value = ""
        self.setObjectName(kind)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_value(self, value):
        self.value = value
        self.setAccessibleName(value)
        self.setToolTip(value)
        self.setText(compact(value, self.width(), self))

    def resizeEvent(self, event):
        self.setText(compact(self.value, event.size().width(), self))
        super().resizeEvent(event)


class Inspector(QFrame):
    """Show the decision alongside the skill. Nothing is checked for batch changes."""

    def __init__(self, parent, dialog=None):
        super().__init__()
        self.dialog = dialog
        self.host = parent
        self.setObjectName("evidence")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.mark = label("")
        self.title = ElidedLabel("name")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.facts = ElidedLabel()
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(self.title)
        head.addWidget(self.facts)
        self.previous_skill = button("", partial(self.step_skill, -1), "stepSkill", "up")
        self.next_skill = button("", partial(self.step_skill, 1), "stepSkill", "down")
        steps = line(self.previous_skill, self.next_skill)
        steps.setSpacing(2)
        header = line(self.mark, head, steps)
        header.setStretch(1, 1)
        header.setContentsMargins(16, 15, 12, 12)
        layout.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("transparent")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll)
        self.setMinimumWidth(324)
        self.setMaximumWidth(560)
        self.action = self.row = None

    def step_skill(self, offset):
        # Scans can reorder or replace the results while a modal preview is open.
        groups = self.host.groups
        keys = {r.key for r in self.rows}
        current = next((i for i, g in enumerate(groups) if keys == {r.key for r in g}), None)
        if current is None:
            if self.dialog:
                self.dialog.reject()
            return
        target = current + offset
        if not 0 <= target < len(groups):
            return
        self.host.grid.setCurrentCell(target, 2)
        self.host.grid.scrollToItem(self.host.grid.item(target, 2))
        if self.dialog:
            self.show_rows(groups[target], self.host.visible_findings(groups[target]), target)

    def show_rows(self, rows, issues, position):
        old = self.scroll.takeWidget()
        if old:
            old.hide()
            old.deleteLater()
        self.choose_buttons = {}
        self.rows = rows
        self.findings = issues
        self.action = None
        self.issue = None
        content = QWidget()
        content.setObjectName("paper")
        box = QVBoxLayout(content)
        box.setContentsMargins(16, 0, 16, 15)
        box.setSpacing(8)
        self.scroll.setWidget(content)
        if not rows:
            return
        row = rows[0]
        self.row = row
        self.report = self.host.findings.report
        tile = QPixmap(80, 80)
        tile.fill(Qt.GlobalColor.transparent)
        painter = QPainter(tile)
        painter.scale(2, 2)
        skill_tile(painter, QRect(0, 0, 40, 40), row.pkg.name, len(rows) > 1)
        painter.end()
        tile.setDevicePixelRatio(2)
        self.mark.setPixmap(tile)
        self.title.set_value(row.pkg.name)
        categories = {r.category or "未分类" for r in rows}
        category = next(iter(categories)) if len(categories) == 1 else "多个分类"
        facts = [category, f"{len(rows)} 份来源", *row.tags]
        self.facts.set_value("   ·   ".join(facts))
        n = len(self.host.groups)
        for control, delta, title in (
            (self.previous_skill, -1, "上一个技能"),
            (self.next_skill, 1, "下一个技能"),
        ):
            control.setVisible(n > 1)
            control.setEnabled(0 <= position + delta < n)
            control.setAccessibleName(title)
            hint = f"{title}    当前第 {position + 1} 项，共 {n} 项"
            control.setToolTip(hint)
        if self.dialog:
            caption = f"技能详情    {position + 1} / {n}"
            self.dialog.headline.setText(caption)
        self.comparison = wrap(self.compare_plan(row.pkg.name), "scope")
        if self.comparison.text():
            box.addWidget(self.comparison)
        else:
            self.comparison.hide()
        box.addWidget(divider())
        if issues:
            self.report_link = button("查看体检", self.open_report, "link")
            box.addLayout(
                line(
                    label("检查结果", "heading"),
                    None,
                    self.report_link,
                )
            )
            selected = next(
                (i for i, issue in enumerate(issues) if issue.signature == self.host.chosen_issue),
                0,
            )
            if len(issues) > 1:
                self.choices = Choice()
                self.choices.setAccessibleName("选择此技能的诊断结果")
                self.choices.addItems(
                    [f"{i + 1}/{len(issues)}   {item.title}" for i, item in enumerate(issues)]
                )
                self.choices.setSizeAdjustPolicy(
                    Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
                )
                self.choices.setCurrentIndex(selected)
                self.choices.currentIndexChanged.connect(self.choose_issue)
                box.addWidget(self.choices)
            self.focus = QVBoxLayout()
            self.focus.setSpacing(10)
            box.addLayout(self.focus)
            self.explain(selected)
        else:
            box.addSpacing(4)
            box.addWidget(label("适用场景", "heading"))
            summary = row.pkg.description or "技能没有提供触发描述。"
            box.addWidget(wrap(summary[:205] + ("…" if len(summary) > 205 else "")))
        box.addSpacing(5)
        box.addWidget(divider())
        locations = {r.key: self.host.visible_locations(r) for r in rows}
        self.shown_paths = {p for group in locations.values() for p in group.values()}
        self.details = button("查看详情", lambda: self.host.details(row), "link")
        self.details.setToolTip("打开技能详情、分类与标签")
        links = line(label("来源与版本", "heading"), None)
        if self.host.project and self.shown_paths:
            links.addWidget(button("查看技能表现", self.open_performance, "link", "growth"))
        links.addWidget(self.details)
        box.addLayout(links)
        known = self.host.snapshot.named(row.pkg.name)
        can_choose = self.choose_allowed()
        shown = self.shown_paths
        if known - shown or (
            len(known) > 1 and len(shown) > len(known) and self.host.view != "当前项目"
        ):
            box.addWidget(button(f"查看项目中全部 {len(known)} 份同名来源", self.show_all, "link"))
        elif len(known) > 1 and self.host.snapshot.entries.keys() - self.host.snapshot.names.keys():
            box.addWidget(wrap("部分清单条目缺少技能名，暂时无法核实唯一启用。"))
        visible = rows if can_choose else rows[:5]
        for r in visible:
            source = self.host.sources[r.key]
            current = locations[r.key]
            platform = "、".join(source.platforms[k] for k in current) or source.title
            title = button("", partial(self.host.source_details, r), "source", "folder")
            title.setText(compact(platform, 127, title).replace("&", "&&"))
            title.setAccessibleName(f"查看 {platform} 的 {r.pkg.name}")
            title.setToolTip(source.info)
            version = label(compact(source.version, 88, title), "muted")
            version.setToolTip(source.version)
            path = next(iter(current.values()), r.folder)
            select = None
            if can_choose and path in known:
                select = button("只用这份", partial(self.choose_source, known, path), "small")
                select.setToolTip("起草 CLI 启动方案，核实仅启用这一份。不会卸载文件或更改桌面端。")
                select.setAccessibleName(
                    f"只用这份 {r.pkg.name}，{platform}，{source.version}，{path}"
                )
                select.setAccessibleDescription(select.toolTip())
                self.choose_buttons[path] = select
                title.setText(compact(source.title, 98, title).replace("&", "&&"))
                version.setText(compact(source.version, 61, title))
            box.addLayout(line(title, None, version, *([select] if select else [])))
            sub = ElidedLabel()
            display = str(path)
            if path.is_relative_to(self.host.home):
                display = "~/" + path.relative_to(self.host.home).as_posix()
            if len(current) > 1:
                display = f"{len(current)} 个安装位置，查看详情"
            sub.set_value(display)
            sub.setToolTip(source.info)
            profile = self.host.profile_snapshot
            in_plan = profile and len(current) == 1 and path in profile.entries
            summary = source.states[next(iter(current))] if len(current) == 1 else source.summary
            if in_plan:
                summary = "方案启用" if profile.entries[path] else "方案停用"
            state = label(summary, "good" if summary in ("已启用", "方案启用") else "sub")
            state.setToolTip(source.info)
            path_line = line(sub, state)
            path_line.setStretch(0, 1)
            box.addLayout(path_line)
        if len(rows) > len(visible):
            box.addWidget(
                button(f"另有 {len(rows) - 5} 份来源", lambda: self.host.details(row), "link")
            )
        box.addStretch()
        box.addSpacing(4)
        if self.host.project and shown.intersection(self.host.snapshot.entries):
            box.addWidget(button("设置 CLI 启动方案", self.set_project, "", "sliders"))
        self.scroll.verticalScrollBar().setValue(0)

    def focus_action(self):
        target = self.choices if len(self.findings) > 1 else self.action or self.details
        self.scroll.ensureWidgetVisible(target)
        target.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def choose_issue(self, index):
        if index >= 0:
            self.host.picked = self.row.pkg.name.casefold()
            self.host.chosen_issue = self.findings[index].signature
            self.explain(index)

    def open_performance(self):
        if self.dialog:
            self.dialog.accept()
        self.host.evolution(self.row.pkg.name, source_paths=self.shown_paths)

    def compare_plan(self, name):
        normal = self.host.snapshot
        known = normal.named(name)
        if normal.warning or not known:
            return ""
        count = sum(normal.entries[p] for p in known)
        ordinary = f"普通 Codex    启用 {count} / {len(known)} 份"
        profile = self.host.profile_snapshot
        if not profile:
            if self.host.has_plan:
                return ordinary + "\nCLI 启动方案    待核对"
            return ordinary if len(known) > 1 else ""
        active = [p for p in profile.named(name) if profile.entries[p]]
        if len(active) == 1 and len(known) > 1 and profile.entries.keys() <= profile.names.keys():
            path = active[0]
            source = next(
                (s for s in self.host.sources.values() if path in s.locations.values()), None
            )
            version = source.version if source and source.version != "未标版本" else ""
            selected = f"仅启用 {version or path.name}"
        else:
            selected = f"启用 {len(active)} 份"
        return ordinary + f"\nCLI 启动方案    {selected}"

    def show_all(self):
        if self.dialog:
            self.dialog.accept()
        name = self.row.pkg.name
        self.host.navigate("当前项目")
        self.host.search.setText(name)

    def choose_source(self, known, path):
        if self.dialog:
            self.dialog.accept()
        self.host.projects(self.row.pkg.name, {p: p == path for p in known})

    def set_project(self):
        if self.dialog:
            self.dialog.accept()
        self.host.projects(self.row.pkg.name)

    def open_report(self):
        if self.dialog:
            self.dialog.accept()
        self.host.diagnostics(self.row.pkg.name, signature=self.issue.signature)

    def choose_allowed(self):
        rows = self.rows
        known = {
            p
            for r in rows
            for p in self.host.sources[r.key].locations.values()
            if p in self.host.snapshot.entries
        }
        return (
            bool(self.host.project)
            and not self.host.snapshot.warning
            and len(known) > 1
            and known == self.host.snapshot.named(rows[0].pkg.name)
            and self.host.snapshot.entries.keys() <= self.host.snapshot.names.keys()
            and len(rows) == len(known)
            and all(len(self.host.sources[r.key].locations) == 1 for r in rows)
        )

    def explain(self, index):
        if index < 0:
            return
        while self.focus.count():
            item = self.focus.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        finding = self.findings[index]
        self.issue = finding
        self.candidates = donors(self.report, finding)
        urgent = status([finding]) == WORK
        group = QFrame()
        group.setObjectName("issue")
        group.setProperty("urgent", urgent)
        v = QVBoxLayout(group)
        v.setSpacing(8)
        v.setContentsMargins(12, 11, 12, 11)
        self.focus.addWidget(group)
        sign = label("")
        sign.setFixedSize(18, 18)
        sign.setPixmap(
            icon("alert" if urgent else "info", AMBER if urgent else MUTED).pixmap(17, 17)
        )
        title = (
            finding.title if len(self.findings) == 1 else PRIORITIES[priority(self.report, finding)]
        )
        v.addLayout(line(sign, wrap(title, "risk" if urgent else "heading")))
        evidence = finding.evidence
        if finding.missing:
            u = self.report.units[finding.ids[0]]
            source = self.host.sources.get(u.owner)
            name = source.title if source else u.path.name
            reference = finding.evidence.split("  ", 1)[0]
            evidence = f"{name} · {reference}\n{finding.missing}"
        v.addWidget(wrap(evidence))
        advice = finding.advice
        action, handler = "查看体检", self.open_report
        if finding.missing:
            advice = (
                batch_reason(u, finding.missing, self.candidates)
                or "找到匹配副本。可先预览，或在体检中批量补齐。"
            )
        if self.candidates:
            action, handler = "预览补齐", self.repair
        elif len(finding.ids) == 2 and not any(self.report.units[k].listing for k in finding.ids):
            action, handler = "比较来源", self.compare
            if finding.rule == "collision":
                advice = (
                    "比较差异后，选「只用这份」起草 CLI 启动方案。"
                    if self.choose_allowed()
                    else "比较来源后，可在 CLI 启动方案中指定启用范围。"
                )
                profile = self.host.profile_snapshot
                if (
                    profile
                    and sum(profile.entries[p] for p in profile.named(self.row.pkg.name)) == 1
                ):
                    advice = "启动方案已消除同名冲突。普通 Codex 保持原设置。"
        elif self.row.problem:
            action, handler = "查看本地副本", lambda: self.host.source_details(self.row)
        v.addWidget(wrap(advice, "sub"))
        self.report_link.setVisible(action != "查看体检")
        self.action = button(action, handler, "primary")
        self.ignore = button("忽略此项", self.suppress, "quiet")
        v.addLayout(line(self.action, self.ignore, None))

    def repair(self):
        from .diagnosis import repair_reference

        if repair_reference(self.host, self.report, self.issue, self.candidates):
            if self.dialog:
                self.dialog.accept()
            self.host.refresh()

    def compare(self):
        from .diagnosis import compare_sources

        compare_sources(self.host, self.report, self.issue)

    def suppress(self):
        folder = self.host.lib.folder
        try:
            journal = Journal(folder, self.host.project or folder)
            journal.ignore(self.issue.signature, True)
            ignored = journal.ignored()
        except Exception as exc:
            notice(self.dialog or self.host, "未能更新忽略记录", exc)
            return
        if self.dialog:
            self.dialog.accept()
        self.host.receive_findings(self.host.generation, Findings(self.report, ignored), "")
        self.host.note("已忽略这条提示，可在「技能体检 → 已忽略」恢复。")
