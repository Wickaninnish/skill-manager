"""Drive the native review controls in an isolated project without a Codex process."""

import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import QPushButton

from skill_manager.desktop import dialogs, evolution, learner
from skill_manager.desktop.app import application
from skill_manager.desktop.evolution import HISTORY, RULES, STATS, SUGGEST, TASKS, Editor
from skill_manager.desktop.window import Window
from skill_manager.library.availability import Snapshot
from skill_manager.library.experience import (
    CREATE,
    IMPROVE,
    PASSED,
    READ,
    ROUTE,
    RULE,
    Evidence,
    Proposal,
    Task,
)
from skill_manager.library.learning import Learning, location
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.paths import io_path


def click(panel, name):
    application().processEvents()
    controls = [b for b in panel.findChildren(QPushButton) if b.isVisible() and b.text() == name]
    assert len(controls) == 1
    controls[0].click()


@pytest.fixture
def example(tmp_path, monkeypatch):
    qt = application()
    project = tmp_path / "project"
    target = project / ".agents" / "skills" / "report"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text(
        "---\nname: report\ndescription: make reports\n---\n# report", encoding="utf8"
    )
    lib = Library(tmp_path / "store")
    lib.register("Codex", target.parent)
    long = io_path(tmp_path) / ("较长的文件目录" * 11)
    long.mkdir()
    lib.register("其他平台", long)
    store = Learning(lib.folder, project)
    path = location(target)
    other = location(target.with_name("helper"))
    tasks = [
        Task(
            str(i),
            str(i),
            1700000000 + i,
            title,
            "completed",
            evidence=[Evidence("helper", other, READ), Evidence("report", path, READ)],
            checks=["自动化测试", "静态检查", "构建"],
            usage=555,
            cached_input=333,
        )
        for i, title in enumerate(
            ["对照输入，不改代码", "梳理目录，不改代码", "检查结构，不改代码", "确认权限，不改代码"]
        )
    ]
    store.ingest(tasks, {}, {}, store.settings(), "")
    win = Window(lib, project.parent, False)
    snap = Snapshot({target: True}, "", project=project)
    monkeypatch.setattr(win.probe, "request", lambda *args: win.runtime_ready(snap))
    win.use_project(project, snap)
    win.resize(940, 590)
    win.show()
    win.evolution()
    qt.processEvents()
    try:
        yield qt, win, win.tool, target
    finally:
        win.close()
        qt.processEvents()
        assert QThreadPool.globalInstance().waitForDone(8000)
        qt.processEvents()


def test_stats_sources_and_linked_task_filter_reset_preserve_scope(example):
    qt, _, panel, target = example
    panel.performance()
    qt.processEvents()
    assert len(panel.entries) == 2
    for i, (path, _) in enumerate(panel.entries):
        cell = panel.grid.item(i, 1)
        assert cell.data(Qt.ItemDataRole.UserRole)[2].endswith(cell.text())
        assert path in cell.data(Qt.ItemDataRole.AccessibleTextRole)
    panel.performance(skill_name="report", source_paths=[target])
    keys = {t.key for t in panel.store.tasks()[:2]}
    panel.show_tasks(keys)
    panel.steps.following.click()
    assert panel.grid.currentRow() == 1 and panel.selected.key in keys
    panel.query.setText("no match")
    assert not panel.entries and panel.query.clear_action.isVisible()
    panel.reset_search.click()
    assert {t.key for t in panel.entries} == keys and not panel.query.clear_action.isVisible()
    panel.back.click()
    assert panel.mode == STATS and panel.selected[0] == location(target)


