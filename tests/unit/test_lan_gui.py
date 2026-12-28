"""Two independent desktops sharing via the actual HTTPS listener, on loopback only."""

import os
import socket

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit

from skill_manager.desktop import app, team_lan, team_panel
from skill_manager.desktop.team_admin import Credential, MemberEditor
from skill_manager.desktop.team_lan import Sharing, VerifyInvite
from skill_manager.desktop.team_panel import MEMBERS, TeamPanel
from skill_manager.desktop.team_setup import FirstCredential, ResetAdministrator, TeamSetup
from skill_manager.desktop.widgets import Panel
from skill_manager.desktop.window import Window
from skill_manager.library.manager import Library
from skill_manager.team import lan, maintenance
from skill_manager.team.client import LocalClient
from skill_manager.team.protocol import TeamError
from skill_manager.team.registry import Registry


def settle():
    for _ in range(4):
        QApplication.processEvents()
        assert QThreadPool.globalInstance().waitForDone(10000)
    QApplication.processEvents()


def press(widget):
    assert widget.isVisible() and widget.isEnabled(), widget.text()
    widget.click()
    settle()


@pytest.fixture
def dialogs(monkeypatch):
    app.application()
    steps, errors = [], []
    original = Panel.exec

    def execute(dialog):
        def run():
            try:
                cls, action = steps.pop(0)
                assert isinstance(dialog, cls)
                action(dialog)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if dialog.isVisible():
                    dialog.done(0)

        QTimer.singleShot(0, run)
        return original(dialog)

    monkeypatch.setattr(lan, "local_addresses", lambda: ["127.0.0.1"])
    monkeypatch.setattr(Panel, "exec", execute)
    yield steps
    settle()
    if errors:
        raise errors[0]
    assert not steps


@pytest.fixture
def desktop(tmp_path, dialogs):
    windows = []

    def make(name):
        window = Window(Library(tmp_path / name), tmp_path, False)
        windows.append(window)
        window.learner.timer.stop()
        window.show()
        window.resize(940, 590)
        window.team()
        settle()
        assert isinstance(window.tool, TeamSetup)
        return window

    yield make
    for window in windows:
        window.close()
        window.deleteLater()
    settle()


def test_create_share_invite_join_reissue_and_stop(monkeypatch, tmp_path, dialogs, desktop):
    pytest.importorskip("uvicorn")
    pytest.importorskip("cryptography")
    owner, guest = desktop("主机"), desktop("成员")
    storage = tmp_path / "独立 数据"
    storage.mkdir()
    saved, invites = [], []
    selection = iter([tmp_path, storage, tmp_path])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(next(selection)))
    setup = owner.tool
    press(setup.local_tab)
    press(setup.locate)
    assert "空文件夹" in setup.status.text()
    press(setup.locate)
    assert setup.folder == storage
    setup.team_name.setText("研发协作")
    setup.admin.setText("管理员")

    def store_token(dialog):
        saved.append(dialog.key.text())
        dialog.done_button.click()

    dialogs.append((FirstCredential, store_token))
    press(setup.action)
    team = owner.tool
    assert isinstance(team, TeamPanel) and not owner.team_host.running
    assert (storage / "team.db").is_file()
    assert not any((owner.lib.folder / "team-service").glob("*"))

    def start(dialog):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            reserved.listen()
            dialog.port.setText(str(reserved.getsockname()[1]))
            press(dialog.start)
            assert dialog.status.isVisible() and not owner.team_host.running
        press(dialog.start)
        assert owner.team_host.running, dialog.status.text()
        assert dialog.fingerprint.text() == owner.team_host.service.fingerprint
        press(dialog.save)
        assert "已备份" in dialog.status.text()
        dialog.next.click()

    dialogs.append((Sharing, start))
    press(team.manage)
    assert team.mode == MEMBERS and team.inviting
    assert len(list(tmp_path.glob("Team-*/" + maintenance.SNAPSHOT))) == 1
    real_service = owner.team_host.service

    def create_member(dialog):
        dialog.name.setText("小陈")
        dialog.role.setCurrentIndex(dialog.role.findData("reviewer"))
        dialog.action.click()

    def keep_invite(dialog):
        assert dialog.invitation and dialog.copy.text() == "复制邀请"
        assert dialog.value.echoMode() == QLineEdit.EchoMode.Password
        invites.append(dialog.value.text())
        assert saved[0] not in invites[-1]
        dialog.done_button.click()
        assert not dialog.value.text()

    dialogs.extend([(MemberEditor, create_member), (Credential, keep_invite)])
    press(team.add)
    assert team.selected["name"] == "小陈" and team.rotate.text() == "重新邀请"
    join = guest.tool
    join.addr.setText(invites[0][:-12])
    press(join.action)
    assert "邀请" in join.status.text() and not guest.team_client
    join.addr.setText(invites[0])
    assert join.addr.echoMode() == QLineEdit.EchoMode.Password and join.key.isHidden()

    def verify(dialog):
        labels = [label.text() for label in dialog.findChildren(QLabel)]
        assert real_service.fingerprint in labels
        fields = [box.text() for box in dialog.findChildren(QLineEdit)]
        assert fields == ["研发协作", "小陈", real_service.endpoint]
        dialog.action.click()

    dialogs.append((VerifyInvite, lambda dialog: dialog.reject()))
    press(join.action)
    assert guest.tool is join and not guest.team_client
    dialogs.append((VerifyInvite, verify))
    press(join.action)
    assert guest.tool.me["role"] == "reviewer"
    assert not guest.team_endpoint and not guest.tool.manage.isVisible()
    press(guest.tool.disconnect_button)
    assert guest.tool.addr.text() == ""
    monkeypatch.setattr(team_panel, "confirm", lambda *_: True)
    dialogs.append((Credential, keep_invite))
    press(team.rotate)
    assert invites[0] != invites[1]
    for index in (0, 1):
        guest.tool.addr.setText(invites[index])
        dialogs.append((VerifyInvite, verify))
        press(guest.tool.action)
        if not index:
            assert not guest.team_client and "失效" in guest.tool.status.text()
    assert guest.tool.me["name"] == "小陈"
    press(team.disconnect_button)
    assert owner.team_host.running and not owner.tool.locate.isEnabled()

    def stop(dialog):
        assert not dialog.save.isVisible() and not dialog.next.isVisible()
        press(dialog.stop)
        assert not real_service.running
        dialog.done_button.click()

    monkeypatch.setattr(team_lan, "confirm", lambda *_: True)
    dialogs.append((Sharing, stop))
    press(owner.tool.manage)
    assert not owner.team_host.running and owner.tool.locate.isEnabled()
    owner.close()
    loaded = desktop("主机")
    assert loaded.tool.folder == storage and not loaded.team_host.running
    assert loaded.team_host.port == real_service.port
    loaded.tool.key.setText(saved[0])
    press(loaded.tool.action)
    dialogs.append((Sharing, lambda dialog: press(dialog.start)))
    press(loaded.tool.manage)
    hosted = loaded.team_host.service
    assert hosted.running and hosted.fingerprint == real_service.fingerprint
    press(guest.tool.refresh_button)
    assert not guest.tool.stale
    loaded.close()
    assert not hosted.running
    for folder in (guest.lib.folder, loaded.lib.folder):
        for path in folder.rglob("*"):
            if path.is_file():
                assert all(secret.encode() not in path.read_bytes() for secret in invites + saved)


