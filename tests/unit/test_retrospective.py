"""The only model here is a deterministic stub. Exercise real storage, previews and Qt."""

import json
import os
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import QPushButton

from skill_manager.desktop import dialogs, evolution, review_inbox
from skill_manager.desktop import retrospective as ui
from skill_manager.desktop.app import Window, application
from skill_manager.library import codex_review, review_log
from skill_manager.library import review_queue as queue
from skill_manager.library.availability import Snapshot
from skill_manager.library.experience import (
    HIDDEN,
    IMPROVE,
    PASSED,
    READ,
    REDO,
    REQUEST,
    SKIP,
    UNKNOWN,
    Evidence,
    Task,
    brief,
    proposals,
)
from skill_manager.library.learning import Learning, location, sources
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, inspect
from skill_manager.library.retrospective import (
    SCHEMA,
    paragraphs,
    prepare,
    substitute,
    suggested,
    validate_result,
)
from skill_manager.library.validation import prepare as plan
from skill_manager.library.validation import receipt

ORIGINAL = "\ufeff---\r\nname: release\r\ndescription: 交付验证\r\n---\r\n# 检查流程\r\n\r\n先运行测试。\r\n再构建。\r\n\r\n## 附注\r\n\r\n保留其他约束。\r\n"
UPDATED = "先运行测试并构建。\n解压后启动，确认版本号。"
RESULT = dict(
    decision="revise",
    reason="人工返工指出遗漏独立验证，尚不能归因于技能。",
    evidence=[1, 2],
    paragraph=7,
    advice=UPDATED,
    checks=["版本不符时，预期应停止交付。", "新目录启动成功时记录版本号。"],
)


@pytest.fixture
def case(tmp_path, monkeypatch):
    lib = Library(tmp_path / "warehouse")
    project = tmp_path / "project"
    folder = project / ".agents" / "skills" / "release"
    folder.mkdir(parents=True)
    doc = folder / "SKILL.md"
    doc.write_bytes(ORIGINAL.encode())
    lib.register("Codex", folder.parent)
    row = lib.inventory()[0]
    path = location(folder)
    known = sources([row], lib.roots)
    store = Learning(lib.folder, project)
    now = int(time.time()) - 500
    tasks = [
        Task(
            f"private-thread-{i}",
            f"private-turn-{i}",
            now + i * 30,
            "请核对安装包的发布流程",
            "completed",
            [Evidence("release", path, READ)],
            checks=["构建"],
            failures=i,
        )
        for i in range(3)
    ]
    store.ingest(tasks, {}, known, store.settings(), "")
    for t, feedback in zip(tasks, [REDO, REDO, PASSED]):
        store.rate(t.key, feedback)
    store.annotate(tasks[1].key, "新目录启动时版本不对")
    pending = proposals(store.tasks(), known)
    p = next(p for p in pending if p.kind == IMPROVE)
    packet = prepare(p, store.tasks(), row.pkg.digest)
    calls = []

    def fake(binary, prompt, cancel, *, schema, before_start):
        assert schema == SCHEMA
        before_start()
        calls.append(prompt)
        return json.dumps(RESULT)

    monkeypatch.setattr(codex_review, "run_review", fake)
    return SimpleNamespace(**locals())


def test_packet_selects_observed_skill_and_user_evidence(case):
    c = case
    assert len(c.packet.ids) == 3 and len(c.packet.blocks) == 2
    assert "验收通过" in c.packet.prompt and "新目录启动时版本不对" in c.packet.prompt
    assert all(
        s not in c.packet.prompt
        for s in ("private-turn", "private-thread", c.path, str(c.project), "version:")
    )
    assert c.packet.blocks[7] == "先运行测试。\n再构建。"
    assert brief("邀请 SM-LAN1.XYZ") == HIDDEN
    t = c.tasks[0]
    for bad in (
        replace(t, feedback=SKIP),
        replace(t, incomplete=True),
        replace(t, status="interrupted"),
        replace(t, correction=True),
        replace(t, harness="other"),
        replace(t, title=HIDDEN),
        replace(t, evidence=[Evidence("release", c.path, REQUEST)]),
        replace(t, evidence=[Evidence("release", c.path, READ, digest="old")]),
        replace(t, evidence=[Evidence("moved", c.path, READ)]),
        replace(t, evidence=[Evidence("release", c.path + "-other", READ)]),
    ):
        with pytest.raises(LibraryError):
            prepare(c.p, [bad], c.packet.digest)
    with pytest.raises(LibraryError):
        c.store.annotate(t.key, "password: example")
    c.store.rate(c.tasks[1].key, SKIP)
    c.store.rate(c.tasks[1].key, UNKNOWN)
    assert not any(t.note for t in c.store.tasks())
    c.doc.write_text(ORIGINAL + "SM-LAN1.XYZ", encoding="utf8")
    with pytest.raises(LibraryError, match="密钥"):
        prepare(c.p, c.store.tasks(), inspect(c.folder).digest)


