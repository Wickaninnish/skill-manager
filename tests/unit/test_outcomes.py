"""Version attribution, feedback denominators and native drill-down without a model."""

import os
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QPushButton

from skill_manager.desktop import dialogs, evolution, outcomes
from skill_manager.desktop.app import application
from skill_manager.desktop.window import Window
from skill_manager.library.availability import Snapshot
from skill_manager.library.experience import (
    CREATE,
    IMPROVE,
    MENTION,
    PASSED,
    READ,
    REDO,
    REQUEST,
    ROUTE,
    RULE,
    SCRIPT,
    SKIP,
    UNKNOWN,
    Evidence,
    Proposal,
    Task,
    assess,
    compare,
)
from skill_manager.library.learning import Learning, location, sources
from skill_manager.library.manager import Library
from skill_manager.library.packages import digest
from skill_manager.library.validation import prepare

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TITLE = "生成验收简报"
NAME = "brief"
OLD, NEW = "a" * 64, "b" * 64
CHANGE = dict(id=3, event=7, at=1000, name=NAME, path="/skill", trigger=TITLE, kind=IMPROVE)
EVENT = dict(id=7, title=IMPROVE + " · " + NAME, files=[{"old": OLD, "new": NEW}])


def task(i, feedback=UNKNOWN, *, fingerprint=None, path="/skill", **kwargs):
    stamp = CHANGE["at"] + i * 10
    if fingerprint is None:
        fingerprint = OLD if i < 0 else NEW
    return Task(
        "thread",
        str(i),
        stamp,
        TITLE,
        "completed",
        [Evidence(NAME, path, READ, "1.0", fingerprint)],
        started=stamp - 1,
        feedback=feedback,
        **kwargs,
    )


def test_only_complete_direct_same_source_same_snapshot_is_comparable():
    before = task(-1, PASSED)
    after = task(1, REDO)
    unknown = task(2, followup="还是不行", failures=4)
    rows = [
        before,
        after,
        after,
        unknown,
        task(3, PASSED, path="/another-copy"),
        task(4, PASSED, fingerprint=""),
        task(5, PASSED, fingerprint=OLD),
        task(-6, REDO, fingerprint=NEW),
        replace(task(7, REDO), started=997),
        replace(task(8, REDO), started=0),
        task(0, REDO),
        task(9, SKIP),
        task(10, REDO, correction=True),
        task(11, PASSED, incomplete=True),
        replace(task(12, REDO), status="interrupted"),
        replace(task(13, PASSED), status="failed"),
        replace(task(14, REDO), title="安排资源"),
        replace(task(15, REDO), evidence=[Evidence(NAME, "/skill", REQUEST, digest=NEW)]),
        replace(task(16, PASSED), evidence=[Evidence(NAME, "/skill", MENTION, digest=NEW)]),
        replace(task(17, PASSED), evidence=[Evidence("other", "/skill", READ, digest=NEW)]),
        replace(
            task(18, PASSED),
            evidence=[*after.evidence, Evidence(NAME, "/skill", SCRIPT, digest=OLD)],
        ),
    ]
    result = compare(rows, CHANGE, event=EVENT)
    assert result.before == [before]
    assert result.after == [after, unknown]
    assert {k: len(v) for k, v in result.omitted.items()} == {
        "来源不符": 1,
        "版本未核实": 1,
        "版本不符": 3,
        "跨越改动或开始时间不明": 3,
        "场景未匹配": 1,
    }
    a, b, verdict = result.summary()
    assert a["rated"] == a["passed"] == 1
    assert b["count"] == 2 and b["redo"] == b["rated"] == b["corrections"] == 1
    assert verdict == "样本不足"


@pytest.mark.parametrize(
    "event",
    [
        None,
        dict(EVENT, id=6),
        dict(EVENT, title="优化技能 · another"),
        dict(EVENT, files=[]),
        dict(EVENT, files=EVENT["files"] + [{"old": "other", "new": NEW}]),
        dict(EVENT, files=[{"old": "changed", "new": NEW}]),
    ],
)
def test_missing_or_inconsistent_transaction_never_infers_version_from_disk(event):
    result = compare([task(-1, PASSED), task(1, REDO)], dict(CHANGE, base_digest=OLD), event=event)
    assert result.old == result.new == ""
    assert not result.before and not result.after
    assert len(result.omitted["版本未核实"]) == 2


