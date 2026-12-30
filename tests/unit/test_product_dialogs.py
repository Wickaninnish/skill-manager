"""Exercise real controls and disposable directories, without using the desktop or Codex."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPointF, Qt, QThreadPool, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QPushButton, QScrollArea

from skill_manager.desktop import dialogs, window
from skill_manager.desktop.app import Window, application
from skill_manager.desktop.widgets import Choice, Panel, checked
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.paths import io_path
from skill_manager.library.sources import Catalog


def settle():
    assert QThreadPool.globalInstance().waitForDone(10000)
    QApplication.processEvents()
    QApplication.processEvents()


def press(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    settle()


def click_check(grid, index):
    QTest.mouseClick(
        grid.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        grid.visualItemRect(grid.item(index, 0)).center(),
    )
    settle()


def skill(directory, name, version=1):
    path = directory / name
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: 本地 {name}\nversion: {version}\n---\n第 {version} 版",
        encoding="utf8",
    )


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    application()
    lib = Library(tmp_path / "仓库")
    roots = []
    for i in range(3):
        root = tmp_path / ("普通项目和较长的技能目录路径" * 3) / f"platform-{i}"
        root.mkdir(parents=True)
        roots.append(lib.register(f"平台 {i}", root, readonly=i == 2))
    source = tmp_path / "source"
    for name in ("aa-daily", "bb-weekly", "cc-report"):
        skill(source, name)
    messages = []
    for module in (dialogs, window):
        monkeypatch.setattr(
            module, "notice", lambda _, title, text: messages.append((title, str(text)))
        )
    w = Window(lib, tmp_path, False)
    w.resize(940, 590)
    w.show()
    settle()
    yield w, lib, roots, source, messages
    w.close()
    settle()


def drive_review(monkeypatch, accepted):
    """Use the normal review dialog; only replace its blocking event loop."""
    previews = []

    def show(panel):
        assert panel.windowTitle() == "变更前检查"
        panel.show()
        settle()
        previews.append((panel.action.text(), panel.findChild(QPlainTextEdit).toPlainText()))
        cancel = next(b for b in panel.findChildren(QPushButton) if b.text() == "取消")
        press(panel.action if accepted else cancel)
        return panel.result()

    monkeypatch.setattr(Panel, "exec", show)
    return previews


def test_drop_previews_one_local_source_without_installing_or_moving(desktop):
    w, lib, _, source, messages = desktop
    panel = dialogs.ImportPanel(w, lib)
    panel.show()
    settle()
    target = panel.welcome
    assert target.isVisible() and not panel.preview.isVisible()
    mime = QMimeData()
    args = (Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.ShiftModifier)
    point = target.rect().center()
    local = QUrl.fromLocalFile(str(source / "aa-daily" / "SKILL.md"))
    for urls in ([QUrl("https://example.invalid/sample.zip")], [local, local]):
        mime.setUrls(urls)
        enter = QDragEnterEvent(point, *args)
        QApplication.sendEvent(target, enter)
        assert not enter.isAccepted()
    mime.setUrls([local])
    enter = QDragEnterEvent(point, *args)
    QApplication.sendEvent(target, enter)
    assert enter.isAccepted() and enter.dropAction() == Qt.CopyAction
    drop = QDropEvent(QPointF(point), *args)
    QApplication.sendEvent(target, drop)
    settle()
    assert drop.isAccepted() and drop.dropAction() == Qt.CopyAction
    assert panel.preview.isVisible() and not target.isVisible()
    assert panel.grid.rowCount() == 1 and "aa-daily" in panel.details.toPlainText()
    assert (source / "aa-daily" / "SKILL.md").is_file() and not lib.history()
    panel.path.clear()
    settle()
    assert target.isVisible() and panel.catalog is None and not messages
    panel.reject()


def test_history_filter_tracks_the_exact_visible_record_and_hides_stale_details(desktop):
    w, lib, roots, source, _ = desktop
    empty = dialogs.History(w, lib)
    empty.show()
    settle()
    assert empty.records.empty.isVisible() and not empty.records.search.isVisible()
    empty.reject()
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:1])
        lib.install(catalog.rows[1:2], roots[1:2])
    history = dialogs.History(w, lib, read_only=True)
    history.show()
    settle()
    search = history.records.search
    search.setText("PLATFORM-0 aa-daily")
    assert history.grid.currentRow() == 1 and history.grid.isRowHidden(0)
    assert "aa-daily" in history.info.toPlainText()
    assert history.grid.cellWidget(1, 3) is None
    search.setText("no match")
    assert not history.info.toPlainText() and not history.grid.isVisible()
    assert history.records.missing.isVisible() and not history.info.isVisible()
    search.clear_action.trigger()
    assert history.grid.isVisible() and history.info.isVisible()
    assert history.grid.currentRow() == 0 and "bb-weekly" in history.info.toPlainText()
    history.reject()
    assert len(lib.history()) == 2


def test_filter_platforms_keeps_settings_bound_to_the_original_directory(desktop, monkeypatch):
    w, lib, roots, _, _ = desktop
    panel = dialogs.Platforms(w, lib)
    selected = []
    monkeypatch.setattr(panel, "edit", selected.append)
    panel.show()
    settle()
    panel.records.search.setText("只读 platform-2")
    settle()
    assert panel.grid.isRowHidden(0) and panel.grid.currentRow() == 2
    press(panel.grid.cellWidget(2, 4))
    assert selected == [roots[2]]
    panel.render()
    assert panel.grid.currentRow() == 2 and panel.grid.isRowHidden(0)
    panel.reject()


def test_import_keeps_the_previewed_row_visible_when_clearing_a_filter(desktop):
    w, lib, _, source, _ = desktop
    for i in range(8):
        skill(source, f"sample-{i}")
    panel = dialogs.ImportPanel(w, lib)
    panel.show()
    panel.fill(str(source))
    settle()
    panel.search.setText("sample-7")
    press(panel.all)
    panel.search.clear_action.trigger()
    settle()
    current = panel.grid.currentRow()
    assert checked(panel.grid) == [current] and panel.all.partial
    assert "sample-7" in panel.details.toPlainText()
    assert (
        panel.grid.viewport()
        .rect()
        .contains(panel.grid.visualItemRect(panel.grid.item(current, 1)))
    )
    panel.reject()


def test_source_filter_and_preview_have_one_scope(desktop, monkeypatch):
    w, lib, roots, source, messages = desktop
    panel = dialogs.ImportPanel(w, lib)
    panel.show()
    panel.fill(str(source))
    settle()
    assert panel.height() < w.height()
    assert panel.findChild(QScrollArea).horizontalScrollBar().maximum() == 0
    assert set(panel.roots.checks) == set(roots[:2])
    press(panel.all)
    panel.search.setText("bb-")
    assert panel.grid.currentRow() == 1 and checked(panel.grid) == [1]
    assert "bb-weekly" in panel.details.toPlainText() and panel.all.isChecked()
    panel.search.setText("does-not-match")
    assert "没有匹配" in panel.details.toPlainText()
    assert not panel.action.isEnabled() and not panel.all.isEnabled()
    panel.search.clear()
    assert not checked(panel.grid)
    press(panel.roots.checks[roots[0]])
    panel.fill(str(source / "bb-weekly"))
    assert not panel.roots.selected() and checked(panel.grid) == [0]
    press(panel.roots.checks[roots[0]])
    cancelled = drive_review(monkeypatch, False)
    press(panel.action)
    target = Path(lib.roots[roots[0]]["path"]) / "bb-weekly"
    assert not target.exists() and not lib.history()
    assert str(target) in cancelled[0][1] and panel.isVisible()
    drive_review(monkeypatch, True)
    press(panel.action)
    assert (target / "SKILL.md").exists() and len(lib.history()) == 1
    assert panel.catalog is None and not messages


def test_updates_follow_mouse_and_keyboard_selection(desktop, monkeypatch):
    w, lib, roots, source, messages = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:2], roots[:1])
    skill(source, "aa-daily", 2)
    skill(source, "bb-weekly", 3)
    rows = lib.inventory()
    offers, errors = lib.check(rows)
    assert not errors
    panel = dialogs.Updates(w, lib, rows, offers)
    panel.show()
    settle()
    assert not panel.action.isEnabled()
    click_check(panel.grid, 1)
    assert checked(panel.grid) == [1] and panel.grid.currentRow() == 1
    assert "bb-weekly" in panel.diff.toPlainText() and "+第 3 版" in panel.diff.toPlainText()
    panel.grid.setCurrentCell(0, 1)
    panel.grid.setFocus()
    QTest.keyClick(panel.grid, Qt.Key.Key_Space)
    assert panel.all.isChecked()
    QTest.keyClick(panel.grid, Qt.Key.Key_Space)
    assert not panel.all.isChecked() and checked(panel.grid) == [1]
    previews = drive_review(monkeypatch, True)
    press(panel.action)
    assert "bb-weekly" in previews[0][1] and "aa-daily" not in previews[0][1]
    assert [r.pkg.version for r in lib.inventory()] == ["1", "3"] and not messages


def test_failed_recheck_clears_old_offers_and_reports_unknown_state(desktop):
    w, lib, roots, source, messages = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:1])
    w.refresh()
    settle()
    skill(source, "aa-daily", 2)
    w.check()
    settle()
    assert len(w.offers) == 1 and not messages
    w.search.setText("does-not-match")
    assert w.empty_name.text() == "没有匹配的更新"
    moved = source.rename(source.with_name("unavailable"))
    w.check()
    settle()
    assert not w.offers and not w.filtered
    assert messages[-1][0] == w.empty_name.text() == "部分来源未能检查"
    moved.rename(source)
    w.check()
    settle()
    assert not w.update_errors and len(w.filtered) == 1


def test_missing_copy_uninstall_and_restore_respect_new_user_files(desktop, monkeypatch):
    w, lib, roots, source, messages = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:1])
    target = Path(lib.roots[roots[0]]["path"]) / "aa-daily"
    target.rename(source.with_name("away"))
    panel = dialogs.Distribution(w, lib, lib.inventory(), True)
    panel.show()
    settle()
    press(panel.roots.checks[roots[0]])
    assert "另取消 1 份缺失副本的安装登记" in panel.status.text()
    previews = drive_review(monkeypatch, True)
    press(panel.action)
    assert "仅变更缺失目标登记" in previews[0][1] and not target.exists()
    history = dialogs.History(w, lib)
    history.show()
    settle()
    assert "仅变更缺失副本登记" in history.info.toPlainText()
    skill(target.parent, target.name, 7)
    press(history.grid.cellWidget(0, 3))
    assert messages[-1][0] == "无法恢复" and history.isVisible()
    assert "第 7 版" in (target / "SKILL.md").read_text(encoding="utf8")
    assert len(lib.history()) == 2
    history.close()


def test_long_version_invalid_preview_and_failed_save_preserve_context(desktop, monkeypatch):
    w, lib, roots, _, messages = desktop
    root = Path(lib.roots[roots[0]]["path"])
    skill(root, "long-version", "详" * 300)
    row = lib.inventory()[0]
    (row.folder / "SKILL.md").write_bytes(b"x" * (1024 * 1024 + 1))
    panel = dialogs.Details(w, lib, row)
    panel.show()
    settle()
    assert panel.width() < w.width() and panel.height() < w.height()
    assert "超过 1 MB" in panel.findChild(QPlainTextEdit).toPlainText()

    def blocked(*_, **kwargs):
        raise LibraryError("资料只读")

    monkeypatch.setattr(lib, "label", blocked)
    panel.tags.setText("新标签")
    press(panel.action)
    assert panel.isVisible() and panel.tags.text() == "新标签"
    assert messages == [("技能资料未保存", "资料只读")]
    panel.close()


def test_mixed_uninstall_never_widens_to_unselected_original(desktop, monkeypatch):
    w, lib, roots, source, messages = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:1])
    original = Path(lib.roots[roots[1]]["path"])
    skill(original, "local")
    managed = Path(lib.roots[roots[0]]["path"]) / "aa-daily"
    panel = dialogs.Distribution(w, lib, lib.inventory(), True)
    panel.show()
    settle()
    assert not panel.remove.isEnabled() and not panel.action.isEnabled()
    press(panel.roots.checks[roots[0]])
    cancelled = drive_review(monkeypatch, False)
    press(panel.action)
    assert managed.exists() and (original / "local").exists()
    assert "确认卸载" in cancelled[0][0] and str(original) not in cancelled[0][1]
    drive_review(monkeypatch, True)
    press(panel.action)
    assert not managed.exists() and (original / "local").exists()
    assert len(lib.state["items"]) == 1
    history = dialogs.History(w, lib)
    history.show()
    settle()
    cancelled = drive_review(monkeypatch, False)
    press(history.grid.cellWidget(0, 3))
    assert not managed.exists() and "操作 #" in cancelled[0][1]
    drive_review(monkeypatch, True)
    press(history.grid.cellWidget(0, 3))
    assert managed.is_dir() and not messages
    lib.restore(lib.history()[0]["id"])
    again = dialogs.History(w, lib)
    assert again.grid.cellWidget(2, 3) is not None
    again.close()


def test_readonly_target_blocks_removing_all_copies(desktop):
    w, lib, roots, source, _ = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:2])
    lib.configure(roots[1], active=True, readonly=True)
    panel = dialogs.Distribution(w, lib, lib.inventory(), True)
    assert not panel.remove.isEnabled()
    assert list(panel.roots.checks) == [roots[0]]
    assert not panel.action.isEnabled()
    panel.close()


def test_unavailable_library_drops_writable_rows_until_refresh(desktop, monkeypatch):
    w, lib, roots, source, _ = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:1])
    w.refresh()
    settle()
    press(w.all)
    assert w.selected()

    def blocked():
        raise LibraryError("仓库目录不可读")

    with monkeypatch.context() as ctx:
        ctx.setattr(lib, "inventory", blocked)
        w.refresh()
        settle()
        assert not w.selected() and w.issues.isVisible() and "读取失败" in w.status.text()
        assert not w.batch_remove.isEnabled() and not w.batch_sync.isEnabled()
    w.refresh()
    settle()
    assert len(w.filtered) == 1 and not w.selected() and not w.issues.isVisible()


def test_interrupted_operation_preserves_paths_and_offers_read_only_history(desktop, monkeypatch):
    w, lib, roots, source, messages = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:1], roots[:1])
    root = Path(lib.roots[roots[0]]["path"])
    original = root / "aa-daily" / "SKILL.md"
    marker = lib.folder / ".sm-pending-invalid.json"
    marker.write_bytes(b"incomplete record")
    leftovers = [root / f".sm-old-{i:032x}" for i in range(24)]
    for path in leftovers:
        io_path(path).mkdir()
        (io_path(path) / "SKILL.md").write_text("original", encoding="utf8")
    before = {p: p.read_bytes() for p in [marker, *io_path(root).rglob("SKILL.md")]}
    assert len(before) == 26
    w.refresh()
    settle()
    assert w.recovery.isVisible() and not w.issues.isVisible()
    assert "相关写入已暂停" in w.recovery_summary.text() and len(lib.recovery_warnings) == 2
    press(w.all)
    for b in (w.recovery_details, w.recovery_history, w.batch_sync, w.batch_remove):
        assert b.isVisible() and w.rect().contains(b.mapTo(w, b.rect().bottomRight()))
    w.search.setText("no-matches")
    assert w.recovery.isVisible() and not w.filtered
    copies, panels = [], []
    monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(setText=copies.append))

    def inspect(panel):
        panel.show()
        settle()
        assert panel.width() < w.width() and panel.height() < w.height()
        if isinstance(panel, dialogs.History):
            assert panel.grid.cellWidget(0, 3) is None
            assert str(original.parent) in panel.info.toPlainText()
            assert not any(b.text() in ("撤销", "恢复") for b in panel.findChildren(QPushButton))
        else:
            warning = "".join(x.text() for x in panel.findChildren(QLabel))
            assert all(
                word in warning for word in ("其他窗口", "刷新", "备份", "保留原件", "不要覆盖")
            )
            text = panel.findChild(QPlainTextEdit)
            assert text.isReadOnly() and text.verticalScrollBar().maximum() > 0
            controls = {b.text(): b for b in panel.findChildren(QPushButton)}
            press(controls["复制全部"])
            assert copies == [text.toPlainText()] and len(copies[0]) > 2200
            assert all(str(path) in copies[0] for path in [marker, *leftovers])
            press(controls["核对操作历史"])
            assert panel.isVisible()
        panels.append(panel.windowTitle())
        panel.reject()
        return panel.result()

    monkeypatch.setattr(Panel, "exec", inspect)
    press(w.recovery_details)
    press(w.recovery_history)
    assert panels == ["核对操作历史", "文件操作待核对", "核对操作历史"]
    assert before == {p: p.read_bytes() for p in [marker, *io_path(root).rglob("SKILL.md")]}
    assert not messages and len(lib.history()) == 1
    verified = source.with_name("verified")
    verified.mkdir()
    for path in [marker, *leftovers]:
        io_path(path).rename(io_path(verified) / path.name)
    w.refresh_page()
    settle()
    assert not w.recovery.isVisible() and not w.issues.isVisible() and original.exists()


def test_scan_notice_is_not_truncated_without_recovery_warnings(desktop, monkeypatch):
    w, lib, roots, _, _ = desktop
    root = Path(lib.roots[roots[0]]["path"])
    for i in range(24):
        invalid = root / f"invalid-{i}"
        invalid.mkdir()
        (invalid / "SKILL.md").write_text("invalid", encoding="utf8")
    w.refresh()
    settle()
    assert w.issues.isVisible() and not w.recovery.isVisible()
    shown = []

    def inspect(panel):
        shown.append(panel.findChild(QPlainTextEdit).toPlainText())
        assert not any(b.text() == "核对操作历史" for b in panel.findChildren(QPushButton))
        return 0

    monkeypatch.setattr(Panel, "exec", inspect)
    press(w.issues)
    assert len(shown[0]) > 2200 and all(message in shown[0] for message in lib.errors)


def test_mixed_categories_require_a_choice(desktop, monkeypatch):
    w, lib, roots, source, messages = desktop
    with Catalog(source) as catalog:
        lib.install(catalog.rows[:2], roots[:1])
    lib.organize("日报")
    lib.label([lib.inventory()[0].key], category="日报")
    w.refresh()
    settle()
    press(w.all)
    observed = []

    def choose(panel):
        box = panel.findChild(Choice)
        observed.append((box.currentIndex(), panel.action.isEnabled()))
        box.setCurrentText("日报")
        panel.action.click()
        return panel.result()

    monkeypatch.setattr(Panel, "exec", choose)
    press(w.batch_cat)
    assert observed == [(-1, False)] and not messages
    assert all(r.category == "日报" for r in lib.inventory())
