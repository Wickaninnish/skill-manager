"""Inspect one immutable release and confirm changes to its team scope."""

from datetime import datetime
from html import escape

from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from skill_manager.team.bundle import safe_text, validate_cases
from skill_manager.team.protocol import STATES, TeamError

from .dialogs import short_label, text_area
from .evidence_view import EvidenceView
from .widgets import Choice, Panel, button, confirm, label, line, table

CASES = {
    "contains": ("主文件须包含", "例：交付前核对日期"),
    "excludes": ("主文件不得包含", "填入不应出现的文本"),
    "file": ("必须有文件", "例：references/guide.md"),
    "trigger": ("应触发", "填入适用的任务描述"),
    "avoid": ("不应触发", "填入类似但不适用的任务描述"),
    "manual": ("人工验收", "写明要完成的任务和预期结果"),
}


def when(stamp):
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


def skill_name(release):
    name = release["name"]
    if name != release["slug"]:
        name += f"  ({release['slug']})"
    return name


def identity(release):
    return f"{skill_name(release)}   ·   团队版本 {release['version']}"


def summary_label(text, width=685):
    widget = short_label(text, "heading", width)
    widget.setToolTip(escape(text))
    return widget


def state(release):
    return "当前发布版" if release["current"] else STATES[release["state"]]


def assessment(release):
    total = release["checks"]
    if not total:
        return "待评测"
    if release["passed"]:
        return f"{total} 项通过"
    waiting = release.get("waiting", 0)
    failed = release["failed"] - waiting
    if waiting and failed:
        return f"{failed} 项未通过，{waiting} 项待验收"
    return f"{waiting} 项待验收" if waiting else f"{failed} 项未通过"


def manual_status(record):
    if not record:
        return "待验收"
    return "已通过" if record["passed"] else "未通过"


def manual_evidence(record):
    return f"{record['actor']}  ·  {when(record['at'])}\n{record['comment']}"


class SuiteEditor(Panel):
    """Rules are edited as native input rows. Nothing in a package is executed."""

    def __init__(self, parent, release, cases):
        super().__init__(parent, "编辑评测用例", 740, 530)
        self.original = cases
        self.cases = list(cases)
        self.box.addWidget(summary_label(skill_name(release)))
        self.box.addWidget(
            label(
                "保存后应用于本技能后续提交，待审批版本的评测与人工验收结果将失效。"
                "触发检查仅匹配技能名和描述。人工验收需由其他审批者实际核验。",
                "scope",
                True,
            )
        )
        self.grid = table(["检查条件", "文本、相对路径或任务描述", ""], [172, 0, 64], 46)
        self.grid.setAccessibleName("当前技能的团队评测用例")
        self.grid.verticalHeader().show()
        self.grid.verticalHeader().setFixedWidth(34)
        self.grid.setTabKeyNavigation(False)
        self.box.addWidget(self.grid, 1)
        self.hint = label("", "sub", True)
        self.box.addWidget(self.hint)
        self.add = button("添加用例", self.append, "", "plus")
        self.actions("保存用例", self.save, self.add)
        for case in cases:
            self.append(case)
        self.update_state()

    def append(self, case=None):
        index = self.grid.rowCount()
        if index >= 50:
            return
        self.grid.insertRow(index)
        field = QLineEdit(case["value"] if case else "")
        field.setCursorPosition(0)
        field.setAccessibleName("用例内容")
        choice = Choice()
        choice.setAccessibleName("检查条件")
        for key, (name, _) in CASES.items():
            choice.addItem(name, key)
        if case:
            choice.setCurrentIndex(choice.findData(case["kind"]))
        self.grid.setCellWidget(index, 0, choice)
        self.grid.setCellWidget(index, 1, field)
        remove = button("移除", lambda: self.remove(choice), "link")
        self.grid.setCellWidget(index, 2, remove)
        field.textChanged.connect(self.update_state)
        choice.currentIndexChanged.connect(self.update_state)
        if not case:
            self.grid.setCurrentCell(index, 0)
            self.update_state()
            field.setFocus()

    def remove(self, choice):
        for i in range(self.grid.rowCount()):
            if self.grid.cellWidget(i, 0) is choice:
                self.grid.removeRow(i)
                self.update_state()
                break

    def update_state(self):
        self.cases = []
        error = ""
        for i in range(self.grid.rowCount()):
            kind = self.grid.cellWidget(i, 0).currentData()
            field = self.grid.cellWidget(i, 1)
            field.setPlaceholderText(CASES[kind][1])
            field.setAccessibleName(f"第 {i + 1} 条，{CASES[kind][0]}")
            self.grid.cellWidget(i, 2).setAccessibleName(f"移除第 {i + 1} 条用例")
            value = field.text().strip()
            field.setToolTip(escape(value) if len(value) > 24 else "")
            if not error and not 1 <= len(value) <= 300:
                error = f"请为第 {i + 1} 条用例填写 1 至 300 个字符。"
            self.cases.append(dict(kind=kind, value=value))
        size = len(self.cases)
        self.add.setEnabled(size < 50)
        self.hint.setText(
            error
            or (
                f"{size} / 50 条用例。请勿包含绝对路径、令牌或其他私密信息。"
                if size
                else "未设置自定义用例，将仅执行团队基础检查。"
            )
        )
        self.action.setEnabled(not error and self.cases != self.original)
        self.action.setText("保存用例" if size or not self.original else "移除全部用例")

    def save(self):
        try:
            self.cases = validate_cases(self.cases)
        except TeamError as exc:
            self.hint.setText(str(exc))
            return
        self.accept()


