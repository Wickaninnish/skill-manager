"""Exercise delayed replies and keyboard interactions without a live host."""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from skill_manager.desktop import diagnosis, dialogs, profiles
from skill_manager.desktop.app import Window, application
from skill_manager.desktop.codex import CodexProbe
from skill_manager.desktop.widgets import checked
from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.projects import Journal
from skill_manager.library.validation import scan


def settle():
    assert QThreadPool.globalInstance().waitForDone(10000)
    QApplication.processEvents()


@pytest.fixture
def screen(tmp_path, monkeypatch):
    application()
    state = SimpleNamespace(entries={}, deferred=False, warning="", calls=[], launched=[])
    roots = [tmp_path / f".{agent}/skills" for agent in ("agents", "codex")]
    for root in roots:
        for name in ("weekly", "weekly-plus"):
            path = root / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: task\n---\n[read](guide.md)", encoding="utf-8"
            )
            if root == roots[1]:
                (path / "guide.md").write_text("test")
            state.entries[path] = True
    state.a, state.b = (p / "weekly" for p in roots)
    state.draft = {state.a: True, state.b: False}

    def reply(self, project, rules=None):
        state.calls.append((project, rules))
        if not state.deferred:
            entries = {} if state.warning else {**state.entries, **(rules or {})}
            self.ready.emit(Snapshot(entries, state.warning, project=project))

    monkeypatch.setattr(CodexProbe, "request", reply)
    monkeypatch.setattr(profiles, "launch_cli", lambda *args: state.launched.append(args))
    monkeypatch.setattr(profiles, "confirm", lambda *_: True)
    monkeypatch.setattr(profiles, "notice", lambda *_: None)
    monkeypatch.setattr(diagnosis, "notice", lambda *_: None)
    lib = Library(tmp_path / "lib", tmp_path)
    win = Window(lib, tmp_path, False, project=tmp_path)
    win.resize(940, 590)
    win.show()
    settle()
    yield win, state
    win.close()
    settle()


def test_exclusive_draft_selects_only_that_name_until_user_changes_query(screen):
    win, host = screen
    win.projects("weekly", host.draft)
    panel = win.tool
    settle()
    panel.select.click()
    assert {panel.paths[i] for i in checked(panel.grid)} == set(host.draft)
    panel.query.setText("weekly-")
    assert not checked(panel.grid)
    panel.select.click()
    assert {panel.paths[i].name for i in checked(panel.grid)} == {"weekly-plus"}
    panel.query.clear()
    assert not checked(panel.grid)
    panel.focus_goal()
    assert {p for i, p in enumerate(panel.paths) if not panel.grid.isRowHidden(i)} == set(
        host.draft
    )
    assert panel.grid.currentRow() == panel.paths.index(host.a)
    assert panel.goals.currentText() in panel.goals.toolTip()
    assert panel.width() <= win.width() - 196


def test_exclusive_goal_with_all_paths_inherited_is_still_a_saved_plan(screen):
    win, host = screen
    host.entries[host.b] = False
    win.projects("weekly", host.draft)
    panel = win.tool
    for p in host.draft:
        panel.grid.cellWidget(panel.paths.index(p), 3).setCurrentIndex(0)
    panel.save.click()
    settle()
    assert panel.journal.plan() == ({}, {"weekly": host.a})
    assert panel.verify_report.isVisible() and win.has_plan and win.profile_snapshot
    panel.verify_report.click()
    settle()
    assert win.tool.scope.currentIndex() == 1
    assert win.tool.journal.key.endswith("\0profile")
    assert not win.tool.snapshot.entries[host.b]


def test_unavailable_host_keeps_saved_targets_unverified_and_retries_cleanly(screen):
    win, host = screen
    Journal(win.lib.folder, win.project).save_rules(host.draft, {})
    host.warning = "测试清单不可用"
    win.projects()
    panel = win.tool
    assert panel.status.text() == host.warning
    assert all(panel.grid.item(i, 2).text() == "未核实" for i in range(len(panel.paths)))
    panel.start.click()
    assert not host.launched and not panel.saved and not win.profile_snapshot
    host.warning = ""
    panel.check.click()
    assert "核对通过" in panel.status.text() and win.profile_snapshot


