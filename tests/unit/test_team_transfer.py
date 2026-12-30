"""Drive the real Qt team entry point, preview dialogs and the local change journal."""

import io
import os
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit

from skill_manager.desktop import app, dialogs, team_demo, team_transfer
from skill_manager.desktop.team_demo import Demo
from skill_manager.desktop.team_panel import TeamPanel
from skill_manager.desktop.team_setup import FirstCredential, TeamSetup
from skill_manager.desktop.team_transfer import (
    TEXT_LIMIT,
    ChooseSource,
    FileList,
    InstallTargets,
    PackageFiles,
    Submission,
    file_view,
)
from skill_manager.desktop.widgets import Panel
from skill_manager.desktop.window import Window
from skill_manager.library.manager import Library
from skill_manager.library.projects import Journal
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.protocol import TeamError
from skill_manager.team.registry import Registry


def settle():
    for _ in range(6):
        QApplication.processEvents()
        assert QThreadPool.globalInstance().waitForDone(8000)
    QApplication.processEvents()


def click(widget):
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    settle()


@pytest.fixture
def modals(monkeypatch):
    """Leave real modal event loops and worker threads in place."""
    app.application()
    pending, errors = [], []
    original = Panel.exec

    def drive(dialog):
        def interact():
            try:
                expected, step = pending.pop(0)
                assert dialog.isVisible() and isinstance(dialog, expected)
                step(dialog)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if dialog.isVisible():
                    dialog.done(0)

        QTimer.singleShot(0, interact)
        return original(dialog)

    def failed(*args, **kwargs):
        errors.append(AssertionError(str(args[1:])))

    monkeypatch.setattr(Panel, "exec", drive)
    for module in (dialogs, team_demo):
        monkeypatch.setattr(module, "notice", failed)
    yield pending
    settle()
    if errors:
        raise errors[0]
    assert not pending


@pytest.fixture
def demo(tmp_path, modals):
    win = Demo(None, tmp_path / "演练")
    win.show()
    settle()
    try:
        yield win
    finally:
        settle()
        win.reject()
        win.deleteLater()
        settle()


def role(win, name):
    win.roles.setCurrentIndex(win.roles.findData(name))
    settle()
    assert win.role == name
    return win.panel


def test_first_login_logout_and_reentry_have_no_saved_credential(tmp_path, modals):
    lib = Library(tmp_path / "私有")
    win = Window(lib, tmp_path, False)
    win.show()
    win.resize(940, 590)
    settle()
    try:
        assert not (lib.folder / "team-service").exists()
        win.team()
        settle()
        setup = win.tool
        assert isinstance(setup, TeamSetup)
        assert not (lib.folder / "team-service").exists()
        setup.addr.setText("http://team.example.com")
        setup.key.setText("B" * 43)
        click(setup.action)
        assert "HTTPS" in setup.status.text()
        click(setup.local_tab)
        assert not setup.key.text()
        setup.team_name.setText("质量组")
        setup.admin.setText("管理员甲")
        issued = []

        def first(dialog):
            assert dialog.key.echoMode() == QLineEdit.EchoMode.Password
            issued.append(dialog.key.text())
            dialog.done_button.click()

        modals.append((FirstCredential, first))
        click(setup.action)
        assert len(issued) == 1 and isinstance(win.tool, TeamPanel)
        assert win.tool.me["name"] == "管理员甲"
        client = win.team_client
        click(win.tool.close_button)
        assert win.tool is None and client._token
        win.team()
        settle()
        assert win.team_client is client and win.tool.me["role"] == "admin"
        click(win.tool.disconnect_button)
        assert not client._token and win.team_client is None
        assert isinstance(win.tool, TeamSetup) and not win.tool.key.text()
        win.tool.key.setText(issued[0])
        click(win.tool.action)
        assert isinstance(win.tool, TeamPanel)
        session = win.team_client
        win.close()
        settle()
        assert not session._token
        for path in lib.folder.rglob("*"):
            if path.is_file():
                assert issued[0].encode() not in path.read_bytes()
    finally:
        win.close()
        settle()


def test_demo_cli_temporary_data_and_separate_self_check(monkeypatch, modals):
    observed = []

    def drive(win):
        observed.append(win.lib.folder)
        assert win.panel.me["role"] == "reviewer"
        win.reject()
        return 0

    monkeypatch.setattr(Demo, "exec", drive)
    monkeypatch.setattr(app, "self_check", lambda: 42)
    assert app.main(["--team-demo", "--self-check"]) == 42 and not observed
    assert app.main(["--team-demo"]) == 0
    assert len(observed) == 1 and not observed[0].exists()


def test_demo_closing_during_pending_io_keeps_panel_visible(demo):
    panel = demo.panel
    assert panel.selected["waiting"] == 1 and len(panel.entries) == 2
    panel.set_busy(True)
    panel.close_button.click()
    demo.roles.setCurrentIndex(demo.roles.findData("reader"))
    assert demo.isVisible() and panel.isVisible() and demo.role == "reviewer"
    panel.set_busy(False)
    click(panel.close_button)
    assert not demo.isVisible()
    assert all(not session._token for session in demo.clients.values())