class Decision(Panel):
    def __init__(self, parent, release, action, explanation, *, optional=False, danger=False):
        super().__init__(parent, action, 606, 355)
        self.box.addWidget(summary_label(identity(release), 548))
        self.box.addWidget(label(explanation, "warn" if danger else "scope", True))
        self.comment = QPlainTextEdit()
        self.comment.setPlaceholderText("撤回原因，可留空" if optional else "填写原因或审批意见")
        self.comment.setAccessibleName("操作说明")
        self.comment.setTabChangesFocus(True)
        self.box.addWidget(self.comment, 1)
        self.count = label("", "sub")
        self.actions(
            "确认" + action, self.save, extra=self.count, kind="danger" if danger else "primary"
        )
        self.optional = optional
        self.comment.textChanged.connect(self.update_state)
        self.update_state()

    def update_state(self):
        size = len(self.comment.toPlainText().strip())
        self.count.setText(f"{size} / 1000 字   ·   记录会对有权限的成员可见")
        self.action.setEnabled(size <= 1000 and (self.optional or size > 0))

    def save(self):
        try:
            safe_text(self.comment.toPlainText().strip(), 1000, required=not self.optional)
        except TeamError as exc:
            self.count.setText(str(exc))
            return
        self.accept()


class Attestation(Panel):
    """Bind the observation to the original case index, including skipped automatic cases."""

    def __init__(self, parent):
        super().__init__(parent, "记录人工验收", 660, 545)
        self.box.addWidget(summary_label(identity(parent.release), 599))
        self.cases = parent.detail["cases"]
        self.records = parent.records
        self.case = Choice()
        self.case.setAccessibleName("选择人工验收用例")
        first = None
        for index, item in enumerate(self.cases):
            if item["kind"] == "manual":
                status = manual_status(self.records.get(index))
                if first is None and index not in self.records:
                    first = self.case.count()
                self.case.addItem(f"用例 {index + 1}    ·    {status}", index)
        self.case.setCurrentIndex(first or 0)
        self.outcome = Choice()
        self.outcome.setAccessibleName("本次验收结果")
        self.outcome.addItem("选择验收结果")
        self.outcome.addItem("通过", True)
        self.outcome.addItem("未通过", False)
        self.box.addLayout(line(self.case, self.outcome))
        self.task = EvidenceView()
        self.task.setAccessibleName("任务、预期结果及上次验收记录")
        self.box.addWidget(self.task, 3)
        self.comment = QPlainTextEdit()
        self.comment.setAccessibleName("实际结果与验收依据")
        self.comment.setPlaceholderText(
            "实际核验后，填写观察到的结果和判断依据。请勿填写私密内容。"
        )
        self.comment.setTabChangesFocus(True)
        self.box.addWidget(self.comment, 2)
        self.count = label("", "sub")
        self.actions("提交验收", self.save, extra=self.count)
        self.outcome.currentIndexChanged.connect(self.update_state)
        self.comment.textChanged.connect(self.update_state)
        self.case.currentIndexChanged.connect(self.select)
        self.select()

    def select(self):
        index = self.case.currentData()
        sections = [("任务及预期结果", self.cases[index]["value"])]
        if record := self.records.get(index):
            sections.append(("上次验收  ·  " + manual_status(record), manual_evidence(record)))
        self.task.present(sections)
        self.action.setText("更新验收" if index in self.records else "提交验收")
        self.update_state()

    def update_state(self):
        size = len(self.comment.toPlainText().strip())
        decided = self.outcome.currentIndex() > 0
        self.action.setEnabled(decided and 0 < size <= 1000)
        # Never carry observations from a previous case into another one.
        self.case.setEnabled(not size and not decided)
        hint = (
            "切换用例前，请先清空结果和说明"
            if not self.case.isEnabled()
            else "先选用例，再选择验收结果"
        )
        self.count.setText(f"{size} / 1000 字   ·   {hint}")

    def save(self):
        try:
            comment = safe_text(self.comment.toPlainText().strip(), 1000)
        except TeamError as exc:
            self.count.setText(str(exc))
            return
        self.payload = dict(
            index=self.case.currentData(), passed=self.outcome.currentData(), comment=comment
        )
        self.accept()