@pytest.mark.parametrize("leave", [False, True])
def test_late_profile_reply_cannot_save_or_launch_from_an_obsolete_window(screen, leave):
    win, host = screen
    old = win.project
    win.projects("weekly", host.draft)
    panel = win.tool
    host.deferred = True
    panel.start.click()
    panel.result(Snapshot(host.entries, "", project=old))
    assert panel.busy
    other = old / "project-b"
    other.mkdir()
    if leave:
        win.leave_tool(confirmed=True)
    win.use_project(other, Snapshot({}, "", project=other))
    panel.result(Snapshot({**host.entries, **host.draft}, "", project=old))
    assert win.project == other
    assert not host.launched and not Journal(win.lib.folder, old).history("rules")


def test_late_diagnosis_cannot_return_to_the_previous_project_or_act_on_old_file(
    screen, monkeypatch
):
    win, host = screen
    old = win.project
    win.diagnostics()
    panel = win.tool
    history = panel.journal.history()
    panel.tabs[diagnosis.FIXABLE].click()
    panel.select_all.click()
    assert panel.selected()
    host.deferred = True
    panel.refresh()
    other = old / "project-b"
    other.mkdir()
    win.use_project(other, Snapshot({}, "", project=other))
    panel.checked(Snapshot(host.entries, "", project=old))
    assert win.project == other and panel.journal.history() == history
    monkeypatch.setattr(diagnosis, "perform", lambda *_: pytest.fail("obsolete write"))
    panel.toggle()
    panel.repair_selected()
    assert not panel.journal.ignored() and not win.lib.history()


def test_failed_rescan_invalidates_old_actions_and_allows_a_new_scan(screen, monkeypatch):
    win, host = screen
    win.diagnostics()
    panel = win.tool
    panel.tabs[diagnosis.FIXABLE].click()
    panel.select_all.click()
    history = panel.journal.history()
    scan = diagnosis.scan

    def unavailable(*args):
        raise OSError("failed to inspect package")

    monkeypatch.setattr(diagnosis, "scan", unavailable)
    panel.refresh()
    assert "failed to inspect" in panel.status.text()
    assert not panel.selected() and panel.report is None
    assert not panel.export_button.isEnabled() and panel.reload.isEnabled()
    assert not panel.repair.isEnabled() and not panel.bulk_repair.isEnabled()
    assert panel.journal.history() == history
    monkeypatch.setattr(diagnosis, "scan", scan)
    panel.reload.click()
    assert panel.report and panel.export_button.isEnabled()
    assert not panel.selected() and len(panel.journal.history()) == len(history) + 1


def test_table_keyboard_selects_highlighted_item_and_rescan_retains_evidence(screen):
    win, host = screen
    win.diagnostics()
    panel = win.tool
    index = next(i for i, item in enumerate(panel.visible) if item.rule == "collision")
    panel.list.setCurrentCell(index, 2)
    panel.pair.setCurrentIndex(1)
    identity = panel.issue.identity
    panel.list.setFocus()
    QTest.keyClick(panel.list, Qt.Key.Key_Space)
    assert panel.selected() == [panel.visible_cases[index]]
    panel.refresh()
    assert panel.issue.identity == identity and not panel.selected()
    win.projects()
    panel = win.tool
    # The offscreen plugin leaves no active window after the progress dialog closes.
    win.activateWindow()
    settle()
    panel.grid.setCurrentCell(1, 2)
    panel.grid.setFocus()
    QApplication.processEvents()
    assert panel.grid.hasFocus()
    QTest.keyClick(panel.grid, Qt.Key.Key_Space)
    assert checked(panel.grid) == [1]