def test_prose_only_and_exact_replacement(case):
    raw = ORIGINAL + "~~~\r\nsection\r\n~~~\r\n"
    assert paragraphs(raw) == case.packet.blocks
    updated, old = substitute(raw, 7, UPDATED)
    assert old == case.packet.blocks[7] and updated == raw.replace(
        "先运行测试。\r\n再构建。", UPDATED.replace("\n", "\r\n")
    )
    for n in (0, 1, 2, 3, 4, 5, 6, 8, 10, 14):
        with pytest.raises(LibraryError):
            substitute(raw, n, UPDATED)


@pytest.mark.parametrize(
    "invalid",
    [
        {"paragraph": 1},
        {"paragraph": True},
        {"paragraph": "7"},
        {"decision": "accept"},
        {"advice": "SM-LAN1.fake"},
        {"advice": "# 新增标题"},
        {"advice": "test\n---\nname: foo"},
        {"checks": []},
        {"checks": "invalid"},
        {"reason": None},
        {"reason": "test\0text"},
        {"evidence": [1000]},
        {"evidence": []},
        {"evidence": [True]},
        {"evidence": [1, 1]},
        {"decision": "insufficient"},
        {"path": "untrusted"},
        {"advice": "x" * 4001},
    ],
)
def test_untrusted_output(case, invalid):
    with pytest.raises(LibraryError):
        validate_result(case.packet, json.dumps({**RESULT, **invalid}))
    assert case.doc.read_bytes() == ORIGINAL.encode() and not case.lib.history()


def test_abstain_does_not_offer_an_edit(case):
    raw = json.dumps(
        dict(
            decision="insufficient",
            reason="只有疑似纠正，无法确定目标。",
            advice="",
            evidence=[],
            checks=[],
            paragraph=0,
        )
    )
    parsed = validate_result(case.packet, raw)
    with pytest.raises(LibraryError, match="证据不足"):
        suggested(case.packet, parsed)
    for body in (raw[:-1] + ',"paragraph":0}', "{bad", "null"):
        with pytest.raises(LibraryError):
            validate_result(case.packet, body)


def test_manual_structured_review_preview_verified_commit_and_undo(case):
    c = case
    result = queue.analyze(c.store, "fake", c.packet, threading.Event())
    assert len(c.calls) == 1 and not c.lib.history()
    assert queue.matches(c.p, c.store.tasks(), c.packet.digest, queue.cached(c.store))
    change = suggested(c.packet, result)
    draft = plan(c.lib, Snapshot(), c.project, "improve", change, c.row, [])
    info = "\n".join(draft.details)
    assert UPDATED in info and "先运行测试。" in info and "停止交付" in info
    assert c.doc.read_bytes() == ORIGINAL.encode()
    actual = draft.apply(c.lib, Snapshot(), c.project)
    assert not any(receipt(draft, actual)["unexpected"].values())
    assert c.doc.read_bytes() == substitute(ORIGINAL, 7, UPDATED)[0].encode()
    assert c.lib.inventory()[0].pkg.digest != c.packet.digest
    c.lib.restore(c.lib.history()[0]["id"])
    assert c.doc.read_bytes() == ORIGINAL.encode()