@pytest.mark.parametrize("kind", [RULE, ROUTE])
def test_prompt_after_samples_require_observed_prompt_and_route_source(kind):
    change = dict(CHANGE, event=None, kind=kind)
    observed = task(3, PASSED, hits=[3])
    other = task(4, REDO, hits=[3], path="/unrelated-copy")
    result = compare(
        [task(-1, PASSED), task(1, REDO), task(2, REDO, hits=[5]), observed, other],
        change,
    )
    assert result.after == ([observed] if kind == ROUTE else [observed, other])
    assert len(result.omitted["未记录该提示"]) == 2


def test_ten_percentage_points_is_a_strict_boundary():
    a = [task(-i, PASSED if i <= 8 else REDO) for i in range(1, 11)]
    b = [task(i, PASSED if i <= 7 else REDO) for i in range(1, 11)]
    assert assess(a + b, CHANGE, event=EVENT)[2] == "变化不明显"
    b[0].feedback = REDO
    assert "回退" in assess(a + b, CHANGE, event=EVENT)[2]
    for t in b:
        t.feedback = PASSED
    assert "上升" in assess(a + b, CHANGE, event=EVENT)[2]


def test_manual_skill_review_follows_the_version_across_different_task_titles():
    older = replace(task(-1, PASSED), title="修复前端图表")
    later = replace(task(1, REDO), title="检查产品入口")
    rows = [older, later, task(2, PASSED, fingerprint=""), task(3, PASSED, path="/other")]
    saved = dict(CHANGE, reason="人工发起")
    manual = compare(rows, saved, event=EVENT)
    assert manual.source_scope and manual.before == [older] and manual.after == [later]
    clustered = compare(rows, CHANGE, event=EVENT)
    assert not clustered.source_scope and not clustered.before and not clustered.after
    assert clustered.omitted["场景未匹配"] == [older, later]


def test_real_local_transactions_bind_feedback_to_before_and_after(tmp_path, monkeypatch):
    project = tmp_path / "project"
    folder = project / "skills" / NAME
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: brief\ndescription: make brief\nversion: '1.0'\n---\n# Brief", encoding="utf8"
    )
    old = digest(folder)
    lib = Library(tmp_path / "library")
    lib.register("Codex", folder.parent)
    path = location(folder)
    store = Learning(lib.folder, project)

    def scan_at(when, turns=()):
        current = sources(lib.inventory(), lib.roots)
        store.ingest(turns, {}, current, store.settings(), "ok", now=when)

    def turn(i, stamp):
        return replace(task(i, fingerprint="", path=path), started=stamp - 1, stamp=stamp)

    now = int(time.time())
    scan_at(now - 60)
    early = turn(-1, now - 24)
    scan_at(now - 20, [early])
    store.rate(early.key, PASSED)
    p = Proposal(IMPROVE, TITLE, "检查验收时间范围", "人工发起", [early.key], NAME, path)
    p.review_summary = "核对反馈"
    p.review_checks = ["核对本轮交付时间。"]
    plan = prepare(lib, Snapshot(), project, "improve", p, lib.inventory()[0], [])
    assert digest(folder) == old
    plan.apply(lib, Snapshot(), project)
    event = lib.history()[0]
    store.decide(p, "已采用", event["id"])
    record = store.history()[0]
    at = record["at"]
    assert store.anchor_change(lib, record["id"]) == 1
    later = replace(turn(1, at + 11), title="生成另一批月报")
    scan_at(at + 15, [later])
    sample = compare(store.tasks(), record, event=event)
    assert sample.old == old and sample.new == digest(folder)
    assert sample.before[0].feedback == PASSED and sample.after[0].feedback == UNKNOWN
    app = application()
    win = Window(lib, tmp_path, False)
    snapshot = Snapshot({folder: True}, "", project=project)
    monkeypatch.setattr(win.probe, "request", lambda *args: win.runtime_ready(snapshot))
    win.use_project(project, snapshot)
    win.resize(940, 590)
    win.show()
    win.evolution()
    panel = win.tool
    try:
        panel.switch(evolution.HISTORY)
        app.processEvents()
        actions = {b.text(): b for b in panel.findChildren(QPushButton) if b.isVisible()}
        assert {"验证效果", "验收用例", "核对任务", "撤回改进"}.issubset(actions)
        assert win.width() == 940

        def pending(dialog):
            assert dialog.group.currentText().startswith("待验收")
            dialog.open_tasks.click()
            return dialog.result()

        monkeypatch.setattr(outcomes.Outcomes, "exec", pending)
        actions["验证效果"].click()
        assert panel.mode == evolution.TASKS and [t.key for t in panel.entries] == [later.key]
        assert panel.selected.feedback == UNKNOWN
        panel.rate(panel.selected, REDO)
        store.annotate(later.key, "格式缺少验收时间")
        panel.back.click()
        assert panel.mode == evolution.HISTORY and panel.selected["id"] == record["id"]
        assert "返工 1" in panel.details.toPlainText()
        sample = compare(store.tasks(), record, event=event)
        assert sample.after[0].note == "格式缺少验收时间" and sample.summary()[1]["redo"] == 1
        allow = []
        monkeypatch.setattr(dialogs, "review", lambda *_: bool(allow))
        panel.undo(panel.selected)
        assert digest(folder) == sample.new and panel.selected["state"] == "已采用"
        allow.append(True)
        panel.undo(panel.selected)
        assert panel.selected["state"] == "已撤回"
    finally:
        win.close()
        app.processEvents()
        assert QThreadPool.globalInstance().waitForDone(8000)
        app.processEvents()
    assert digest(folder) == old
    assert store.refresh_history(lib.history())[0]["state"] == "已撤回"