def test_missing_saved_directory_and_failed_cli_preserve_the_correct_scope(screen, monkeypatch):
    win, host = screen
    missing = win.project / "no-longer-present"
    Journal(win.lib.folder, missing).save_rules(host.draft, {})
    win.projects("weekly", host.draft)
    panel = win.tool
    panel.open_saved(1)
    assert panel.project == win.project and panel.dirty and panel.path.currentIndex() == 0

    def unavailable(*args):
        raise OSError("CLI unavailable")

    monkeypatch.setattr(profiles, "launch_cli", unavailable)
    panel.start.click()
    assert panel.saved and panel.journal.rules() == host.draft
    assert "已保存" in panel.status.text() and "启动失败" in panel.status.text()
    assert "CLI unavailable" in panel.status.toolTip()


def test_mismatched_result_highlights_the_failing_path_and_preserves_the_draft(screen, monkeypatch):
    win, host = screen
    win.projects("weekly", host.draft)
    panel = win.tool

    def ignore_overrides(self, project, rules=None):
        self.ready.emit(Snapshot(host.entries, "", project=project))

    monkeypatch.setattr(CodexProbe, "request", ignore_overrides)
    panel.start.click()
    row = panel.grid.currentRow()
    assert panel.paths[row] == host.b and not panel.grid.isRowHidden(row)
    assert str(host.b) in panel.grid.item(row, 4).toolTip()
    assert panel.pending == host.draft and not panel.saved and not host.launched


def test_finish_verification_focuses_its_own_record_if_other_reports_arrive(screen):
    win, host = screen
    win.diagnostics()
    panel = win.tool
    report = panel.report
    result = report.serialize("change 1")
    panel.journal.record(result)
    panel.journal.record(report.serialize("other check"))
    panel.verification(win.project, report, result, False)
    assert panel.history.currentRow() == 1
    assert "change 1" in panel.delta.toPlainText()


def test_review_against_an_old_listing_cannot_commit_even_in_the_same_project(screen, monkeypatch):
    win, host = screen
    row = next(row for row in win.rows if row.folder == host.a)

    def replacement(parent, plan):
        win.runtime_ready(Snapshot({**host.entries, host.b: False}, "", project=win.project))
        return True

    monkeypatch.setattr(dialogs, "review", replacement)
    with pytest.raises(LibraryError, match="清单"):
        dialogs.perform(win, "sync", [row], [])
    assert not win.lib.history() and not win.pending_check
    assert not Journal(win.lib.folder, win.project).history()


@pytest.mark.parametrize("switched", [False, True])
def test_readback_finalizes_only_the_original_project(screen, monkeypatch, switched):
    win, host = screen
    original = win.project
    journal = Journal(win.lib.folder, original)
    row = next(row for row in win.rows if row.folder == host.a)
    monkeypatch.setattr(dialogs, "review", lambda *_: True)
    assert dialogs.perform(win, "sync", [row], [])
    assert win.pending_check and "待 Codex 回读" in journal.history()[0][1]["warning"]
    current = original
    if switched:
        current = original / "new"
        current.mkdir()
    win.use_project(current, Snapshot(host.entries, "", project=current))
    settle()
    assert not win.pending_check and win.findings.report.project == current
    ((_, record),) = journal.history()
    assert record["project"] == str(original)
    if switched:
        assert "已切换项目" in record["warning"]
        assert {u["state"] for u in record["units"].values()} == {"未核实"}
        assert not Journal(win.lib.folder, current).history()
    else:
        assert not record["warning"]
        assert {u["state"] for u in record["units"].values()} == {"已启用"}


def test_diagnosis_does_not_publish_a_report_without_matching_project_identity(screen):
    win, host = screen
    unscoped = scan(win.lib, Snapshot(), None)
    panel = diagnosis.Diagnosis(win, unscoped)
    assert panel.report.project == win.project
    current = panel.report
    panel.verification(win.project, unscoped, unscoped.serialize(), True)
    assert panel.report is current and not panel.awaiting
    panel.close()