def test_demo_admin_can_return_weekly_to_a_previous_approved_version(demo):
    panel = role(demo, "admin")
    weekly = next(row for row in panel.catalog if row["name"] == "周报整理")
    old = next(r for r in panel.releases if r["slug"] == weekly["slug"] and not r["current"])
    panel.client.call(
        "promote", id=old["id"], revision=old["revision"], base=weekly["id"], comment="回到初版"
    )
    reader = role(demo, "reader")
    assert next(row for row in reader.catalog if row["name"] == "周报整理")["id"] == old["id"]


def test_reader_switches_through_normal_plan_and_can_restore_by_history(demo, modals):
    panel = role(demo, "reader")
    lib = demo.lib
    root = Path(next(iter(lib.roots.values()))["path"])
    target = root / "交付检查" / "SKILL.md"
    initial = target.read_bytes()
    assert panel.local(panel.selected) == "版本不同"

    def locations(dialog):
        checks = list(dialog.targets.checks.values())
        assert len(checks) == 1 and checks[0].isChecked() and not checks[0].isEnabled()
        dialog.action.click()

    def review(dialog):
        text = dialog.findChild(QPlainTextEdit).toPlainText()
        assert "1.0.0 → 1.1.0" in text and str(target.parent) in text
        assert panel.selected["digest"] in text
        assert target.read_bytes() == initial
        dialog.action.click()

    modals.extend([(InstallTargets, locations), (Panel, review)])
    click(panel.install)
    assert "1.1.0" in panel.status.text() and panel.local(panel.selected) == "已安装"
    assert target.read_bytes() != initial and any(
        r.team_version == "1.1.0" for r in lib.inventory()
    )
    records = Journal(lib.folder, lib.folder).history()
    assert len(records) == 1 and all(not items for items in records[0][1]["unexpected"].values())
    change = lib.history()[0]["id"]
    lib.restore(change)
    assert target.read_bytes() == initial and any(
        r.team_version == "1.0.0" for r in lib.inventory()
    )


@pytest.mark.parametrize("interrupt", ["retire", "disable", "cancel", "offline", "local"])
def test_install_checks_consumer_and_release_again_after_final_confirmation(
    demo, modals, interrupt, monkeypatch
):
    panel = role(demo, "reader")
    admin = demo.clients["admin"]
    before = demo.lib.rev
    history = len(demo.lib.history())
    target = Path(next(iter(demo.lib.roots.values()))["path"]) / "交付检查" / "SKILL.md"
    original = target.read_bytes()

    def change(dialog):
        if interrupt == "retire":
            item = panel.selected
            admin.call("retire", id=item["id"], revision=item["revision"], comment="停止使用")
        elif interrupt == "disable":
            user = panel.me
            admin.call(
                "member", id=user["id"], revision=user["revision"], role="reader", active=False
            )
        elif interrupt == "cancel":
            dialog.reject()
            return
        elif interrupt == "offline":

            def offline(*args, **kwargs):
                raise TeamError("服务已断开", 503)

            monkeypatch.setattr(panel.client, "call", offline)
        else:
            target.write_bytes(original + b"\nlocal")
        dialog.action.click()

    modals.extend([(InstallTargets, lambda dlg: dlg.action.click()), (Panel, change)])
    click(panel.install)
    assert len(demo.lib.history()) == history and demo.lib.rev == before
    assert target.read_bytes() == original + (b"\nlocal" if interrupt == "local" else b"")
    assert any(r.team_version == "1.0.0" for r in demo.lib.inventory())
    assert not Journal(demo.lib.folder, demo.lib.folder).history()
    if interrupt == "cancel":
        assert "取消" in panel.status.text()
    elif interrupt in {"retire", "disable"}:
        assert panel.stale
    elif interrupt == "offline":
        assert "断开" in panel.status.text()
    else:
        assert "安装未完成" in panel.status.text()


def test_reader_installs_to_repository_only_without_writing_other_platforms(demo, modals):
    panel = role(demo, "reader")
    panel.query.setText("周报")
    settle()
    assert panel.selected["name"] == "周报整理"

    def select_none(dialog):
        assert not dialog.targets.selected()
        dialog.action.click()

    modals.extend([(InstallTargets, select_none), (Panel, lambda dlg: dlg.action.click())])
    click(panel.install)
    assert panel.local(panel.selected) == "仅仓库"
    saved = next(row for row in demo.lib.inventory() if row.pkg.name == "周报整理")
    assert saved.team_version == "1.1.0" and saved.managed and not saved.targets
    assert not (Path(next(iter(demo.lib.roots.values()))["path"]) / "周报整理").exists()


