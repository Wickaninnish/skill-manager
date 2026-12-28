"""Review changes, inspect the original evidence and record hands-on checks."""

from PySide6.QtWidgets import QLineEdit, QScrollArea, QVBoxLayout, QWidget

from skill_manager.library import review_log
from skill_manager.library.experience import IMPROVE, ROUTE

from . import retrospective
from .widgets import Choice, Panel, label, line, notice


def blocked(panel, proposal):
    if proposal.kind == IMPROVE and not panel.writable(proposal.path):
        return "来源只读或尚未同步，请先核对安装位置。"
    if proposal.kind == ROUTE and panel.routes.get(proposal.path) != proposal.name.casefold():
        return "未核实该来源在本项目启用，请先检查项目设置。"
    return ""


def anchors(sections):
    headings = [title for title, _ in sections]
    return [
        next((title for title in headings if title.startswith(prefix)), "")
        for prefix in (
            "观察与判断",
            ("原文", "建议替换", "追加到", "建议正文", "实际采用"),
            "建议验收用例",
        )
    ]


def present(panel, entry, action):
    p = entry.proposal
    record = next(
        (r for r in panel.records if r["proposal"] == entry.key and r["state"] != "已撤回"), None
    )
    if record:
        action("查看改进历史", lambda: panel.show_decision(record["id"]))
    scope = [(p.kind, p.name or p.trigger), ("技能来源", p.path)]
    try:
        if entry.key not in panel.opened:
            panel.opened[entry.key] = entry.open(panel.tasks, panel.available)
        packet, result = panel.opened[entry.key]
    except (OSError, ValueError) as exc:
        if record:
            if record.get("review_summary"):
                return [
                    (
                        "已采用 · 只读",
                        "原始证据或技能已改变。以下是确认时的记录，验证结果见改进历史。",
                    ),
                    ("观察与判断", record["review_summary"]),
                    ("Codex 原建议", record.get("review_advice")),
                    ("实际采用", record["advice"]),
                    ("建议验收用例", "\n\n".join(record.get("review_checks", []))),
                    *scope,
                ]
            return scope + [("已处理", "原始证据或技能已改变，请在改进历史中查看处理记录。")]
        current = next((q for q in panel.pending if q.key == p.key), None)
        if not current and not blocked(panel, p):
            current = p
        if current:
            action("重新复盘", lambda: panel.edit(current, start=True, retry=True))
        return scope + [
            ("需重新核对 · 已停用原建议", str(exc)),
            ("下一步", "在改进建议或技能表现中用最新任务重新复盘。"),
        ]

    keys = [packet.ids[n - 1] for n in result["evidence"]]
    if keys:
        action("引用任务", lambda: panel.show_tasks(keys), "link")
    sections = retrospective.sections_for(packet, result, panel.tasks)
    if entry.origin == "历史回放":
        sections.append(
            (
                "历史回放",
                "复用先前的 Codex 返回，时间为本地回放时间。未重新发送材料，引用任务按本项目历史重新核对。",
            )
        )
    if p.path:
        sections.insert(1, ("技能来源", p.path + "  ·  " + packet.digest[:12]))
    limit = blocked(panel, p)
    if record:
        sections.insert(0, (record["state"], "此为原始复盘。最终采用的内容和用例状态见改进历史。"))
    elif limit:
        sections.insert(0, ("暂不可采用", limit))
    else:
        action("重新复盘", lambda: panel.edit(p, start=True, retry=True), "link")
        if result["decision"] == "revise":
            action("审阅改动", lambda: panel.edit(p, saved=(packet, result)))
    return sections


class Checks(Panel):
    def __init__(self, parent, record, previous):
        super().__init__(parent, f"验收用例  ·  #{record['id']}", 650, 528)
        self.box.addWidget(
            label(
                "按实际测试结果填写。这里只保存人工结论，不执行命令，不计入真实任务通过率。",
                "muted",
                True,
            )
        )
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("transparent")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 12, 2)
        self.fields = []
        for i, (check, (state, note)) in enumerate(
            zip(record["review_checks"], previous, strict=True), 1
        ):
            layout.addWidget(label(f"{i}.  {check}", "muted", True))
            choice = Choice()
            choice.setAccessibleName(f"用例 {i} 结果")
            choice.addItems(review_log.STATES)
            choice.setCurrentText(state)
            text = QLineEdit(note)
            text.setPlaceholderText("实测情况或未通过原因（选填）")
            text.setMaxLength(128)
            text.setAccessibleName(f"用例 {i} 验收备注")
            layout.addLayout(line(choice, text))
            layout.addSpacing(8)
            self.fields.append((choice, text))
        layout.addStretch(1)
        scroll.setWidget(content)
        self.box.addWidget(scroll, 1)
        self.actions("保存验收", lambda: self.save(parent, record, previous))

    def save(self, panel, record, previous):
        results = [[c.currentText(), t.text().strip()] for c, t in self.fields]
        try:
            panel.store.refresh_history(panel.lib.history())
            review_log.record_results(panel.store, record, results, previous)
        except Exception as exc:
            notice(self, "未保存验收", exc)
            return
        self.accept()


def verification(panel, record, sections, action):
    if not record.get("review_checks"):
        return
    previous = review_log.results_for(panel.store, record)
    passed = sum(s == "通过" for s, _ in previous)
    failed = sum(s == "未通过" for s, _ in previous)
    title = f"用例验收  ·  通过 {passed}  ·  未通过 {failed}  ·  未验证 {len(previous) - passed - failed}"
    items = [
        f"{i}.  {state}　{check}" + (f"\n实测　{note}" if note else "")
        for i, (check, (state, note)) in enumerate(
            zip(record["review_checks"], previous, strict=True), 1
        )
    ]
    if failed:
        items.insert(0, "有用例未通过，请核对原因。可在改进历史中撤回本次改进。")
    sections.append((title, "\n\n".join(items)))
    if record["state"] == "已采用":

        def record_checks():
            if Checks(panel, record, previous).exec():
                panel.message = "用例结果已保存。真实任务仍按各轮验收独立统计。"
                panel.reload()

        action("验收用例", record_checks, "link")