def test_stale_evidence_and_stale_source(case):
    c = case
    c.store.rate(c.tasks[1].key, SKIP)
    with pytest.raises(LibraryError):
        queue.analyze(c.store, "fake", c.packet, threading.Event())
    assert not c.calls
    c.doc.write_bytes((ORIGINAL + "新增条件").encode())
    with pytest.raises(LibraryError):
        plan(
            c.lib,
            Snapshot(),
            c.project,
            "improve",
            suggested(c.packet, RESULT),
            c.lib.inventory()[0],
            [],
        )
    assert not c.lib.history()


def auto(c):
    return queue.background_review(
        c.store, "fake", threading.Event(), c.pending, c.store.tasks(), c.known, {c.path: c.row}
    )


def test_explicit_background_grant_limits_revoke_and_clear(case):
    c = case
    assert not auto(c)
    with pytest.raises(LibraryError):
        queue.configure(c.store, 1)
    c.store.enable(True)
    assert not auto(c)
    queue.configure(c.store, 2)
    assert auto(c) and queue.allowance(c.store) == (2, 1)
    assert not auto(c) and len(c.calls) == 1
    assert queue.matches(c.p, c.store.tasks(), c.packet.digest, queue.cached(c.store))
    assert "private-" not in str(queue.cached(c.store))
    c.store.annotate(c.tasks[1].key, "遗漏发布目录检查")
    assert not queue.matches(c.p, c.store.tasks(), c.packet.digest, queue.cached(c.store))
    assert auto(c) and len(c.calls) == 2 and queue.allowance(c.store) == (2, 2)
    c.store.annotate(c.tasks[1].key, "再加一条")
    assert not auto(c)
    other = Learning(c.lib.folder, c.tmp_path)
    assert not queue.cached(other) and queue.allowance(other) == (0, 0)
    c.store.enable(False)
    c.store.enable(True)
    assert not auto(c)
    queue.configure(c.store, 1)
    assert not auto(c)
    c.store.clear()
    assert not queue.cached(c.store) and queue.allowance(c.store) == (0, 0)
    assert not c.store.tasks() and c.doc.read_bytes() == ORIGINAL.encode()


def test_only_suspected_corrections_never_trigger_model(case):
    c = case
    c.store.enable(True)
    queue.configure(c.store, 2)
    tasks = [replace(t, feedback=UNKNOWN, followup="你没有按要求验收") for t in c.store.tasks()]
    assert not queue.background_review(
        c.store, "fake", threading.Event(), c.pending, tasks, c.known, {c.path: c.row}
    )
    assert not c.calls


def test_skip_team_skill_and_reject_payload_drift(case):
    c = case
    c.store.enable(True)
    queue.configure(c.store, 2)
    c.row.team_release_id = 42
    assert not auto(c)
    bad = replace(c.packet, prompt=c.packet.prompt + "injected")
    with pytest.raises(LibraryError):
        queue.analyze(c.store, "fake", bad, threading.Event())
    assert not c.calls


def test_blocked_cancelled_or_failed_review(case, monkeypatch):
    c = case
    c.store.enable(True)
    queue.configure(c.store, 3)

    def busy(*args, **kwargs):
        raise LibraryError("忙")

    monkeypatch.setattr(codex_review, "run_review", busy)
    with pytest.raises(LibraryError, match="忙"):
        auto(c)
    assert queue.allowance(c.store) == (3, 0)

    def invalid(*args, before_start, **kwargs):
        before_start()
        return "无效"

    monkeypatch.setattr(codex_review, "run_review", invalid)
    with pytest.raises(LibraryError):
        auto(c)
    assert not auto(c) and queue.allowance(c.store) == (3, 1)
    c.store.annotate(c.tasks[0].key, "另一项反馈")

    def stop(*args, before_start, **kwargs):
        before_start()
        c.store.enable(False)
        return json.dumps(RESULT)

    monkeypatch.setattr(codex_review, "run_review", stop)
    with pytest.raises(LibraryError):
        auto(c)
    assert not queue.cached(c.store) and not c.lib.history()


