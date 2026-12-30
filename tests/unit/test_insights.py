"""Exercise the library as a work queue without reading any real Codex settings."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt, QThreadPool, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionButton

from skill_manager.desktop import diagnosis, dialogs, evolution, insights, profiles, window
from skill_manager.desktop.app import Window, application
from skill_manager.desktop.codex import CodexProbe
from skill_manager.desktop.insights import ADVICE, WORK, Findings, Inspector
from skill_manager.desktop.widgets import Panel
from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.projects import Journal, project_key


def settle():
    assert QThreadPool.globalInstance().waitForDone(10000)
    QApplication.processEvents()
    QApplication.processEvents()


def press(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    application()
    user = tmp_path / ".agents/skills"
    legacy = tmp_path / ".codex/skills"
    paths = []
    for root in (user, legacy):
        for name in ("zzz", "alpha"):
            path = root / name
            path.mkdir(parents=True)
            paths.append(path)
            text = "---\nname: " + name + "\ndescription: source " + name + "\n---\n"
            if name == "zzz":
                text += "Read [guide](references/guide.md)."
            (path / "SKILL.md").write_text(text, encoding="utf8")
    guide = legacy / "zzz/references/guide.md"
    guide.parent.mkdir()
    guide.write_text("sample", encoding="utf8")
    other = user / "beta"
    paths.append(other)
    other.mkdir()
    (other / "SKILL.md").write_text("---\nname: beta\ndescription: tool\n---\n", encoding="utf8")

    def probe(self, project, rules=None):
        self.ready.emit(Snapshot({**dict.fromkeys(paths, True), **(rules or {})}, ""))

    monkeypatch.setattr(CodexProbe, "request", probe)
    lib = Library(tmp_path / "store", tmp_path)
    w = Window(lib, tmp_path, False, project=tmp_path)
    w.show()
    settle()
    yield w, user, legacy
    monkeypatch.setattr(profiles, "confirm", lambda *_: True)
    w.close()
    settle()


def test_density_switch_positions_every_row_control_and_preserves_evidence(catalog):
    w, *_ = catalog
    w.inspector.choices.setCurrentIndex(1)
    sig = w.inspector.issue.signature
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_Space)
    sel = w.selected()
    w.resize(940, 590)
    settle()
    for dense in (True, False):
        w.grid.setFocus()
        QTest.keyClick(w.grid, Qt.Key.Key_L, Qt.ControlModifier | Qt.ShiftModifier)
        settle()
        assert w.dense is dense and w.selected() == sel
        for i in range(w.grid.rowCount()):
            rect = w.grid.visualItemRect(w.grid.item(i, 2))
            assert (rect.height() < 50) == dense
            for column in (1, 8):
                btn = w.grid.cellWidget(i, column)
                assert abs(rect.center().y() - btn.geometry().center().y()) <= 1
    w.resize(1340, 826)
    settle()
    assert w.inspector.issue.signature == sig
    assert w.selected() == sel


def test_collapsed_filters_remain_visible_and_removable_one_at_a_time(catalog):
    w, *_ = catalog
    w.search.setText("alpha")
    assert not w.filter_bar.isVisible()
    w.search.setFocus()
    QTest.keyClick(w.search, Qt.Key.Key_F, Qt.ControlModifier | Qt.ShiftModifier)
    settle()
    assert w.root.isVisible() and w.root.hasFocus()
    w.root.setCurrentIndex(w.root.findText("Codex"))
    w.state_filter.setCurrentText("已启用")
    press(w.fold_filters)
    state = w.filter_chips[w.state_filter]
    platform = w.filter_chips[w.root]
    assert not w.root.isVisible() and platform.isVisible() and state.isVisible()
    assert "Codex" in platform.text() and "已启用" in state.text()
    assert len(w.groups) == 1 and len(w.groups[0]) == 1
    press(platform)
    assert len(w.groups[0]) == 2 and w.state_filter.currentText() == "已启用"
    assert not platform.isVisible() and w.search.text() == "alpha"
    press(state)
    assert not w.filter_bar.isVisible() and w.search.text() == "alpha"


def test_step_in_inspector_and_narrow_dialog_follows_the_list_without_checking(
    catalog, monkeypatch
):
    w, *_ = catalog
    press(w.filters[WORK])
    assert not w.inspector.next_skill.isVisible()
    press(w.filters[WORK])
    w.grid.item(0, 0).setCheckState(Qt.CheckState.Checked)
    rows = w.selected()
    assert not w.inspector.previous_skill.isEnabled()
    press(w.inspector.next_skill)
    assert w.inspector.row.pkg.name == "alpha" and w.grid.currentRow() == 1
    assert w.selected() == rows
    w.resize(940, 590)
    settle()

    def follow(panel):
        d = panel.findChild(Inspector)
        press(d.next_skill)
        assert d.row.pkg.name == "beta" and not d.next_skill.isEnabled()
        assert d.title.accessibleName() == d.row.pkg.name
        assert w.selected() == rows
        press(d.previous_skill)
        assert d.row.pkg.name == "alpha" and w.grid.currentRow() == 1
        panel.reject()

    monkeypatch.setattr(Panel, "exec", follow)
    w.inspect_row(1, True)
    assert w.selected() == rows


def test_health_filters_and_density_keep_batch_separate_from_row_navigation(catalog):
    w, _, _ = catalog
    w.diagnostics()
    settle()
    panel = w.tool
    panel.filter.setFocus()
    QTest.keyClick(panel.filter, Qt.Key.Key_F, Qt.ControlModifier | Qt.ShiftModifier)
    assert panel.level.isVisible()
    press(panel.fold_filters)
    press(panel.select_all)
    before = panel.selected()
    assert len(before) > 1 and panel.select_all.isChecked()
    press(panel.density_toggle)
    panel.list.setCurrentCell(0, 1)
    press(panel.steps.following)
    assert panel.list.currentRow() == 1 and panel.selected() == before
    press(panel.filter_toggle)
    press(panel.enabled_only)
    press(panel.fold_filters)
    assert not panel.selected() and panel.clear_active.isVisible()
    press(panel.clear_active)
    assert not panel.enabled_only.isChecked() and not panel.clear_active.isVisible()
    w.projects()
    settle()
    panel = w.tool
    assert panel.density_toggle.isChecked() and panel.grid.rowHeight(0) == 46
    panel.query.setText("alpha")
    press(panel.select)
    assert panel.batch_bar.isVisible() and panel.select.isChecked()
    press(panel.bulk[1])
    assert len(panel.pending) == 2
    for row in range(panel.grid.rowCount()):
        combo = panel.grid.cellWidget(row, 3)
        assert combo.property("rule") == ("inherit" if panel.grid.isRowHidden(row) else "on")
    press(panel.bulk[0])
    assert not panel.dirty


def test_simulation_shows_each_source_and_clears_stale_results_after_edit(catalog):
    w, _, _ = catalog
    w.diagnostics()
    settle()
    panel = w.tool
    press(panel.tabs[diagnosis.SIMULATION])
    assert panel.no_matches.isVisible() and not panel.ranking.isVisible()
    QTest.keyClick(panel.active, Qt.Key.Key_K, Qt.ControlModifier)
    assert panel.task.hasFocus() and panel.mode == diagnosis.SIMULATION
    panel.task.setText("alpha")
    QTest.keyClick(panel.task, Qt.Key.Key_Return)
    assert panel.ranking.rowCount() == 2
    assert {panel.ranking.item(i, 1).data(Qt.ItemDataRole.UserRole)[2] for i in range(2)} == {
        "~/.agents/skills/alpha",
        "~/.codex/skills/alpha",
    }
    panel.task.setText("beta")
    assert panel.no_matches.isVisible() and not panel.ranking.isVisible()
    assert not panel.explanation.toPlainText() and not panel.hits


def test_first_learning_visit_has_readable_guide_without_reading_history(catalog):
    w, _, _ = catalog
    w.resize(940, 590)
    w.evolution()
    settle()
    panel = w.tool
    assert panel.guide.isVisible() and panel.guide.width() > 500
    assert panel.guide.width() <= panel.welcome.width() and not panel.entries
    panel.query.setText("example")
    assert not panel.welcome.isVisible() and panel.reset_search.isVisible()
    press(panel.reset_search)
    assert panel.welcome.isVisible() and not panel.query.clear_action.isVisible()


def test_attention_counts_names_and_keeps_background_results_scoped(catalog):
    w, user, legacy = catalog
    assert w.findings.report.project == w.project
    assert [r.pkg.name for r in w.filtered] == ["zzz", "alpha", "beta"]
    assert w.filters[WORK].text().endswith("1") and w.filters[ADVICE].text().endswith("1")
    assert len(w.inspector.findings) == 3 and w.inspector.issue.rule == "missing"
    assert not w.selected() and not w.batch_remove.isVisible()
    press(w.filters[WORK])
    assert len(w.filtered) == 1 and w.inspector.action.text() == "预览补齐"
    press(w.all)
    w.receive_findings(w.generation - 1, Findings(), "outdated")
    assert len(w.selected()) == 2 and not w.scan_error and w.batch_sync.isVisible()
    press(w.filters[ADVICE])
    assert len(w.filtered) == 1 and w.inspector.issue.rule == "exact"
    assert not w.selected()
    w.resize(940, 590)
    QApplication.processEvents()
    assert not w.inspector.isVisible() and w.grid.columnWidth(2) > 260
    assert not (w.lib.folder / "governance.db").exists()


def test_highlight_track_checkboxes_and_favorite_preserves_batch(catalog):
    w, *_ = catalog
    assert w.inspector.row.pkg.name == "zzz"
    item = w.grid.item(1, 0)
    QTest.mouseClick(
        w.grid.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        w.grid.visualItemRect(item).center(),
    )
    assert w.grid.currentRow() == 1
    assert w.inspector.row.pkg.name == w.filtered[1].pkg.name == "alpha"
    before = {r.key for r in w.selected()}
    assert len(before) == 2
    press(w.grid.cellWidget(1, 1))
    assert {r.key for r in w.selected()} == before
    assert w.inspector.row.pkg.name == "alpha"
    press(w.all)
    assert len(w.selected()) == 5 and w.all.isChecked()
    w.grid.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not w.all.isChecked()


def test_same_evidence_survives_resize_and_opening_grouped_case(catalog):
    w, *_ = catalog
    w.search.setText("zzz")
    for rule in ("collision", "variants"):
        idx = next(i for i, finding in enumerate(w.inspector.findings) if finding.rule == rule)
        w.inspector.choices.setCurrentIndex(idx)
        sig = w.inspector.issue.signature
        for width in (1200, 940, 1340):
            w.resize(width, 720)
            settle()
        assert w.inspector.issue.signature == sig
        w.inspector.open_report()
        settle()
        assert w.tool.issue.signature == sig
        assert w.tool.filter.text() == "zzz"
        w.tool.reject()
        settle()
        assert w.inspector.issue.signature == sig


def test_keyboard_actions_use_highlighted_row_and_have_names(catalog, monkeypatch):
    w, *_ = catalog
    for control in (w.search, w.root, w.origin, w.state_filter, w.add_category):
        assert QAccessible.queryAccessibleInterface(control).text(QAccessible.Text.Name)
    w.grid.setFocus()
    w.grid.setCurrentCell(1, 2)
    QTest.keyClick(w.grid, Qt.Key.Key_Space)
    assert {r.pkg.name for r in w.selected()} == {"alpha"}
    QTest.keyClick(w.grid, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    assert all(r.favorite for r in w.selected())
    QTest.keyClick(w.grid, Qt.Key.Key_Return)
    assert w.inspector.action.hasFocus()
    w.resize(940, 590)
    settle()
    shown = []

    def capture(panel):
        inspector = panel.findChild(Inspector)
        shown.append((inspector.row.pkg.name, panel.height()))
        return 0

    monkeypatch.setattr(Panel, "exec", capture)
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_Enter)
    assert len(shown) == 1 and shown[0][0] == "alpha" and shown[0][1] < w.height()


def test_rebuilding_cells_keeps_current_skill_when_the_inspector_takes_focus(catalog, monkeypatch):
    w, *_ = catalog
    shown = []

    def capture(panel):
        shown.append(panel.findChild(Inspector).row.pkg.name)
        return 0

    monkeypatch.setattr(Panel, "exec", capture)
    # Allow Qt to dispose of old row buttons before creating new inspector controls.
    for turn in range(8):
        if turn:
            w.grid.setCurrentCell(0, 2)
            w.render()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        w.grid.setFocus()
        QTest.keyClick(w.grid, Qt.Key.Key_Down)
        assert w.grid.currentRow() == 1 and w.picked == "alpha"
        QTest.keyClick(w.grid, Qt.Key.Key_Return)
        assert w.inspector.action.hasFocus()
        assert w.grid.currentRow() == 1 and w.more_actions.isEnabled()
        w.resize(940, 590)
        settle()
        w.grid.setFocus()
        QTest.keyClick(w.grid, Qt.Key.Key_Enter)
        assert shown == ["alpha"] and not w.selected()
        shown.clear()
        w.resize(1340, 826)
        settle()


def test_preview_resize_and_shortcuts_keep_the_selected_issue_and_batch(catalog):
    w, *_ = catalog
    w.inspector.choices.setCurrentIndex(1)
    signature = w.inspector.issue.signature
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_Space)
    settle()
    selected = {r.key for r in w.selected()}
    assert len(selected) == 2 and w.all.partial and w.batch.isVisible()
    press(w.preview_toggle)
    assert not w.inspector.isVisible() and not w.grid.isColumnHidden(8)
    assert not w.grid.isColumnHidden(4)
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_D, Qt.ControlModifier | Qt.ShiftModifier)
    settle()
    assert w.inspector.isVisible() and w.inspector.issue.signature == signature
    w.split.setSizes([520, 550])
    settle()
    assert w.grid.isColumnHidden(5) and w.grid.columnWidth(2) > 220
    w.resize(940, 590)
    settle()
    assert not w.preview_toggle.isVisible() and not w.inspector.isVisible()
    w.resize(1340, 826)
    settle()
    assert w.inspector.issue.signature == signature
    assert {r.key for r in w.selected()} == selected
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_Escape)
    assert not w.selected() and not w.batch.isVisible() and not w.all.partial


def test_search_navigation_and_reset_in_place(catalog):
    w, *_ = catalog
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_K, Qt.ControlModifier)
    assert w.search.hasFocus()
    QTest.keyClicks(w.search, "alpha")
    QTest.keyClick(w.search, Qt.Key.Key_Down)
    assert w.grid.hasFocus() and w.filtered[w.grid.currentRow()].pkg.name == "alpha"
    w.focus_search()
    QTest.keyClick(w.search, Qt.Key.Key_Escape)
    assert not w.search.text() and len(w.filtered) == 3
    w.state_filter.setCurrentText("已启用")
    w.root.setCurrentIndex(w.root.findText("Codex"))
    w.search.setText("no match here")
    assert w.empty.isVisible() and w.reset_filters.isEnabled()
    press(w.reset_filters)
    assert not w.root.currentIndex() and not w.state_filter.currentIndex()
    assert not w.search.text() and len(w.filtered) == 3
    assert not w.reset_filters.isEnabled()
    w.navigate("待同步")
    w.distribution.setCurrentIndex(1)
    w.search.setText("no match")
    press(w.clear)
    assert w.distributing and not w.search.text()


def test_row_copy_uses_visible_sources_and_does_not_modify_batch(catalog, monkeypatch):
    w, user, legacy = catalog
    copied = []

    class Clipboard:
        def setText(self, text):
            copied.append(text)

    monkeypatch.setattr(QApplication, "clipboard", staticmethod(Clipboard))
    w.search.setText("zzz")
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_C, Qt.ControlModifier | Qt.ShiftModifier)
    assert set(copied[-1].splitlines()) == {str(user / "zzz"), str(legacy / "zzz")}
    w.root.setCurrentIndex(w.root.findText("Codex"))
    press(w.all)
    selected = w.selected()
    assert len(selected) == 1

    def choose_path():
        menu = QApplication.activePopupWidget()
        try:
            target = next(
                action for action in menu.actions() if action.text() == "复制可见来源路径"
            )
            QTest.mouseClick(
                menu, Qt.LeftButton, Qt.NoModifier, menu.actionGeometry(target).center()
            )
        finally:
            menu.close()

    w.grid.setFocus()
    QTimer.singleShot(0, choose_path)
    QTest.keyClick(w.grid, Qt.Key.Key_F10, Qt.ShiftModifier)
    assert copied[-1] == str(user / "zzz") and w.selected() == selected
    settle()
    QTest.keyClick(w.grid, Qt.Key.Key_C, Qt.ControlModifier)
    assert copied[-1] == "zzz" and w.selected() == selected


def test_selected_category_stays_reachable_in_a_short_window(catalog):
    w, *_ = catalog
    for index in range(8):
        w.lib.organize(f"分类{index}")
    w.resize(940, 590)
    w.navigate("我的技能", "分类7")
    settle()
    current = w.catbox.itemAt(8).widget()
    viewport = w.categories_area.viewport()
    assert viewport.rect().contains(current.mapTo(viewport, current.rect().center()))
    assert w.empty.isVisible() and w.clear.isEnabled()
    press(w.clear)
    assert w.category is None and w.grid.isVisible()


def test_compact_navigation_buttons_fit_before_and_after_changing_views(catalog):
    w, *_ = catalog
    w.resize(940, 590)
    for view in ("我的技能", "技能诊断", "项目方案", "我的技能"):
        w.navigate(view)
        settle()
        previous = None
        for b, _ in w.tabs.values():
            opt = QStyleOptionButton()
            b.initStyleOption(opt)
            rect = b.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, opt, b)
            assert rect.height() >= b.fontMetrics().height()
            if previous:
                assert previous.geometry().bottom() < b.geometry().top()
            previous = b


def test_performance_link_uses_visible_paths_in_both_layouts(catalog, monkeypatch):
    w, a, b = catalog
    w.search.setText("zzz")
    calls = []

    def performance(panel, day="", *, skill_name="", source_paths=None):
        calls.append((skill_name, source_paths))

    def follow(inspector):
        link = next(b for b in inspector.findChildren(QPushButton) if b.text() == "查看技能表现")
        link.click()

    monkeypatch.setattr(evolution.Evolution, "performance", performance)
    assert not (w.lib.folder / "learning.db").exists()
    follow(w.inspector)
    assert calls == [("zzz", {a / "zzz", b / "zzz"})]
    w.tool.reject()
    w.resize(940, 590)
    w.root.setCurrentIndex(w.root.findText("Codex"))
    settle()
    monkeypatch.setattr(Panel, "exec", lambda panel: follow(panel.findChild(Inspector)))
    w.inspect_row(0, True)
    assert calls[-1] == ("zzz", {a / "zzz"})
    assert w.toolname == "能力进化"


def test_first_use_offers_scan_and_hides_unavailable_batch_controls(tmp_path):
    application()
    w = Window(Library(tmp_path / "lib"), tmp_path, False)
    w.resize(940, 590)
    w.show()
    settle()
    assert w.scan_folder.isVisible() and w.start.isVisible()
    assert not w.all.isVisible() and not w.summary.isVisible()
    assert not (w.lib.folder / "learning.db").exists()
    w.close()
    settle()


def test_mismatched_project_snapshot_cannot_be_shown_as_current(catalog):
    w, a, _ = catalog
    first = w.project
    stale = Snapshot({a / "zzz": True}, "", project=first)
    new = w.home / "other-project"
    new.mkdir()
    w.use_project(new, stale, stale)
    settle()
    assert not w.snapshot.entries and w.snapshot.warning
    assert not w.inspector.choose_buttons
    assert not w.profile_snapshot


def test_broken_project_records_keep_library_visible_and_recover_on_refresh(catalog, monkeypatch):
    w, *_ = catalog
    path = w.lib.folder / "governance.db"
    path.write_bytes(b"unreadable records")
    notices = []
    for module in (window, insights):
        monkeypatch.setattr(module, "notice", lambda _, title, message: notices.append(title))
    press(w.inspector.ignore)
    assert notices == ["未能更新忽略记录"] and w.inspector.issue.rule == "missing"
    w.refresh()
    settle()
    assert len(w.filtered) == 3 and w.grid.isVisible()
    assert "项目记录读取失败" in w.scan_error and not w.filters[WORK].isEnabled()
    press(w.tabs["技能诊断"][0])
    press(w.tabs["项目方案"][0])
    assert notices[-2:] == ["无法打开技能诊断", "无法打开项目方案"]
    assert not w.tool and path.read_bytes() == b"unreadable records"
    path.rename(path.with_suffix(".unavailable"))
    w.refresh_page()
    settle()
    assert not w.scan_error and w.filters[WORK].isEnabled() and w.findings.report


def test_project_badge_is_cleared_and_late_counts_stay_with_old_project(catalog):
    w, *_ = catalog
    first = project_key(w.project)
    badge = w.tabs["能力进化"][0]
    w.learner.badge(first, 13)
    assert "13" in badge.text()
    new = w.home / "other-project"
    new.mkdir()
    w.use_project(new, Snapshot({}, "", project=new))
    w.learner.badge(first, 27)
    assert badge.text().strip() == "能力进化"
    w.learner.badge(project_key(new), 4)
    assert "4" in badge.text()


def test_open_learning_page_gets_async_project_results_without_manual_reload(catalog, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from skill_manager.library.experience import PASSED, READ, ROUTE, Evidence, Task
    from skill_manager.library.learning import Learning, location, sources

    w, root, _ = catalog
    old = w.project
    next_project = w.home / "other-project"
    next_project.mkdir()
    store = Learning(w.lib.folder, next_project)
    path = root / "alpha"
    tasks = [
        Task(
            f"thread{i}",
            f"turn{i}",
            1700000000 + i,
            "请生成本周验收报告",
            "completed",
            [Evidence("alpha", location(path), READ)],
        )
        for i in range(3)
    ]
    store.ingest(tasks, {}, sources(w.rows, w.lib.roots), store.settings(), "检查 3 轮", 1700000003)
    for task in tasks:
        store.rate(task.key, PASSED)
    w.evolution()
    badge = w.tabs["能力进化"][0]
    w.learner.badge(project_key(old), 7)
    monkeypatch.setattr(CodexProbe, "request", lambda *_: None)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(next_project))
    press(w.project_button)
    panel = w.tool
    assert panel.project == next_project and badge.text().strip() == "能力进化"
    assert len(panel.tasks) == 3 and not panel.pending
    panel.query.setText("本周")
    w.probe.ready.emit(Snapshot({path: True}, "", project=next_project))
    settle()
    assert panel is w.tool and panel.query.text() == "本周"
    assert [(p.kind, p.path) for p in panel.pending] == [(ROUTE, location(path))]
    assert badge.text().endswith("1") and w.findings.report.project == next_project
    w.learner.badge(project_key(old), 8)
    assert badge.text().endswith("1")
    w.probe.ready.emit(Snapshot({path: False}, "", project=next_project))
    settle()
    assert not panel.pending and badge.text().strip() == "能力进化"


def test_one_source_draft_is_reversible_and_return_keeps_search(catalog, monkeypatch):
    w, a, b = catalog
    w.search.setText("zzz")
    press(w.inspector.choose_buttons[b / "zzz"])
    panel = w.tool
    assert w.workspace.currentWidget() == panel
    assert panel.pending == {a / "zzz": False, b / "zzz": True} and not panel.original
    assert panel.query.text() == "zzz" and not panel.journal.rules()
    monkeypatch.setattr(profiles, "confirm", lambda *_: False)
    press(w.tabs["我的技能"][0])
    assert w.tool is panel and w.workspace.currentWidget() == panel
    press(panel.save)
    assert panel.journal.rules() == panel.pending
    assert all(w.snapshot.entries.values())
    press(w.tabs["我的技能"][0])
    settle()
    assert w.tool is None and w.search.text() == "zzz" and len(w.filtered) == 1
    assert not (w.project / ".codex/config.toml").exists()


def test_saved_profile_diagnosis_does_not_replace_ordinary_findings(catalog):
    w, a, b = catalog
    press(w.inspector.choose_buttons[b / "zzz"])
    assert not w.tool.verify_report.isVisible()
    press(w.tool.save)
    assert w.tool.verify_report.isVisible()
    press(w.tool.verify_report)
    settle()
    assert w.tool.scope.currentIndex() == 1 and w.tool.filter.text() == "zzz"
    assert "collision" not in {i.rule for i in w.tool.report.issues}
    w.tool.reject()
    assert "collision" in {i.rule for i in w.inspector.findings}
    assert all(w.snapshot.entries.values())


def test_filtered_copy_cannot_silently_change_hidden_source(catalog):
    w, a, b = catalog
    w.root.setCurrentIndex(w.root.findText("Codex"))
    assert w.inspector.issue.rule == "missing" and len(w.inspector.rows) == 1
    assert not w.inspector.choose_buttons


def test_repair_directly_from_library_uses_preview_and_rechecks(catalog, monkeypatch):
    w, a, b = catalog
    target = a / "zzz/references/guide.md"
    donor = b / "zzz/references/guide.md"
    original = donor.read_bytes()
    monkeypatch.setattr(diagnosis.Panel, "exec", lambda *_: 1)
    monkeypatch.setattr(dialogs, "review", lambda *_: False)
    press(w.inspector.action)
    assert not target.exists() and not w.lib.history()
    monkeypatch.setattr(dialogs, "review", lambda *_: True)
    press(w.inspector.action)
    settle()
    assert target.read_bytes() == donor.read_bytes() == original
    assert w.filters[WORK].text().endswith("0")
    assert w.inspector.issue.rule == "exact"
    assert len(w.lib.history()) == 1
    result = Journal(w.lib.folder, w.project).history()[0][1]
    assert len(result["delta"]["不再检出"]) == 3


def test_ignore_reaches_home_and_diagnostics(catalog):
    w, a, b = catalog
    sig = w.inspector.issue.signature
    press(w.inspector.ignore)
    assert sig in Journal(w.lib.folder, w.project).ignored()
    assert all(i.signature != sig for i in w.inspector.findings)
    w.inspector.open_report()
    d = w.tool
    assert d.filter.text() == "zzz" and w.workspace.currentWidget() == d
    press(d.tabs[diagnosis.IGNORED])
    assert d.issue.signature == sig
    press(d.ignore)
    d.reject()
    settle()
    assert w.tool is None and w.inspector.issue.signature == sig


def test_unregistered_project_copy_is_visible_and_only_one_is_verified(catalog, monkeypatch):
    w, a, b = catalog
    project = w.home / "project"
    third = project / ".agents/skills/custom-folder"
    third.mkdir(parents=True)
    doc = third / "SKILL.md"
    doc.write_text("---\nname: Alpha\ndescription: project\nversion: 3.0\n---\n", encoding="utf8")
    base = {a / "alpha": True, b / "alpha": True, third: True}

    def query(self, project, rules=None):
        self.ready.emit(Snapshot({**base, **(rules or {})}, ""))

    monkeypatch.setattr(CodexProbe, "request", query)
    roots = dict(w.lib.roots)
    w.project = project
    w.refresh()
    settle()
    w.search.setText("alpha")
    assert len(w.groups[0]) == 3 and w.lib.roots == roots
    observed = next(r for r in w.groups[0] if r.folder == third)
    assert observed.readonly and not observed.managed
    assert w.sources[observed.key].version == "3.0"
    press(w.inspector.choose_buttons[b / "alpha"])
    p = w.tool
    assert p.pending == {a / "alpha": False, b / "alpha": True, third: False}
    assert not p.grid.isRowHidden(p.paths.index(third))
    press(p.save)
    assert "仅启用" in p.status.text()
    assert p.journal.plan()[1] == {"alpha": b / "alpha"}
    press(p.verify_report)
    settle()
    assert w.tool.snapshot.entries[third] is False
    assert not any(i.rule == "collision" for i in w.tool.report.issues)
    w.tool.reject()
    settle()
    assert w.snapshot.entries == base and w.profile_snapshot.entries[third] is False
    assert "仅启用" in w.inspector.comparison.text()
    assert w.lib.roots == roots and not w.lib.history() and doc.exists()
    w.refresh()
    settle()
    assert w.profile_snapshot is None and w.has_plan
    assert "待核对" in w.inspector.comparison.text()
    w.navigate("当前项目")
    assert len(w.groups) == 1 and len(w.groups[0]) == 3
    w.lib.discover(w.home, project)
    w.refresh()
    settle()
    assert len(w.groups[0]) == 3


def test_exclusive_goal_survives_reopen_and_rejects_new_copy(catalog, monkeypatch):
    w, a, b = catalog
    w.search.setText("alpha")
    press(w.inspector.choose_buttons[b / "alpha"])
    press(w.tool.save)
    w.tool.reject()
    settle()
    third = w.home / "another/alias"
    third.mkdir(parents=True)
    (third / "SKILL.md").write_text("---\nname: ALPHA\n---\n", encoding="utf8")
    base = {a / "alpha": True, b / "alpha": True, third: True}

    def query(self, project, rules=None):
        self.ready.emit(Snapshot({**base, **(rules or {})}, ""))

    monkeypatch.setattr(CodexProbe, "request", query)
    calls = []
    monkeypatch.setattr(profiles, "launch_cli", lambda *args: calls.append(args))
    w.projects()
    p = w.tool
    press(p.start)
    assert not calls and "仍有" in p.status.text() and not p.saved
    assert third not in p.journal.rules()
    p.grid.cellWidget(p.paths.index(third), 3).setCurrentIndex(2)
    press(p.save)
    assert p.saved and p.journal.rules()[third] is False
    press(p.rollback)
    assert third not in p.pending and p.exclusive == {"alpha": b / "alpha"}
    press(p.save)
    assert "仍有" in p.status.text()


def test_sync_queue_respects_selected_destinations(tmp_path):
    from skill_manager.library.sources import Catalog

    application()
    lib = Library(tmp_path / "store")
    ids = []
    for name in ("Codex", "Claude"):
        folder = tmp_path / name
        folder.mkdir()
        ids.append(lib.register(name, folder))
    origin = tmp_path / "source"
    origin.mkdir()
    (origin / "SKILL.md").write_text("---\nname: local\n---\n", encoding="utf8")
    with Catalog(origin) as catalog:
        lib.install(catalog.rows, [])
    w = Window(lib, tmp_path, False)
    w.show()
    settle()
    w.navigate("待同步")
    assert not w.filtered
    w.distribution.setCurrentIndex(1)
    assert len(w.filtered) == 1
    lib.sync(lib.inventory(), ids[:1])
    w.refresh()
    assert len(w.filtered) == 1
    w.root.setCurrentIndex(w.root.findData(ids[0]))
    assert not w.filtered
    w.root.setCurrentIndex(w.root.findData(ids[1]))
    assert len(w.filtered) == 1
    w.distribution.setCurrentIndex(0)
    assert not w.filtered
    target = tmp_path / "Codex/local"
    target.rename(tmp_path / "saved")
    w.refresh()
    assert len(w.filtered) == 1 and w.filtered[0].problem == "已缺失"
    panel = dialogs.Distribution(w, lib, w.filtered)
    assert panel.roots.selected() == ids[:1]
    panel.close()
    lib.sync(lib.inventory(), ids[:1])
    w.refresh()
    assert not w.filtered
    (target / "SKILL.md").write_text("---\nname: local\n---\nupdated", encoding="utf8")
    w.refresh()
    assert len(w.filtered) == 1 and w.filtered[0].problem == "本地修改"
    w.close()
    settle()


def test_builtins_only_offers_project_scan(tmp_path, monkeypatch):
    application()
    tool = tmp_path / ".codex/skills/.system/builtin"
    tool.mkdir(parents=True)
    (tool / "SKILL.md").write_text("---\nname: builtin\n---\n", encoding="utf8")
    monkeypatch.setattr(
        CodexProbe, "request", lambda self, *args: self.ready.emit(Snapshot({tool: True}, ""))
    )
    lib = Library(tmp_path / "lib", tmp_path)
    w = Window(lib, tmp_path, False, project=tmp_path)
    w.show()
    settle()
    assert "个人技能" in w.empty_name.text() and w.scan_folder.isVisible()
    assert not w.clear.isVisible() and w.browse_enabled.isVisible()
    press(w.browse_enabled)
    assert w.filtered[0].folder == tool
    w.close()
    settle()


def test_new_source_during_draft_never_silently_applies(catalog, monkeypatch):
    w, a, b = catalog
    w.search.setText("alpha")
    base = {**w.snapshot.entries, w.home / "new": True}
    new = Snapshot(base, "", names={w.home / "new": "alpha"})
    monkeypatch.setattr(CodexProbe, "request", lambda self, *args: self.ready.emit(new))
    press(w.inspector.choose_buttons[a / "alpha"])
    p = w.tool
    assert "未应用" in p.status.text() and not p.start.isEnabled() and not p.save.isEnabled()
    p.run("save")
    assert not p.journal.rules() and not p.saved


def test_only_listing_is_read_only_and_not_hidden_by_folder_alias(catalog):
    w, a, b = catalog
    extra = w.home / "non-registered" / "unrelated-folder"
    snap = Snapshot({**w.snapshot.entries, extra: True}, "", names={extra: "alpha"})
    w.runtime_ready(snap)
    settle()
    w.search.setText("alpha")
    assert not w.inspector.choose_buttons
    w.inspector.show_all()
    settle()
    assert w.view == "当前项目"
    assert len(w.inspector.choose_buttons) == 3
    item = next(r for r in w.groups[0] if r.folder == extra)
    assert item.readonly and item.observed == "仅清单" and not item.targets
    assert any(i.rule == "listed-duplicate" for i in w.inspector.findings)
    assert "未登记" in dialogs.read_manifest(item)
    w.runtime_ready(Snapshot(warning="未能核实"))
    settle()
    assert not any(r.observed for r in w.rows)
    assert "未核实" in w.empty_name.text()


def test_release_one_goal_and_undo_previous_plan(catalog):
    w, a, b = catalog
    w.search.setText("alpha")
    press(w.inspector.choose_buttons[b / "alpha"])
    p = w.tool
    press(p.save)
    assert not p.dirty
    press(p.release)
    assert p.dirty and not p.exclusive and p.original == p.pending
    press(p.save)
    assert not p.journal.plan()[1]
    press(p.rollback)
    assert p.exclusive == {"alpha": b / "alpha"}
    press(p.save)
    assert p.journal.plan()[1] == p.exclusive


def test_project_only_lists_current_sources_and_resets_when_switched(catalog, monkeypatch):
    w, a, b = catalog
    project_a, project_b = w.home / "project-A", w.home / "project-B"

    def source(project):
        entry = project / ".agents/skills/tool"
        entry.mkdir(parents=True)
        (entry / "SKILL.md").write_text(
            "---\nname: tool\ndescription: inspect\n---\n", encoding="utf8"
        )
        return entry

    first, second = source(project_a), source(project_b)
    w.use_project(project_a, Snapshot({first: True}, ""))
    settle()
    w.navigate("当前项目")
    assert [r.folder for r in w.filtered] == [first]
    w.use_project(project_b, Snapshot({second: True}, ""))
    settle()
    assert [r.folder for r in w.filtered] == [second] and not w.has_plan
    assert not any(r.folder == first for r in w.rows)
    assert len(w.lib.roots) == 2


def test_project_filters_other_targets_of_managed_skill(tmp_path, monkeypatch):
    from skill_manager.library.sources import Catalog

    application()
    lib = Library(tmp_path / "store")
    targets = []
    for name in ("Codex", "Claude"):
        folder = tmp_path / name
        folder.mkdir()
        targets.append(lib.register(name, folder))
    package = tmp_path / "source"
    package.mkdir()
    (package / "SKILL.md").write_text(
        "---\nname: shared\ndescription: demo\n---\n", encoding="utf8"
    )
    with Catalog(package) as catalog:
        lib.install(catalog.rows, targets)
    (tmp_path / "Claude/shared").rename(tmp_path / "saved")
    snapshot = Snapshot({tmp_path / "Codex/shared": True}, "")
    monkeypatch.setattr(CodexProbe, "request", lambda self, *args: self.ready.emit(snapshot))
    w = Window(lib, tmp_path, False, project=tmp_path)
    w.show()
    settle()
    assert w.filters[WORK].text().endswith("1") and not w.project_work.isVisible()
    assert w.inspector.shown_paths == {tmp_path / "Codex/shared", tmp_path / "Claude/shared"}
    w.root.setCurrentIndex(w.root.findData(targets[0]))
    assert w.filters[WORK].text().endswith("0") and w.grid.item(0, 7).text() == "—"
    assert w.inspector.shown_paths == {tmp_path / "Codex/shared"}
    assert w.grid.item(0, 4).text() == "Codex"
    w.root.setCurrentIndex(w.root.findData(targets[1]))
    assert w.filters[WORK].text().endswith("1") and w.inspector.issue.rule == "package"
    assert w.inspector.shown_paths == {tmp_path / "Claude/shared"}
    w.navigate("当前项目")
    assert len(w.filtered) == 1 and w.filters[WORK].text().endswith("0")
    assert w.grid.item(0, 6).text() == "已启用"
    assert w.grid.item(0, 7).text() == "—"
    assert w.inspector.shown_paths == {tmp_path / "Codex/shared"}
    w.navigate("待同步")
    assert len(w.filtered) == 1
    w.close()
    settle()