def test_details_and_refresh_preserve_exact_source_and_current_task(example):
    qt, win, panel, target = example
    panel.performance(skill_name="report", source_paths=[target])
    assert [path for path, _ in panel.entries] == [location(target)]
    assert "缓存输入 1,332" in panel.details.toPlainText()
    assert panel.bottom.width() > 160
    click(panel, "核对任务")
    assert panel.mode == TASKS and len(panel.entries) == 4
    panel.grid.setCurrentCell(2, 1)
    selected = panel.selected
    store = panel.store
    store.ingest(
        [replace(selected, turn="new", title="unrelated", stamp=selected.stamp + 60)],
        {},
        {},
        store.settings(),
        "",
    )
    panel.check_done(store.scope, "读取完成")
    qt.processEvents()
    assert panel.selected.key == selected.key and len(panel.entries) == 4
    panel.rate(panel.selected, PASSED)
    assert [t.key for t in store.tasks() if t.feedback == PASSED] == [selected.key]
    click(panel, "返回技能表现")
    assert panel.mode == STATS and panel.selected[0] == location(target)
    panel.query.clear()
    assert len(panel.entries) == 2
    panel.performance(skill_name="report", source_paths=[target.with_name("helper")])
    assert not panel.entries and not panel.selected
    panel.query.clear()
    assert len(panel.entries) == 2
    assert win.width() == 940


def test_review_selection_tracks_newest_decision_and_reversible_install(example, monkeypatch):
    qt, win, panel, target = example
    monkeypatch.setattr(evolution, "confirm", lambda *_: True)
    monkeypatch.setattr(dialogs, "review", lambda *_: True)
    assert panel.mode == SUGGEST
    workflow = next(p for p in panel.pending if p.kind == CREATE)
    constraint = next(p for p in panel.pending if p.kind == RULE)
    panel.ignore(workflow)
    panel.switch(HISTORY)
    assert panel.selected["state"] == "已忽略"
    panel.undo(panel.selected)
    assert panel.selected["state"] == "已撤回"
    assert panel.apply(constraint, constraint.key, None)
    panel.reload()
    panel.switch(HISTORY)
    assert panel.selected["kind"] == RULE and panel.selected["state"] == "已采用"
    assert "仅保存在管理器" in panel.details.toPlainText()
    panel.switch(SUGGEST)
    editor = Editor(panel, workflow)
    editor.show()
    qt.processEvents()
    assert editor.name.text() == workflow.name and editor.width() <= win.width()
    assert editor.action.isVisible() and editor.action.isEnabled()
    editor.action.click()
    assert editor.result()
    panel.reload()
    panel.switch(HISTORY)
    qt.processEvents()
    assert panel.selected["kind"] == CREATE and panel.selected["event"]
    assert len(win.lib.inventory()) == 2
    assert target.is_dir()
    panel.undo(panel.selected)
    assert len(win.lib.inventory()) == 1
    assert panel.selected["state"] == "已撤回"
    panel.switch(RULES)
    assert panel.selected["kind"] == RULE
    panel.undo(panel.selected)
    assert not panel.entries


def test_disabled_target_and_changed_project_block_adoption(example, monkeypatch):
    qt, win, panel, target = example
    prop = Proposal(ROUTE, "验收报告", "核对任务结果", "", [], "report", location(target))
    editor = Editor(panel, prop)
    assert editor.action.isEnabled() and editor.target.count() == 1
    editor.close()
    win.snapshot = Snapshot({target: False}, "", project=win.project)
    panel.reload()
    editor = Editor(panel, prop)
    assert not editor.action.isEnabled() and editor.target.count() == 0
    editor.close()
    with pytest.raises(LibraryError):
        panel.apply(prop, prop.key, None)
    assert not panel.store.history()

    def change(*_):
        win.project = target.parent
        return True

    monkeypatch.setattr(evolution, "confirm", change)
    note = Proposal(RULE, "验收报告", "核对任务结果", "", [])
    with pytest.raises(LibraryError):
        panel.apply(note, note.key, None)
    assert not panel.store.history()


def test_readonly_sources_have_no_edit_shortcut(example):
    _, win, panel, target = example
    next(r for r in win.rows if r.folder == target).readonly = True
    panel.reload()
    panel.performance(skill_name="report", source_paths=[target])
    assert "只读" in panel.details.toPlainText()
    assert not any(
        b.text() == "优化技能" and b.isVisible() for b in panel.findChildren(QPushButton)
    )
    editor = Editor(
        panel, Proposal(IMPROVE, "验收报告", "核对结果", "", [], "report", location(target))
    )
    assert not editor.action.isEnabled()
    editor.close()