def test_qt_manual_and_cached_review(case, monkeypatch):
    app = application()
    c = case
    w = Window(c.lib, c.tmp_path, False)
    snap = Snapshot({c.folder: True}, "", project=c.project)
    monkeypatch.setattr(w.probe, "request", lambda *args: w.runtime_ready(snap))
    monkeypatch.setattr(ui, "find_codex", lambda: "fake")
    monkeypatch.setattr(evolution, "notice", lambda *a: pytest.fail(str(a[-1])))
    monkeypatch.setattr(dialogs, "review", lambda *a: True)
    w.use_project(c.project, snap)
    w.resize(940, 590)
    w.show()
    w.evolution()
    panel = w.tool
    app.processEvents()
    try:
        editor = evolution.Editor(panel, c.p)
        editor.show()
        app.processEvents()
        assert editor.ai.isVisible() and editor.width() <= w.width()
        monkeypatch.setattr(ui.Request, "exec", lambda self: 0)
        editor.analyze()
        assert not c.calls
        monkeypatch.setattr(ui.Request, "exec", lambda self: 1)
        editor.analyze()
        assert not c.calls  # Confirming without the skill-content grant cannot submit.

        def approve_material(dialog):
            dialog.include.click()
            return int("验收备注" in dialog.material.toPlainText())

        monkeypatch.setattr(ui.Request, "exec", approve_material)
        monkeypatch.setattr(
            ui.Findings, "exec", lambda self: int("建议替换" in self.detail.toPlainText())
        )
        editor.analyze()
        assert editor.body.toPlainText() == UPDATED and not editor.target.isEnabled()
        assert len(c.calls) == 1 and not c.lib.history()
        editor.reset()
        assert editor.body.toPlainText() == c.p.advice and editor.target.isEnabled()
        editor.reject()
        c.store.enable(True)
        queue.configure(c.store, 1)
        assert not auto(c)  # The manual result is saved. Do not spend quota on a duplicate.
        panel.reload()
        assert c.p.key in panel.analyzed
        cached = evolution.Editor(panel, c.p)
        assert cached.ai.text() == "查看复盘"
        monkeypatch.setattr(
            ui.Request, "exec", lambda self: pytest.fail("cache triggered new request")
        )
        cached.analyze()
        assert len(c.calls) == 1 and not c.lib.history()
        cached.save()
        record = c.store.history()[0]
        assert record["review_checks"] == RESULT["checks"] and record["replace_line"] == 7
        assert len(record["tasks"]) == 2
        panel.undo(record)
        assert c.doc.read_bytes() == ORIGINAL.encode()
        assert c.store.refresh_history(c.lib.history())[0]["state"] == "已撤回"
    finally:
        w.close()
        app.processEvents()
        assert QThreadPool.globalInstance().waitForDone(8000)
        app.processEvents()


def test_cancel_button_does_not_wait_for_model_timeout():
    app = application()

    def wait(cancel):
        assert cancel.wait(3)
        return "do not show"

    QTimer.singleShot(10, lambda: app.activeModalWidget().reject())
    assert ui.cancellable(None, wait) is None


def test_learner_job_reads_only_by_default_then_reviews_once(case, monkeypatch):
    from skill_manager.desktop import learner

    c = case

    class Offline:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def call(self, method, _params):
            assert method == "thread/list"
            return {"data": []}

    monkeypatch.setattr(learner, "Reader", Offline)
    monkeypatch.setattr(learner, "find_codex", lambda: "fake")
    c.store.enable(True)
    application()
    messages = []

    def run(automatic):
        job = learner.Pass(c.store, automatic, threading.Event(), {})
        job.done.done.connect(lambda scope, msg: messages.append(msg))
        job.run()
        return job.reviewing

    assert not run(True)
    queue.configure(c.store, 1)
    assert not run(False)
    assert not c.calls
    assert run(True) and len(c.calls) == 1 and "新增 1 份" in messages[-1]
    assert not run(True) and len(c.calls) == 1
    assert c.doc.read_bytes() == ORIGINAL.encode()