def test_create_uses_original_warehouse_digest_even_after_distribution(tmp_path):
    lib = Library(tmp_path / "library")
    p = Proposal(CREATE, TITLE, "核对本轮输入输出", "", [], NAME)
    plan = prepare(lib, Snapshot(), tmp_path, "improve", p, None, [])
    plan.apply(lib, Snapshot(), tmp_path)
    event = lib.history()[0]
    created = lib.inventory()[0].pkg.digest
    record = dict(CHANGE, event=event["id"], kind=CREATE, path="")
    baseline = replace(task(-1, PASSED), evidence=[])
    applied = task(1, REDO, fingerprint=created)
    rows = [baseline, applied, task(2, PASSED)]
    assert not compare(rows, record, event=event).after
    result = compare(rows, record, event=event, created_sources={"/skill"})
    assert result.new == created
    assert result.before == [baseline] and result.after == [applied]


def test_native_comparison_and_jump_keep_denominators_and_do_not_rate(monkeypatch):
    app = application()
    panel = outcomes.Panel(None, "审阅")
    panel.change_events = {7: EVENT}
    panel.tasks = [
        task(5, PASSED, fingerprint=""),
        task(4),
        task(3, REDO, note="<b>需复核输出</b>"),
        task(2, REDO),
        task(1, REDO),
        task(-3, PASSED),
        task(-2, PASSED),
        task(-1, PASSED),
    ]
    selected, sections, actions = [], [], {}
    panel.show_tasks = selected.extend
    outcomes.present(
        panel, CHANGE, set(), sections, lambda name, fn, kind: actions.update({name: fn})
    )
    assert "回退" in sections[0][0] and "待验收 1" in sections[0][1]

    def inspect_dialog(dialog):
        dialog.show()
        app.processEvents()
        text = dialog.details.toPlainText()
        assert "<b>需复核输出</b>" in text and "版本未核实 1 轮" in text
        assert OLD[:12] in text and NEW[:12] in text
        assert dialog.grid.item(0, 5).text() == "100.0%"
        assert dialog.grid.item(1, 5).text() == "0.0%"
        assert dialog.grid.horizontalScrollBar().maximum() == 0
        assert dialog.grid.verticalScrollBar().maximum() == 0
        assert dialog.group.currentText().startswith("调整后需返工")
        assert set(dialog.group.currentData()) == {t.key for t in panel.tasks[2:5]}
        dialog.group.setCurrentIndex(1)
        assert dialog.group.currentText().startswith("待验收")
        dialog.open_tasks.click()
        return dialog.result()

    monkeypatch.setattr(outcomes.Outcomes, "exec", inspect_dialog)
    actions["验证效果"]()
    assert selected == [panel.tasks[1].key] and panel.tasks[1].feedback == UNKNOWN
    empty = outcomes.Outcomes(panel, CHANGE, compare([], CHANGE), set())
    assert not empty.open_tasks.isEnabled()
    assert empty.grid.item(1, 5).text() == "—"
    panel.close()
