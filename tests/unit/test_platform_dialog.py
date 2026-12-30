"""Exercise the two explicit review actions without depending on installed clients."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QCheckBox, QPushButton, QWidget

from skill_manager.desktop import dialogs
from skill_manager.desktop.app import application
from skill_manager.desktop.widgets import Panel
from skill_manager.library import client_probe
from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.platforms import OPEN, QODER
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare


@pytest.fixture
def setup(tmp_path):
    application()
    home = tmp_path / "home"
    project = tmp_path / "project"
    first = home / ".agents/skills/query"
    second = project / ".opencode/skills"
    src = tmp_path / "src"
    for path in (first, second, src):
        path.mkdir(parents=True)
    for folder, body in [(first, "original"), (src, "project")]:
        (folder / "SKILL.md").write_text(
            "---\nname: query\ndescription: audit task\n---\n" + body, encoding="utf8"
        )
    lib = Library(tmp_path / "library", home)
    lib.discover(home, project)
    host = QWidget()
    host.project = project
    host.home = home
    yield host, lib, project, second, src
    host.close()


def test_ambiguous_install_needs_explicit_acknowledgement_before_review_accepts(setup, monkeypatch):
    host, lib, project, second, src = setup
    with Catalog(src) as catalog:
        rid = lib.register("target", second)
        plan = prepare(lib, Snapshot(), project, "install", catalog.rows, [rid])

    def check(panel):
        assert not panel.action.isEnabled()
        (ack,) = [w for w in panel.findChildren(QCheckBox) if "同名" in w.text()]
        ack.click()
        assert panel.action.isEnabled()
        ack.click()
        assert not panel.action.isEnabled()
        return 0

    monkeypatch.setattr(Panel, "exec", check)
    assert not dialogs.review(host, plan)
    assert not lib.history() and not list(second.iterdir())


def test_platform_check_is_manual_and_clears_stale_results(setup, monkeypatch):
    host, lib, project, second, src = setup
    choices = []
    calls = []
    monkeypatch.setattr(client_probe, "find_client", lambda *args: None)

    def check(lib, scope, client, binary, name):
        calls.append((scope, client, binary, name))
        return SimpleNamespace(render=lambda: "隔离识别测试")

    def open_check(panel):
        choices.append(panel)
        assert panel.project.currentData() == project and not calls
        panel.client.setCurrentText(OPEN)
        panel.program.setText(str(src / "opencode.exe"))
        panel.name.setText("query")
        assert not calls
        panel.start.click()
        assert "隔离识别测试" in panel.output.toPlainText()
        panel.client.setCurrentText(QODER)
        assert not panel.program.text() and not panel.output.toPlainText()

    monkeypatch.setattr(client_probe, "check", check)
    monkeypatch.setattr(Panel, "exec", open_check)
    d = dialogs.Platforms(host, lib)
    (button,) = [b for b in d.findChildren(QPushButton) if b.text() == "核对客户端…"]
    button.click()
    assert choices and calls == [(project, OPEN, src / "opencode.exe", "query")]
    assert not lib.history() and not list(second.iterdir())
    d.close()