def test_offline_and_stale_access_do_not_expose_team(desktop, monkeypatch):
    win = desktop("离线")
    setup = win.tool
    directory = setup.folder
    registry = Registry(directory)
    token = registry.create("离线组", "甲")["token"]
    client = LocalClient(directory, token)
    client.call("snapshot")
    monkeypatch.setattr(lan, "local_addresses", lambda: [])
    sharing = Sharing(setup, win.team_host, client)
    sharing.show()
    assert not sharing.start.isEnabled() and "未找到" in sharing.status.text()
    monkeypatch.setattr(lan, "local_addresses", lambda: ["10.0.0.1", "192.168.3.10"])
    monkeypatch.setattr(team_lan, "adapter_names", lambda: {"192.168.3.10": "Wi-Fi"})
    press(sharing.refresh)
    assert not sharing.start.isEnabled() and "多个" in sharing.status.text()
    sharing.host.setCurrentIndex(1)
    assert sharing.start.isEnabled() and "Wi-Fi" in sharing.host.currentText()
    assert sharing.host.currentData() == "192.168.3.10"
    monkeypatch.setattr(lan, "local_addresses", lambda: ["127.0.0.1"])
    press(sharing.refresh)
    sharing.port.setText("65536")
    press(sharing.start)
    assert "端口" in sharing.status.text()
    sharing.port.setText("8765")
    client.close()
    press(sharing.start)
    assert not win.team_host.running and "退出" in sharing.status.text()
    sharing.reject()
    with pytest.raises(TeamError):
        team_lan.local_path(directory / ".." / "外部")


def test_admin_recovery_requires_local_folder_name_and_confirmation(desktop, dialogs):
    win = desktop("找回")
    setup = win.tool
    assert not setup.reset_admin.isVisible()
    registry = Registry(setup.folder)
    original = registry.create("质检", "小敏")["token"]
    setup.reload()
    assert not setup.reset_admin.isVisible()
    press(setup.local_tab)

    def cancel(dialog):
        assert not dialog.action.isEnabled()
        assert any("写权限" in s.text() for s in dialog.findChildren(QLabel))
        dialog.name.setText("小敏")
        dialog.reject()

    def reset(name):
        def go(dialog):
            dialog.name.setText(name)
            dialog.action.click()

        return go

    dialogs.extend([(ResetAdministrator, cancel), (ResetAdministrator, reset("错误管理员"))])
    press(setup.reset_admin)
    press(setup.reset_admin)
    assert "未找到" in setup.status.text()
    assert registry.call(original, "snapshot")["me"]["name"] == "小敏"
    replacement = []

    def save(dialog):
        replacement.append(dialog.key.text())
        dialog.done_button.click()

    dialogs.extend([(ResetAdministrator, reset("小敏")), (FirstCredential, save)])
    press(setup.reset_admin)
    assert isinstance(win.tool, TeamPanel) and win.tool.me["name"] == "小敏"
    assert replacement[0] != original and not win.team_host.running
    with pytest.raises(TeamError):
        registry.call(original, "snapshot")
    assert "recover_admin" in str(registry.call(replacement[0], "audit"))