@pytest.fixture
def inbox(case, monkeypatch):
    c = case
    app = application()
    w = Window(c.lib, c.tmp_path, False)
    snap = Snapshot({c.folder: True}, "", project=c.project)
    monkeypatch.setattr(w.probe, "request", lambda *a: w.runtime_ready(snap))
    monkeypatch.setattr(ui, "find_codex", lambda: "fake")
    monkeypatch.setattr(evolution, "notice", lambda *args: pytest.fail(str(args[-1])))
    w.use_project(c.project, snap)
    w.resize(940, 590)
    w.show()
    w.evolution()

    def click(text):
        app.processEvents()
        matches = [
            b for b in w.tool.findChildren(QPushButton) if b.isVisible() and b.text() == text
        ]
        assert len(matches) == 1
        matches[0].click()
        app.processEvents()

    try:
        yield w, click
    finally:
        w.close()
        app.processEvents()
        assert QThreadPool.globalInstance().waitForDone(8000)
        app.processEvents()


def test_review_inbox_survives_close_and_manual_acceptance_is_separate(inbox, case, monkeypatch):
    w, click = inbox
    c = case

    def request(self):
        assert not self.parallel.isChecked()
        assert not self.include.isChecked() and not self.action.isEnabled()
        self.parallel.setChecked(True)
        assert not self.action.isEnabled()
        self.include.click()
        assert self.action.isEnabled()
        assert "并行" in self.action.text()
        self.parallel.setChecked(False)
        return 1

    monkeypatch.setattr(ui.Request, "exec", request)
    monkeypatch.setattr(ui.Findings, "exec", lambda self: 0)
    w.tool.switch(evolution.SUGGEST)
    w.tool.grid.setCurrentCell(w.tool.entries.index(c.p), 0)
    click("发起复盘")
    assert w.tool.mode == evolution.REVIEWS
    assert c.doc.read_bytes() == ORIGINAL.encode() and not c.lib.history()
    assert not c.store.history() and len(c.calls) == 1
    w.evolution()
    panel = w.tool
    assert panel.mode == evolution.REVIEWS
    assert panel.selected.origin == "手动"
    assert all(
        text in panel.details.toPlainText()
        for text in (UPDATED, RESULT["reason"], "先运行测试。", "引用任务 2")
    )
    click("验收用例")
    assert panel.details.verticalScrollBar().value() > 0
    click("修改依据")
    assert panel.details.verticalScrollBar().value() == 0
    click("引用任务")
    assert panel.mode == evolution.TASKS
    assert {t.key for t in panel.entries} == set(c.packet.ids[:2])
    panel.feedback.setCurrentText(REDO)
    assert all(t.feedback == REDO for t in panel.entries)
    panel.back.click()
    assert panel.mode == evolution.REVIEWS
    inspected = []

    def preview(parent, draft):
        inspected.append(draft.details)
        return len(inspected) > 1

    monkeypatch.setattr(dialogs, "review", preview)
    changed = UPDATED + "\n额外核对配置。"

    def edit(editor):
        assert editor.body.toPlainText() == UPDATED
        editor.body.setPlainText(changed)
        editor.save()
        return editor.result()

    monkeypatch.setattr(evolution.Editor, "exec", edit)
    click("审阅改动")
    assert len(inspected) == 1 and changed in "\n".join(inspected[0])
    assert not c.store.history() and c.doc.read_bytes() == ORIGINAL.encode()
    click("审阅改动")
    assert panel.mode == evolution.HISTORY and panel.selected["state"] == "已采用"
    assert len(c.calls) == 1 and changed in c.doc.read_text(encoding="utf8")
    assert panel.selected["review_advice"] == UPDATED and panel.selected["advice"] == changed
    assert w.width() == 940
    panel.switch(evolution.REVIEWS)
    assert "实际采用" in panel.details.toPlainText() and changed in panel.details.toPlainText()
    click("查看改进历史")

    def check(dialog):
        status, note = dialog.fields[0]
        status.setCurrentText("未通过")
        note.setText("版本号仍是旧版")
        dialog.action.click()
        return dialog.result()

    monkeypatch.setattr(review_inbox.Checks, "exec", check)
    states = [t.feedback for t in c.store.tasks()]
    click("验收用例")
    assert "版本号仍是旧版" in panel.details.toPlainText()
    assert [t.feedback for t in c.store.tasks()] == states
    click("撤回改进")
    assert c.doc.read_bytes() == ORIGINAL.encode()
    assert panel.selected["state"] == "已撤回" and "版本号仍是旧版" in panel.details.toPlainText()
    assert len(c.calls) == 1


