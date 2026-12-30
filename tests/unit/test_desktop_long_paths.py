"""UI checks must see the same long Windows paths as the library."""

import os
import tempfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent
from PySide6.QtWidgets import QApplication

from skill_manager.desktop import app, dialogs, insights, learner, profiles, team_demo
from skill_manager.library.availability import Snapshot
from skill_manager.library.paths import clean_path, io_path


@pytest.fixture
def project(tmp_path):
    with TemporaryDirectory(dir=io_path(tmp_path)) as folder:
        path = clean_path(folder)
        while len(str(path)) < 280:
            path /= "演示 项目目录-0123456789"
        io_path(path).mkdir(parents=True)
        yield path


def test_long_registered_platforms_and_drop_keep_the_logical_paths(project):
    app.application()
    roots = {}
    for key in ("writable", "readonly", ".system", "missing", "inactive"):
        path = project / key
        if key != "missing":
            io_path(path).mkdir()
        roots[key] = dict(
            name=key, path=str(path), active=key != "inactive", readonly=key == "readonly"
        )
    library = SimpleNamespace(roots=roots)
    assert list(dialogs.writable(library)) == ["writable"]
    panel = dialogs.Platforms(None, library)
    source = dialogs.ImportPanel(None, library)
    try:
        assert [panel.grid.item(i, 3).text() for i in range(5)] == [
            "已启用",
            "已启用",
            "已启用",
            "离线",
            "已停用",
        ]
        assert [panel.grid.item(i, 2).text() for i in range(3)] == ["可管理", "只读", "只读"]
        folder = project / "writable"
        assert panel.grid.item(0, 1).toolTip() == str(folder)
        assert list(source.roots.checks) == ["writable"]
        option = source.roots.checks["writable"]
        assert option.toolTip() == str(folder) and str(folder) in option.accessibleName()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(folder))])
        event = QDragEnterEvent(
            source.welcome.rect().center(),
            Qt.CopyAction | Qt.MoveAction,
            mime,
            Qt.LeftButton,
            Qt.ShiftModifier,
        )
        QApplication.sendEvent(source.welcome, event)
        assert event.isAccepted() and event.dropAction() == Qt.CopyAction
        manifest = "---\nname: deep-preview\n---\n说明"
        (io_path(folder) / "SKILL.md").write_bytes(manifest.encode("utf8"))
        assert dialogs.manifest_preview(folder) == manifest
    finally:
        panel.reject()
        source.reject()


def test_long_saved_project_and_cli_keep_the_same_scope(project, monkeypatch):
    loaded = []

    def launch(*args, **kwargs):
        loaded.append(kwargs["project"])
        return 0

    monkeypatch.setattr(app, "launch", launch)
    assert app.main(["--project", str(project), "--evolution", "--no-tray"]) == 0
    profile = SimpleNamespace(
        busy=False,
        can_discard=lambda: True,
        path=SimpleNamespace(itemData=lambda _: project),
        load=loaded.append,
        project=project,
        window=SimpleNamespace(project=project),
        status=SimpleNamespace(setText=lambda _: None, setToolTip=lambda _: None),
        set_busy=lambda _: None,
        probe=SimpleNamespace(request=loaded.append),
    )
    profiles.Projects.open_saved(profile, 1)
    profiles.Projects.run(profile, "load")
    assert loaded == [project] * 3


def test_background_learning_still_requires_consent_for_long_paths(project, monkeypatch):
    folder = project / "data"
    io_path(folder).mkdir()
    (io_path(folder) / "learning.db").touch()
    enabled, calls = False, []
    fake = SimpleNamespace(project=project, settings=lambda: {"automatic": enabled})
    monkeypatch.setattr(learner, "Learning", lambda *args: fake)
    window = SimpleNamespace(
        pending_check=False, project=project, lib=SimpleNamespace(folder=folder)
    )
    check = SimpleNamespace(
        window=window, job=None, reviewing=False, start=lambda *args: calls.append(args)
    )
    learner.Learner.background(check)
    assert not calls
    enabled = True
    learner.Learner.background(check)
    assert calls == [(fake, True)]
    window.project = project / "missing"
    learner.Learner.background(check)
    assert len(calls) == 1


def test_diagnostics_reads_the_existing_journal_under_a_long_path(project, monkeypatch):
    (io_path(project) / "governance.db").touch()
    calls = []

    def journal(folder, scope):
        calls.append((folder, scope))
        return SimpleNamespace(ignored=set)

    monkeypatch.setattr(insights, "Journal", journal)
    window = SimpleNamespace(
        project=project,
        snapshot=Snapshot(),
        home=project,
        rows=[],
        lib=SimpleNamespace(roots={}, errors=[], folder=project),
    )
    insights.Inspect(window, 1).run()
    assert calls == [(project, project)]


def test_team_demo_leaves_no_artifacts_under_a_long_temp(project, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(project))
    messages, observed = [], []
    monkeypatch.setattr(team_demo, "notice", lambda _, title, why: messages.append((title, why)))

    def close(dialog):
        observed.append(dialog.lib.folder)
        assert dialog.panel.me["role"] == "reviewer"
        dialog.reject()

    monkeypatch.setattr(team_demo.Demo, "exec", close)
    assert app.main(["--team-demo"]) == 0, messages
    assert len(observed) == 1 and observed[0].is_relative_to(project)
    assert not list(io_path(project).iterdir()) and not messages
