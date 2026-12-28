"""Read-only comparison for one accepted change, with links back to task feedback."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView

from skill_manager.library.experience import (
    CREATE,
    IMPROVE,
    MIN_RATED,
    REDO,
    ROUTE,
    UNKNOWN,
    compare,
)

from .evidence_view import EvidenceView
from .widgets import AMBER, INK, TEAL, Choice, Panel, button, cell, label, line, table


def _rate(m):
    return f"{m['passed'] / m['rated']:.1%}" if m["rated"] else "—"


def _progress(m):
    return (
        f"通过 {m['passed']}/{m['rated']}  ·  返工 {m['redo']}  ·  待验收 {m['count'] - m['rated']}"
        if m["rated"]
        else f"{m['count']} 轮待验收"
        if m["count"]
        else "暂无可比任务"
    )


def _guidance(before, after, verdict):
    if verdict == "样本不足":
        if before["count"] < MIN_RATED:
            return "调整前可比任务不足。可先核对调整后的实际交付和返工原因，暂不判断趋势。"
        missing = [
            f"{name}还需 {MIN_RATED - m['rated']} 轮"
            for name, m in (("调整前", before), ("调整后", after))
            if m["rated"] < MIN_RATED
        ]
        return "按实际交付结果补充验收，" + "、".join(missing) + "。"
    diff = after["passed"] / after["rated"] - before["passed"] / before["rated"]
    text = f"通过占比变化 {diff * 100:+.1f} 个百分点。"
    if "回退" in verdict:
        return text + "复测仍有问题时，可在改进历史中撤回。"
    return text + "请结合任务难度、其他参与技能和返工原因复核。"


def _scope(record, result, created_sources):
    kind = record["kind"]
    if kind in (IMPROVE, CREATE):
        if not result.new:
            return "无法核对当时的文件操作，缺少版本证据的任务暂不计入。"
        if kind == IMPROVE:
            scope = (
                "按同一来源的实际使用跟踪，不限制任务摘要。任务难度可能不同。"
                if result.source_scope
                else "同一来源、匹配适用场景，且有读取或执行证据。"
            )
            scope += f"\n{record['path']}\n技能包指纹  {result.old[:12]} → {result.new[:12]}"
        else:
            scope = (
                "调整前按检查记录筛选，任务目的可能不同。"
                if record.get("workflow") == "release-checks"
                else "调整前按适用场景筛选。"
            )
            scope += f"调整后只计已核实分发位置的实际使用。\n新技能包指纹  {result.new[:12]}"
            if not created_sources:
                return scope + "\n未找到分发副本，请先到「我的技能」核对安装位置。"
        return (
            scope
            + "\n采用时已回读的副本，完成任务后读取历史即可核对。其他来源需在任务前后各读取一次。"
        )
    scope = "按适用场景筛选，调整后仅计实际提供过此提示的任务。"
    if kind == ROUTE:
        scope += "两组都需有同一来源的技能使用证据，技能版本可能不同。"
    return scope + "可以在「项目经验」检查提示是否已接入。"


def _groups(result):
    rows = result.after + result.before
    yield "调整后需返工", [t for t in result.after if t.feedback == REDO]
    yield "待验收", [t for t in rows if t.feedback == UNKNOWN]
    yield "调整后", result.after
    yield "调整前", result.before
    for why, items in result.omitted.items():
        yield "未计入 · " + why, items


def _signals(m):
    measured = m["measured"]
    duration = f"{m['seconds']} 秒" if m["seconds"] is not None else "未知"
    usage = f"{m['tokens']:,} Tokens（{measured} 轮可见）" if measured else "未知"
    if m["cached_measured"]:
        usage += f"，其中缓存输入 {m['cached_input']:,} Tokens"
    return (
        f"疑似纠正 {m['corrections']} 轮，失败操作 {m['failures']} 次，耗时中位数 {duration}。"
        f"整轮用量 {usage}。"
    )


class Outcomes(Panel):
    def __init__(self, parent, record, result, created_sources):
        super().__init__(
            parent, f"验证效果  ·  #{record['id']}  {record['name'] or record['kind']}", 710, 552
        )
        before, after, verdict = result.summary()
        self.box.addWidget(
            label(
                verdict + "  ·  " + _guidance(before, after, verdict),
                "warn" if "回退" in verdict else "scope",
                True,
            )
        )
        self.grid = table(
            ["阶段", "可比任务", "通过 / 验收", "需返工", "待验收", "通过占比"],
            [90, 95, 118, 92, 92, 0],
            35,
        )
        self.grid.setAccessibleName("同类任务调整前后对比")
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.grid.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.grid.setRowCount(2)
        for i, m in enumerate((before, after)):
            cell(self.grid, i, 0, "调整后" if i else "调整前", TEAL if i else INK)
            cell(self.grid, i, 1, m["count"])
            cell(self.grid, i, 2, f"{m['passed']} / {m['rated']}" if m["rated"] else "—")
            cell(self.grid, i, 3, m["redo"], AMBER if m["redo"] else INK)
            cell(self.grid, i, 4, m["count"] - m["rated"])
            cell(self.grid, i, 5, _rate(m))
        self.grid.ensurePolished()
        self.grid.setFixedHeight(self.grid.horizontalHeader().sizeHint().height() + 76)
        self.box.addWidget(self.grid)
        self.details = EvidenceView()
        self.details.setAccessibleName("效果验证依据")
        excluded = "  ·  ".join(f"{why} {len(rows)} 轮" for why, rows in result.omitted.items())
        notes = [
            t.feedback + "  ·  " + t.note for t in result.after if t.note and t.feedback != UNKNOWN
        ]
        self.details.present(
            [
                ("核对范围", _scope(record, result, created_sources)),
                ("未计入对比", excluded),
                ("调整后验收备注 · 最近三条", "\n".join(notes[:3])),
                (
                    "判断依据",
                    f"只计完整结束的任务，排除纠正轮次和主动排除项。前后各至少 {MIN_RATED} 轮人工验收，"
                    "通过占比变化超过 10 个百分点时提示趋势。验收针对整轮任务，无法据此确认因果。"
                    "疑似纠正、命令失败和用量仅供参考。",
                ),
                ("调整前", _signals(before)),
                ("调整后", _signals(after)),
            ]
        )
        self.box.addWidget(self.details, 1)
        self.group = Choice()
        self.group.setAccessibleName("选择关联任务")
        for name, rows in _groups(result):
            if rows:
                self.group.addItem(f"{name}  ·  {len(rows)} 轮", [t.key for t in rows])
        self.open_tasks = button("核对任务", self.accept, "primary")
        if not self.group.count():
            self.group.addItem("暂无关联任务")
            self.group.setEnabled(False)
            self.open_tasks.setEnabled(False)
        self.box.addLayout(line(self.group, None, button("关闭", self.reject), self.open_tasks))


def present(panel, record, created_sources, sections, action):
    """Expose a short summary in history and open the same sample from the detail panel."""
    result = compare(
        panel.tasks,
        record,
        event=panel.change_events.get(record["event"]),
        created_sources=created_sources,
    )
    before, after, verdict = result.summary()
    sections.append(
        (
            ("同来源任务跟踪" if result.source_scope else "同类任务跟踪") + "  ·  " + verdict,
            f"调整前  {_progress(before)}\n调整后  {_progress(after)}\n"
            + _guidance(before, after, verdict),
        )
    )

    def open_comparison():
        dialog = Outcomes(panel, record, result, created_sources)
        try:
            if dialog.exec() and (keys := dialog.group.currentData()):
                panel.show_tasks(keys)
        finally:
            dialog.deleteLater()

    action("验证效果", open_comparison, "link")
