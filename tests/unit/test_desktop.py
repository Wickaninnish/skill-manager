"""Native, headless acceptance flow. No access to the operator's real platforms."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from skill_manager.desktop import app, dialogs
from skill_manager.desktop.app import application
from skill_manager.desktop.window import Window
from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library


def click(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def make_source(path: Path, version: int):
    path.mkdir(exist_ok=True)
    (path / "SKILL.md").write_text(
        f"---\nname: example\ndescription: 本地验收\nversion: {version}\n---\n第 {version} 版",
        encoding="utf8",
    )


@pytest.mark.parametrize("args", [[], ["desktop"]])
def test_desktop_launch_aliases(args, tmp_path, monkeypatch):
    calls = []

    def launch(folder, *, discover, tray):
        calls.append((folder, discover, tray))
        return 0

    monkeypatch.setattr(app, "launch", launch)
    assert app.main(args) == 0
    assert app.main([*args, "--data-dir", str(tmp_path), "--no-discovery", "--no-tray"]) == 0
    assert calls == [(None, True, True), (tmp_path, False, False)]


def test_unknown_command_does_not_launch(monkeypatch):
    monkeypatch.setattr(
        app, "launch", lambda *a, **kw: pytest.fail("unexpected application launch")
    )
    with pytest.raises(SystemExit) as error:
        app.main(["unknown-command"])
    assert error.value.code == 2


def test_management_flow(tmp_path, monkeypatch):
    qt = application()
    lib = Library(tmp_path / "warehouse")
    lib.organize("办公")
    roots = []
    for name in ["Codex", "Claude Code", "OpenCode"]:
        (tmp_path / name).mkdir()
        roots.append(lib.register(name, tmp_path / name))
    source = tmp_path / "source"
    make_source(source, 1)
    w = Window(lib, tmp_path, False)
    w.show()
    qt.processEvents()
    assert w.empty.isVisible() and "Skill Manager" in w.windowTitle()
    assert w.grab().width() >= 940
    messages = []
    monkeypatch.setattr(
        dialogs, "notice", lambda parent, title, message: messages.append((title, message))
    )
    monkeypatch.setattr(dialogs, "confirm", lambda *args: True)
    install = dialogs.ImportPanel(w, lib)
    install.show()
    install.path.setText(str(source))
    qt.processEvents()
    click(next(b for b in install.findChildren(QPushButton) if b.text() == "读取来源"))
    assert not messages and install.grid.rowCount() == 1 and install.action.isEnabled()
    assert "第 1 版" in install.details.toPlainText()
    click(install.roots.checks[roots[0]])
    click(install.action)
    assert not messages and install.result() == 1
    w.refresh()
    qt.processEvents()
    assert w.grid.rowCount() == 1 and w.grid.isVisible()
    copy = tmp_path / "Codex" / "example" / "SKILL.md"
    assert copy.is_file()
    click(w.grid.cellWidget(0, 1))
    assert lib.inventory()[0].favorite
    click(w.tabs["我的收藏"][0])
    assert w.grid.rowCount() == 1
    item = dialogs.Details(w, lib, w.filtered[0])
    item.show()
    item.tags.setText("文档，日报")
    item.category.setCurrentIndex(1)
    click(item.action)
    w.refresh()
    w.search.setText("无结果")
    assert not w.filtered
    w.search.setText("日报")
    assert len(w.filtered) == 1 and w.filtered[0].category == "办公"
    click(w.all)
    assert len(w.selected()) == 1 and w.batch_sync.isEnabled()
    w.resize(950, 610)
    qt.processEvents()
    assert w.compact and len(w.selected()) == 1
    assert w.grid.columnWidth(2) > 260
    sync = dialogs.Distribution(w, lib, w.selected())
    sync.show()
    click(sync.roots.checks[roots[1]])
    click(sync.action)
    assert sync.result() == 1 and not messages
    w.refresh()
    assert (tmp_path / "Claude Code" / "example" / "SKILL.md").read_bytes() == copy.read_bytes()
    make_source(source, 2)
    w.check()
    assert w.view == "可用更新" and len(w.filtered) == 1
    update = dialogs.Updates(w, lib, w.filtered, w.offers)
    update.show()
    assert "+第 2 版" in update.diff.toPlainText()
    click(update.action)
    assert update.result() == 1 and "第 2 版" in copy.read_text(encoding="utf8")
    w.refresh()
    w.navigate("全部技能")
    remove = dialogs.Distribution(w, lib, w.filtered, True)
    remove.show()
    click(remove.roots.checks[roots[0]])
    click(remove.action)
    assert not messages and not copy.exists()
    history = dialogs.History(w, lib)
    history.show()
    click(history.grid.cellWidget(0, 3))
    assert copy.is_file() and history.result() == 1 and not messages
    assert len(Library(lib.folder).inventory()[0].targets) == 2
    w.close()


def test_offline_directory_and_filter(tmp_path):
    qt = application()
    path = tmp_path / ".agents" / "skills"
    path.mkdir(parents=True)
    make_source(path / "example", 1)
    lib = Library(tmp_path / "warehouse", tmp_path)
    w = Window(lib, tmp_path, False)
    w.show()
    qt.processEvents()
    assert w.grid.rowCount() == 1
    w.root.setCurrentIndex(1)
    w.origin.setCurrentText("仓库")
    assert not w.filtered
    w.origin.setCurrentText("原地")
    assert len(w.filtered) == 1
    dialog = dialogs.Platforms(w, lib)
    assert dialog.grid.rowCount() == 1
    path.rename(tmp_path / "offline")
    w.refresh()
    assert not w.rows and w.issues.isVisible()
    dialog.close()
    w.close()


def test_project_views_and_duplicate_inspection(tmp_path):
    qt = application()
    paths = [
        tmp_path / ".agents/skills/example",
        tmp_path / ".codex/skills/example",
        tmp_path / ".codex/plugins/cache/market/tool/2.0/skills/example",
        tmp_path / ".codex/plugins/cache/market/tool/1.0/skills/example",
    ]
    for i, p in enumerate(paths):
        p.parent.mkdir(parents=True, exist_ok=True)
        make_source(p, i + 1)
    single = paths[0].parent / "single"
    single.mkdir()
    (single / "SKILL.md").write_text("---\nname: single\n---\n", encoding="utf8")
    lib = Library(tmp_path / "lib", tmp_path)
    w = Window(lib, tmp_path, False)
    w.show()
    qt.processEvents()
    assert w.view == "我的技能" and w.grid.rowCount() == 2
    assert len(w.groups[0]) == 2 and "3 份" in w.status.text()
    assert w.grid.item(0, 5).text() == "2 个版本"
    click(w.copies)
    assert len(w.groups) == 1 and "2 份" in w.status.text()
    click(w.all)
    assert len(w.selected()) == 2
    snapshot = Snapshot.parse(
        {
            "data": [
                {
                    "cwd": str(tmp_path),
                    "skills": [
                        {"path": str(p / "SKILL.md"), "enabled": p != paths[1]} for p in paths[:3]
                    ],
                }
            ]
        },
        tmp_path,
    )
    w.runtime_ready(snapshot)
    assert len(w.selected()) == 2 and w.grid.item(0, 6).text() == "部分启用"
    dialog = dialogs.Versions(w, lib, [w.sources[r.key] for r in w.by_name["example"]])
    dialog.show()
    qt.processEvents()
    assert dialog.grid.rowCount() == 4
    for i, s in enumerate(dialog.sources):
        dialog.grid.setCurrentCell(i, 0)
        qt.processEvents()
        assert dialog.location.text() == str(s.row.folder)
        assert dialog.grid.item(i, 1).text() == s.row.pkg.version
        assert dialog.grid.item(i, 2).text() == s.row.pkg.digest[:10]
        assert dialog.remove.isEnabled() == (not s.row.readonly)
        assert f"第 {s.row.pkg.version} 版" in dialog.body.toPlainText()
    dialog.close()
    click(w.tabs["已启用"][0])
    assert not w.copies.isChecked() and w.grid.rowCount() == 1
    assert {r.folder for r in w.groups[0]} == {paths[0], paths[2]}
    click(w.tabs["插件缓存"][0])
    assert [r.folder for r in w.filtered] == [paths[3]]
    assert w.grid.item(0, 6).text() == "历史缓存"
    click(w.tabs["全部技能"][0])
    w.state_filter.setCurrentText("已停用")
    assert [r.folder for r in w.filtered] == [paths[1]]
    w.runtime_ready(Snapshot(warning="查询失败"))
    assert not w.filtered
    w.state_filter.setCurrentText("未核实")
    assert sum(map(len, w.groups)) == 5
    w.navigate("我的技能")
    w.root.setCurrentIndex(w.root.findText("Codex 兼容"))
    click(w.all)
    assert [r.folder for r in w.selected()] == [paths[1]]
    click(w.grid.cellWidget(0, 1))
    assert [r.folder for r in lib.inventory() if r.favorite] == [paths[1]]
    assert not lib.history()
    w.close()


def test_grouped_writes_need_a_source_and_keep_others(tmp_path, monkeypatch):
    qt = application()
    a, b = tmp_path / ".agents/skills/example", tmp_path / ".codex/skills/example"
    for n, p in enumerate([a, b]):
        p.parent.mkdir(parents=True)
        make_source(p, n)
    lib = Library(tmp_path / "lib", tmp_path)
    w = Window(lib, tmp_path, False)
    w.show()
    qt.processEvents()
    click(w.all)
    assert len(w.selected()) == 2
    monkeypatch.setattr(dialogs.Versions, "exec", lambda self: 0)
    w.uninstall()
    assert a.exists() and b.exists() and not lib.history()

    def choose_a(panel):
        panel.show()
        qt.processEvents()
        assert not panel.action.isEnabled()
        i = next(i for i, s in enumerate(panel.sources) if s.row.folder == a)
        panel.grid.setCurrentCell(i, 0)
        click(panel.action)
        return panel.result()

    monkeypatch.setattr(dialogs.Versions, "exec", choose_a)
    selected = w.choose_sources("卸载")
    assert [r.folder for r in selected] == [a]
    confirm = dialogs.Distribution(w, lib, selected, True)
    assert list(confirm.roots.checks) == list(selected[0].targets)
    monkeypatch.setattr(dialogs, "confirm", lambda *args: True)
    confirm.show()
    click(next(iter(confirm.roots.checks.values())))
    click(confirm.action)
    assert not a.exists() and b.exists()
    lib.restore(lib.history()[0]["id"])
    w.refresh()
    assert a.exists() and b.exists() and len(w.groups[0]) == 2
    w.close()