class ReleaseDetails(Panel):
    """Always use the exact ID and revision that the reviewer just inspected."""

    def __init__(self, parent, detail):
        super().__init__(parent, "版本详情", 785, 601)
        self.detail = detail
        self.records = {row["index"]: row for row in detail.get("attestations", [])}
        self.release = r = detail["release"]
        self.command = None
        self.snapshot = parent.snapshot
        me = self.snapshot["me"]
        admin = me["role"] == "admin"
        reviewer = me["role"] == "reviewer" or admin
        own = r["author_id"] == me["id"]
        pending = r["state"] == "pending"
        self.current = next(
            (
                item
                for item in self.snapshot["releases"]
                if item["slug"] == r["slug"] and item["current"]
            ),
            None,
        )
        self.box.addLayout(
            line(
                summary_label(identity(r), 590),
                None,
                label(state(r), "badge" if r["state"] == "published" else "risk"),
            )
        )
        self.tabs = {}
        names = ["评测结果", "版本说明", "文件清单"]
        if detail["decision_count"]:
            names.append("处理记录")
        for name in names:
            tab = button(name, lambda k=name: self.switch(k), "tab")
            tab.setCheckable(True)
            self.tabs[name] = tab
        self.inspect = button("预览内容", lambda: self.send("inspect"), "link", "file")
        self.inspect.setVisible(own or reviewer or r["state"] == "published")
        self.box.addLayout(line(*self.tabs.values(), None, self.inspect))
        self.manual = (
            reviewer
            and pending
            and not own
            and r["checks"]
            and any(case["kind"] == "manual" for case in detail["cases"])
        )
        self.attest = button("人工验收", self.attestation, "primary" if r.get("waiting") else "")
        self.manual_hint = label("实际完成任务后，逐项记录结果和判断依据。", "sub", True)
        manual_row = line(self.manual_hint, self.attest)
        manual_row.setStretch(0, 1)
        self.box.addLayout(manual_row)
        self.body = EvidenceView()
        self.body.setAccessibleName("团队版本说明与评测结果")
        self.box.addWidget(self.body, 1)
        self.files = text_area()
        self.files.setTabChangesFocus(True)
        self.files.setAccessibleName("文件相对路径、大小及 SHA-256")
        self.box.addWidget(self.files, 1)
        actions = line()
        if reviewer:
            actions.addWidget(button("评测用例", self.suite))
            if pending:
                actions.addWidget(button("重新评测", self.evaluate))
        actions.addStretch()
        if pending and (own or admin):
            actions.addWidget(button("撤回提交", lambda: self.decide("withdraw"), "quiet"))
        if pending and reviewer and not own:
            actions.addWidget(button("驳回", lambda: self.decide("reject"), "danger"))
            approve = button("批准发布", lambda: self.decide("approve"), "primary")
            approve.setEnabled(bool(r["passed"] and r["checks"] and not r["failed"]))
            if not approve.isEnabled():
                approve.setToolTip("评测通过后才能批准发布。")
            actions.addWidget(approve)
        if admin and r["state"] == "published":
            actions.addWidget(button("下架版本", lambda: self.decide("retire"), "danger"))
            if not r["current"]:
                actions.addWidget(button("设为当前版", lambda: self.decide("promote")))
        actions.addWidget(button("关闭", self.reject))
        self.box.addLayout(actions)
        self.switch("评测结果" if pending else "版本说明")

    def switch(self, name):
        for title, tab in self.tabs.items():
            tab.setChecked(title == name)
        files = name == "文件清单"
        manual = bool(self.manual and name == "评测结果")
        self.attest.setVisible(manual)
        self.manual_hint.setVisible(manual)
        self.body.setVisible(not files)
        self.files.setVisible(files)
        r = self.release
        if name == "处理记录":
            names = {
                "approve": "批准发布",
                "reject": "驳回",
                "withdraw": "撤回提交",
                "retire": "下架版本",
                "promote": "设为当前版",
            }
            log = self.detail["decisions"]
            total = self.detail["decision_count"]
            self.body.present(
                [
                    ("", f"共 {total} 条，显示最近 {len(log)} 条。"),
                    *(
                        (
                            f"{names[e['action']]}  ·  {e['actor']}  ·  {when(e['at'])}",
                            e["comment"] or "未填写原因",
                        )
                        for e in log
                    ),
                ]
            )
            return
        if files:
            if not self.files.toPlainText():
                self.files.setPlainText(
                    "\n\n".join(
                        f"{f['path']}   ·   {f['size']:,} 字节"
                        + (f"   ·   POSIX 执行位 {f['execute']:03o}" if "execute" in f else "")
                        + f"\nSHA-256   {f['sha256']}"
                        for f in self.detail["files"]
                    )
                    or "未列出文件"
                )
            return
        if name == "版本说明":
            self.body.present(
                [
                    ("提交人", f"{r['author']}   ·   {when(r['created'])}"),
                    ("提交说明", r["notes"]),
                    ("适用场景", r["description"]),
                    ("处理人", r["reviewer"]),
                    ("处理意见", r["comment"]),
                    ("变更说明", r["change_comment"]),
                    (
                        "技能包",
                        f"文件内版本   {r['package_version'] or '未标注'}\n内容指纹   {r['digest']}",
                    ),
                ]
            )
            return
        summary = assessment(r)
        info = "静态评测只检查文件和匹配条件，仍需核对内容、来源和适用范围。"
        if r["state"] == "pending":
            if not r["checks"]:
                info = "请审批者按当前用例重新评测，通过后才能发布。"
            if self.snapshot["me"]["id"] == r["author_id"]:
                info += " 本版本由你提交，需其他审批者处理。"
        sections = []
        approval = self.detail.get("approval")
        latest = self.detail.get("reevaluation")
        if approval and latest:
            original = approval["report"]
            decision = approval["decision"]
            heading = f"批准时评测   ·   {decision['actor']}   ·   {when(decision['at'])}"
            if original:
                sections.extend(
                    self._report(
                        original,
                        f"{heading}   ·   {len(original['results'])} 项通过",
                        f"规则修订 {original['suite_revision']}   ·   {decision['comment']}",
                    )
                )
            else:
                sections.append(
                    (heading, "旧版服务已切换过此版本，未保存批准时的完整评测。请另查原审批资料。")
                )
                attempts = approval.get("legacy_attempts", [])
                if attempts:
                    sections.append(
                        ("早期人工记录", f"列出最近 {len(attempts)} 条，无法确认哪些用于批准。")
                    )
                    for attempt in attempts:
                        sections.append(
                            (
                                f"评测 {attempt['evaluation']} · 用例 {attempt['index'] + 1} · {manual_status(attempt)}",
                                f"{attempt['task']}\n{manual_evidence(attempt)}",
                            )
                        )
            switch = latest["decision"]
            summary = f"最近切版重评   ·   {summary}"
            info = (
                f"规则修订 {latest['suite_revision']}   ·   {switch['actor']}   ·   "
                f"{when(switch['at'])}\n{switch['comment']}\n{info}"
            )
        elif approval:
            summary = f"批准时评测   ·   {summary}"
        elif r["state"] in ("published", "retired"):
            info = "服务仅返回一份评测，无法区分批准与后续重评。\n" + info
        sections.extend(self._report(self.detail, summary, info))
        self.body.present(sections)

    @staticmethod
    def _report(evidence, summary, info):
        cases = evidence["cases"]
        results = evidence["results"]
        records = {row["index"]: row for row in evidence["attestations"]}
        sections = [(f"{summary}   ·   {len(cases)} 条自定义用例", info)]
        for index, test in sorted(enumerate(results, -3), key=lambda row: row[1]["passed"]):
            status = "通过" if test["passed"] else "未通过"
            text = test["detail"] or test["name"]
            if index >= 0:
                case = cases[index]
                if case["kind"] == "manual":
                    record = records.get(index)
                    status = manual_status(record)
                    if record:
                        text = manual_evidence(record)
                text = f"{case['value']}\n{text}"
            sections.append((f"{status}  {test['name']}", text))
        if not results:
            sections.extend(
                (f"用例 {i}   ·   {CASES[c['kind']][0]}", c["value"])
                for i, c in enumerate(cases, 1)
            )
        return sections

    def attestation(self):
        dialog = Attestation(self)
        if dialog.exec():
            self.send("attest", **dialog.payload)

    def evaluate(self):
        if self.records and not confirm(
            self,
            "重新评测会清空本版人工验收结果",
            f"现有 {len(self.records)} 条结果将失效，需重新核验并逐项记录。继续重新评测吗？",
            "重新评测",
        ):
            return
        self.send("evaluate")

    def send(self, op, **fields):
        if op != "suite":
            fields.update(id=self.release["id"], revision=self.release["revision"])
        self.command = op, fields
        self.accept()

    def suite(self):
        slug = self.release["slug"]
        dialog = SuiteEditor(self, self.release, self.snapshot["suites"].get(slug, []))
        if dialog.exec():
            self.send(
                "suite", slug=slug, cases=dialog.cases, revision=self.snapshot["team"]["revision"]
            )

    def decide(self, kind):
        current = self.current["version"] if self.current else "无"
        action, explanation = {
            "approve": (
                "批准发布",
                f"通过后此版成为团队当前版。原当前版为 {current}，本机副本不会自动更新。",
            ),
            "reject": (
                "驳回",
                "该版本不会发布。请说明需要修改的内容，方便提交人修订后提交新版本。",
            ),
            "withdraw": ("撤回提交", "撤回后该版本不再进入审批。再次提交时请使用新的团队版本号。"),
            "retire": ("下架版本", "下架后团队成员不能再下载该版本。已安装的本机副本会保留。"),
            "promote": (
                "设为当前版",
                f"当前发布版为 {current}。切换后成员默认看到所选版本，已安装副本会保留。",
            ),
        }[kind]
        dialog = Decision(
            self,
            self.release,
            action,
            explanation,
            optional=kind == "withdraw",
            danger=kind in ("retire", "reject", "withdraw"),
        )
        if not dialog.exec():
            return
        comment = dialog.comment.toPlainText().strip()
        if kind in ("approve", "reject"):
            self.send("review", approve=kind == "approve", comment=comment)
        elif kind == "promote":
            self.send(kind, base=self.current["id"] if self.current else 0, comment=comment)
        else:
            self.send(kind, comment=comment)