def test_stale_history_job_cannot_restart_after_clear(example, monkeypatch):
    _, win, panel, _ = example
    job = learner.Pass(panel.store, False, threading.Event(), {})
    panel.store.clear()
    monkeypatch.setattr(learner, "find_codex", lambda: pytest.fail("stale consent"))
    done = []
    job.done.done.connect(lambda scope, message: done.append(message))
    job.run()
    assert done == ["已暂停"] and not panel.store.tasks()


def test_copyable_text_and_saved_task_markup_are_always_literal(example):
    qt, _, panel, _ = example
    task = panel.tasks[0]
    content = '<img src="never-read.png"> & <b>demo</b>'
    panel.store.ingest([replace(task, title=content)], {}, {}, panel.store.settings(), "")
    panel.reload()
    panel.switch(TASKS)
    qt.processEvents()
    assert content in panel.details.toPlainText()
    assert panel.details.isReadOnly()


def test_evidence_keeps_words_intact_and_still_wraps_long_paths(example):
    qt, _, panel, _ = example
    view = panel.details
    line = "请核对 Codex 的记录。" * 8
    path = "D:\\" + "a" * 190 + "\\SKILL.md"
    view.present([("", line), ("实际来源", path)])
    qt.processEvents()
    assert path in view.toPlainText()
    assert view.horizontalScrollBar().maximum() == 0
    layout = view.document().begin().layout()
    assert layout.lineCount() > 1
    for i in range(1, layout.lineCount()):
        assert line[layout.lineAt(i).textStart()] not in "odex。"


def test_unreadable_history_clears_stale_actions_then_recovers(example, monkeypatch):
    import sqlite3

    qt, win, panel, _ = example
    original = panel.store.tasks

    def broken():
        raise sqlite3.DatabaseError("bad rows")

    monkeypatch.setattr(panel.store, "tasks", broken)
    panel.reload()
    qt.processEvents()
    assert panel.selected is None and not panel.entries
    assert panel.unavailable and not panel.add.isEnabled() and not panel.erase.isEnabled()
    assert "bad rows" in panel.details.toPlainText()
    monkeypatch.setattr(panel.store, "tasks", original)
    panel.fetch.click()
    qt.processEvents()
    assert panel.selected and not panel.unavailable and panel.erase.isEnabled()
    assert len(panel.pending) == 2 and not win.learner.job


def test_launch_on_selected_project_is_explicit(tmp_path, monkeypatch):
    from skill_manager.desktop import app

    calls = []
    monkeypatch.setattr(app, "launch", lambda folder, **options: calls.append(options))
    app.main(["--project", str(tmp_path), "--evolution"])
    assert calls[0]["project"] == tmp_path and calls[0]["evolution"]
    for args in [
        ["--project", str(tmp_path / "missing")],
        ["--evolution", "--no-discovery"],
        ["--skill-performance", "--evolution"],
    ]:
        with pytest.raises(SystemExit):
            app.main(args)
    assert len(calls) == 1


def test_large_skill_preview_shows_exact_append_payload(example):
    from skill_manager.library.validation import prepare

    _, win, panel, target = example
    file = target / "SKILL.md"
    with file.open("a", encoding="utf8") as stream:
        stream.write("Original contents\n" * 5500)
    old = file.read_bytes()
    row = next(r for r in win.lib.inventory() if r.folder == target)
    proposed = Proposal(
        IMPROVE, "验收报告", "请核对实际来源\n确认完整版本。", "", [], "report", location(target)
    )
    plan = prepare(win.lib, win.snapshot, win.project, "improve", proposed, row, [])
    preview = "\n".join(plan.details)
    assert proposed.advice in preview and proposed.trigger in preview
    assert "Original contents" not in preview and file.read_bytes() == old
    plan.apply(win.lib, win.snapshot, win.project)
    assert (
        file.read_bytes()
        == old + ("\n\n## " + proposed.trigger + "\n\n" + proposed.advice + "\n").encode()
    )
    win.lib.restore(win.lib.last_event_id)
    assert file.read_bytes() == old