@pytest.mark.parametrize("mode", ["approve", "cancel", "changed"])
def test_submit_the_exact_preview_after_review_only(demo, modals, mode):
    panel = role(demo, "publisher")
    initial = panel.client.call("snapshot")["releases"]
    selected = []

    def choose(dialog):
        dialog.search.setText("复盘")
        assert dialog.selected.pkg.name == "复盘纪要"
        selected.append(dialog.selected)
        dialog.action.click()

    def submit(dialog):
        assert dialog.files.names == ["SKILL.md"] and "项目复盘" in dialog.files.text.toPlainText()
        assert panel.client.call("snapshot")["releases"] == initial
        if mode == "cancel":
            dialog.reject()
            return
        assert dialog.version.text() == "1.0.0"
        dialog.notes.setPlainText("")
        dialog.action.click()
        assert dialog.isVisible() and "请核对" in dialog.status.text()
        dialog.notes.setPlainText("核对项目复盘行动项和负责人。")
        if mode == "changed":
            (selected[0].folder / "SKILL.md").write_text("changed", encoding="utf8")
        dialog.action.click()

    modals.extend([(ChooseSource, choose), (Submission, submit)])
    click(panel.submit)
    saved = panel.client.call("snapshot")["releases"]
    if mode == "approve":
        assert saved[0]["name"] == "复盘纪要" and saved[0]["state"] == "pending"
        assert saved[0]["digest"] == selected[0].pkg.digest
        assert saved[1:] == initial and "已提交" in panel.status.text()
        assert all(
            r["name"] != "复盘纪要" for r in demo.clients["reader"].call("snapshot")["releases"]
        )
    else:
        assert saved == initial
        if mode == "changed":
            assert "未提交" in panel.status.text()


def test_different_teams_do_not_silently_forward_another_source(demo, tmp_path):
    item = next(row for row in demo.rows if row.team_version)
    other = Registry(tmp_path / "other")
    admin = LocalClient(other.folder, other.create("独立团队", "乙")["token"])
    snapshot = admin.call("snapshot")
    second = TeamPanel(demo, admin, snapshot)
    selector = ChooseSource(second, demo.rows)
    try:
        assert item not in selector.rows
        assert [row.pkg.name for row in selector.rows] == ["复盘纪要"]
        with pytest.raises(TeamError):
            team_transfer._pack_source(item, demo.lib, snapshot)
    finally:
        selector.close()
        second.shutdown()
        second.close()
        admin.close()


def test_check_preview_includes_old_new_diff_and_directory_names(demo, modals):
    panel = demo.panel
    before = demo.lib.rev

    def inspect(dialog):
        listing = dialog.findChild(FileList)
        assert listing.names == ["SKILL.md", "references/", "references/checklist.md"]
        listing.diff.click()
        text = listing.text.toPlainText()
        assert "-version: '1.1.0'" in text and "+version: '1.2.0'" in text
        listing.grid.setCurrentCell(1, 0)
        assert "包内目录" in listing.text.toPlainText() and not listing.diff.isEnabled()
        listing.grid.setCurrentCell(2, 0)
        assert "交付清单" in listing.text.toPlainText()
        dialog.accept()

    modals.append((Panel, inspect))
    click(panel.preview)
    assert "已核对" in panel.status.text()
    assert demo.lib.rev == before


def test_preview_keeps_untrusted_text_literal_and_lists_empty_folders(tmp_path, modals):
    root = tmp_path / "source"
    (root / "empty").mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nname: sample\ndescription: test\n---\n<b>literal</b>", encoding="utf8"
    )
    contents = PackageFiles.read(pack(root))
    assert "empty/" in contents.files
    preview = FileList(contents)
    assert preview.text.isReadOnly() and "<b>literal</b>" in preview.text.toPlainText()
    preview.close()


def test_review_can_see_executable_bit_only_change_without_running_script(modals):
    def contents(mode):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr("SKILL.md", "---\nname: review\ndescription: permission check\n---\nReview.")
            row = zipfile.ZipInfo("scripts/first.sh")
            row.create_system = 3
            row.external_attr = mode << 16
            z.writestr(row, b"#!/bin/sh\nexit 0\n")
        return PackageFiles.read(data.getvalue())

    previous = contents(0o100644)
    current = contents(0o100755)
    assert current.files == previous.files and current.package.digest != previous.package.digest
    preview = FileList(current, previous)
    try:
        preview.show()
        index = preview.names.index("scripts/first.sh")
        preview.grid.setCurrentCell(index, 0)
        assert preview.grid.item(index, 1).text() == "有改动"
        assert "POSIX 执行位 111" in preview.hash.text()
        click(preview.diff)
        assert "执行位  000 → 111" in preview.text.toPlainText()
    finally:
        preview.close()


def test_diff_stays_readable_at_unicode_and_binary_boundaries():
    many = "好".encode() * (TEXT_LIMIT // 3 + 1)
    text = file_view(many)
    assert "仅展示前" in text and text.startswith("好") and "�" not in text
    assert "大文件" in file_view(many, b"old", changes=True)
    assert "无换行" in file_view(b"abc", b"ab", changes=True)
    assert "二进制" in file_view(b"\0abc")
    assert "移除" in file_view(None, b"", changes=True)
    assert "新增" in file_view(b"", None, changes=True)
    assert "行数" in file_view(b"a\n" * 3501, b"b", changes=True)
    assert "编码" in file_view(b"\xef\xbb\xbfabc", b"abc", changes=True)