def test_review_renewed_after_feedback_blocks_original_draft(inbox, case, monkeypatch):
    w, _ = inbox
    c = case
    panel = w.tool
    result = queue.analyze(c.store, "fake", c.packet, threading.Event())
    panel.reload()
    packet, old = panel.reviews[0].open(panel.tasks, panel.available)
    assert result == old

    def stale(parent, plan):
        c.store.annotate(c.tasks[1].key, "发现版本不符")
        return True

    monkeypatch.setattr(dialogs, "review", stale)
    with pytest.raises(LibraryError, match="变化"):
        panel.apply(suggested(packet, result), packet.proposal.key, None, (packet, result))
    assert not c.lib.history() and not c.store.history()
    assert c.doc.read_bytes() == ORIGINAL.encode()
    panel.reload()
    panel.switch(evolution.REVIEWS)
    assert "已停用原建议" in panel.details.toPlainText()
    assert UPDATED not in panel.details.toPlainText()
    assert len(c.calls) == 1


def test_check_notes_are_guarded_against_changed_reviews_and_other_projects(case):
    c = case
    store = c.store
    result = queue.analyze(store, "fake", c.packet, threading.Event())
    with store.db() as db:
        body = db.execute("SELECT context FROM review_sources").fetchone()[0]
        assert all(
            s not in body
            for s in ("先运行测试", "private-thread", "新目录启动时版本不对", c.packet.prompt)
        )
        assert json.loads(body)["trigger"] == c.p.trigger
    store.decide(suggested(c.packet, result), "已采用", key=c.p.key)
    record = store.history()[0]
    previous = review_log.results_for(store, record)

    def save_row(state="通过", note="复验成功", owner=store):
        review_log.record_results(owner, record, [[state, note], previous[1]], previous)

    with pytest.raises(LibraryError):
        save_row(owner=Learning(c.lib.folder, c.tmp_path))
    with pytest.raises(LibraryError):
        save_row(note="认证码 token=not-for-use")
    with pytest.raises(LibraryError):
        save_row("自动通过")
    save_row()
    with pytest.raises(LibraryError, match="已更新"):
        save_row("未通过")
    store.retire(record["id"])
    with pytest.raises(LibraryError, match="已撤回"):
        save_row()
    store.clear()
    assert not review_log.recent(store, c.pending, c.known)
    assert review_log.results_for(store, record) == previous


def test_new_cluster_evidence_invalidates_an_open_draft(case):
    c = case
    result = queue.analyze(c.store, "fake", c.packet, threading.Event())
    new = replace(c.tasks[-1], thread="extra", turn="later", stamp=c.tasks[-1].stamp + 3)
    c.store.ingest([new], {}, c.known, c.store.settings(), "")
    c.store.rate(new.key, PASSED)
    with pytest.raises(LibraryError, match="变化"):
        review_log.verify(c.store, c.packet, result)


def test_latest_manual_or_automatic_per_candidate_and_legacy_recovery(case):
    c = case
    c.store.enable(True)
    queue.configure(c.store, 1)
    assert auto(c)
    with c.store.db() as db:
        db.execute("DELETE FROM review_sources")  # 2.1 stored the structured result alone
    legacy = review_log.recent(c.store, c.pending, c.known)
    assert legacy[0].origin == "自动"
    assert legacy[0].open(c.store.tasks(), c.known)[1] == RESULT
    for i in range(51):
        packet = prepare(
            replace(c.p, trigger="每次升级" + str(i)), c.store.tasks(), c.packet.digest
        )
        with c.store.db() as db:
            review_log.save(db, c.store, packet, RESULT, "手动")
    history = review_log.recent(c.store, c.pending, c.known)
    assert len(history) == 50 and history[0].proposal.trigger == "每次升级50"
    with c.store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM review_sources").fetchone()[0] == 50
    c.store.rate(c.tasks[1].key, SKIP)
    with pytest.raises(LibraryError):
        history[0].open(c.store.tasks(), c.known)
