"""Health review and repair evidence in isolated, disposable repositories."""

import shutil
from pathlib import Path

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.health import batch_reason, cases, priority, rationale
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.projects import Journal
from skill_manager.library.validation import prepare, receipt, scan


@pytest.fixture
def batch(tmp_path):
    root = tmp_path / ".agents/skills"
    source = tmp_path / ".codex/skills"
    active = {}
    for name, files in (("daily", ["references/a.md", "references/b.md"]), ("weekly", ["x.txt"])):
        md = f"---\nname: {name}\ndescription: {name}\n---\n" + "\n".join(
            f"[guide]({f})" for f in files
        )
        for base in (root, source):
            p = base / name
            p.mkdir(parents=True)
            (p / "SKILL.md").write_text(md, encoding="utf8")
            active[p] = base == root
        for f in files:
            guide = source / name / f
            guide.parent.mkdir(exist_ok=True)
            guide.write_text("content " + f, encoding="utf8")
    lib = Library(tmp_path / "store", tmp_path)
    snapshot = Snapshot(active, "")
    return lib, snapshot, root, source


def requests(report):
    return [
        (report.units[c.ids[0]], c.candidates[0], c.primary.missing)
        for c in cases(report)
        if c.batchable
    ]


def preview(lib, snap):
    return prepare(lib, snap, None, "repair_many", requests(scan(lib, snap, None)))


def test_priority_explanation_and_folding_retain_all_source_pairs(batch):
    lib, snap, root, source = batch
    extra = source / "alternate"
    shutil.copytree(source / "daily", extra)
    (extra / "variation.txt").write_text("diff")
    snap.entries[extra] = snap.entries[source / "daily"] = True
    snap.entries[root / "weekly"] = False
    report = scan(lib, snap, None)
    queue = cases(report)
    assert [priority(report, c.primary) for c in queue] == [0, 0, 0, 1, 2]
    assert queue[0].primary.missing.endswith("a.md")
    assert "已启用" in rationale(report, queue[0].primary)
    group = queue[2]
    assert group.primary.rule == "collision" and len(group.issues) == 6 and len(group.ids) == 3
    assert group.matches("alternate") and group.matches("主文件一致")
    assert sum(len(c.issues) for c in queue) == len(report.issues)
    assert [i.primary.identity for i in queue] == [i.primary.identity for i in cases(report)]
    assert "2 份" in queue[0].blocked and not queue[0].batchable
    assert not any(
        priority(r, c.primary) == 0 for r in [scan(lib, Snapshot(), None)] for c in cases(r)
    )


def test_one_commit_per_batch_and_reversible_readback(batch):
    lib, snap, root, source = batch
    plan = preview(lib, snap)
    assert len(plan.goals) == 3 and len(plan.pending[2]) == 2
    assert not lib.history() and not (root / "daily/references").exists()
    assert str(source / "daily/references/b.md") in "\n".join(plan.details)
    proof = receipt(plan, plan.apply(lib, snap, None))
    assert len(lib.history()) == 1
    assert len(proof["verification"]) == 3
    assert all(
        v["result"] == "已修复" and v["expected_sha256"] == v["actual_sha256"]
        for v in proof["verification"]
    )
    assert not any(proof["unexpected"].values())
    assert all(i["rule"] == "exact" for i in proof["issues"])
    lib.restore(lib.history()[0]["id"])
    assert len(requests(scan(lib, snap, None))) == 3
    assert (source / "weekly/x.txt").is_file() and not (root / "weekly/x.txt").exists()


@pytest.mark.parametrize("side", ["target", "source", "ambiguous"])
def test_changes_after_preview_block_entire_batch(batch, side):
    lib, snap, root, source = batch
    plan = preview(lib, snap)
    if side == "ambiguous":
        shutil.copytree(source / "weekly", source / "copy")
    else:
        p = root if side == "target" else source
        (p / "weekly/x.txt").write_text("changed")
    with pytest.raises(LibraryError):
        plan.apply(lib, snap, None)
    assert not (root / "daily/references").exists() and not lib.history()
    if side == "target":
        assert (root / "weekly/x.txt").read_text() == "changed"


def test_rollback_on_second_directory_swap(batch, monkeypatch):
    lib, snap, root, source = batch
    plan = preview(lib, snap)
    rename = Path.rename

    def fail(self, dst):
        if self.name.startswith(".sm-new-") and dst == root / "weekly":
            raise OSError("simulated second swap failure")
        return rename(self, dst)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(OSError, match="simulated"):
        plan.apply(lib, snap, None)
    assert not lib.history() and len(requests(scan(lib, snap, None))) == 3
    assert not list(root.glob(".sm-*"))


def test_verify_does_not_assume_absence_means_fixed(batch):
    lib, snap, root, source = batch
    plan = preview(lib, snap)
    actual = plan.apply(lib, snap, None)
    (root / "weekly/x.txt").write_text("altered")
    assert receipt(plan, actual)["verification"][-1]["result"] == "内容不符"
    (root / "daily/references/b.md").unlink()
    shutil.rmtree(root / "weekly")
    proof = receipt(plan, scan(lib, Snapshot(warning="读取失败"), None))
    assert [v["result"] for v in proof["verification"]] == ["未核实", "仍存在", "未核实"]
    assert proof["warning"] == "读取失败"


def test_refuse_duplicate_script_or_implicit_batch(batch):
    lib, snap, root, source = batch
    original = requests(scan(lib, snap, None))
    with pytest.raises(LibraryError):
        prepare(lib, snap, None, "repair_many", original + [original[0]])
    for base in (root, source):
        with (base / "weekly/SKILL.md").open("a", encoding="utf8") as out:
            out.write("\n[s](scripts/job.py)\nreferences/example.md")
    (source / "weekly/scripts").mkdir()
    (source / "weekly/scripts/job.py").write_text("raise AssertionError")
    report = scan(lib, snap, None)
    script = next(c for c in cases(report) if c.primary.missing == "scripts/job.py")
    assert not script.batchable and "单项预览" in script.blocked
    assert not next(c for c in cases(report) if c.primary.rule == "possible").batchable
    target = report.units[script.ids[0]]
    donor = script.candidates[0]
    for ref in ("scripts/job.py", "../file.md", "undeclared.txt", "SKILL.md"):
        with pytest.raises(LibraryError):
            prepare(lib, snap, None, "repair_many", [(target, donor, ref)])
    assert batch_reason(target, "scripts/notes.md", [donor])
    assert not lib.history()


def test_manifest_bytes_and_real_link_line(batch):
    lib, snap, root, source = batch
    for base in (root, source):
        p = base / "daily/SKILL.md"
        body = p.read_text().replace(
            "[guide](references/a.md)", "references/a.md\n[guide](references/a.md)"
        )
        p.write_bytes(body.encode("utf8" if base == root else "utf-8-sig"))
    report = scan(lib, snap, None)
    item = cases(report)[0]
    assert "第 6 行" in item.primary.evidence and not item.candidates
    assert "逐字节" in item.blocked


def test_batch_dispositions_scoped_and_reversible(batch):
    lib, snap, root, source = batch
    report = scan(lib, snap, None)
    journal = Journal(lib.folder, root)
    signatures = [i.signature for i in report.issues if i.missing]
    journal.ignore_many(signatures, True)
    assert len(cases(report, journal.ignored(), suppressed=True)) == 3
    assert not Journal(lib.folder, root, profile=True).ignored()
    assert not Journal(lib.folder, source).ignored()
    (root / "weekly/edit").write_text("changed")
    assert len(cases(scan(lib, snap, None), journal.ignored(), suppressed=True)) == 2
    journal.ignore_many(signatures, False)
    assert not journal.ignored()


@pytest.fixture
def health_ui(batch, monkeypatch):
    from PySide6.QtCore import QThreadPool

    from skill_manager.desktop.app import Window, application
    from skill_manager.desktop.codex import CodexProbe

    app = application()
    lib, snap, root, source = batch

    def read_back(self, project, rules=None):
        self.ready.emit(Snapshot({**snap.entries, **(rules or {})}, ""))

    monkeypatch.setattr(CodexProbe, "request", read_back)
    window = Window(lib, root.parent.parent, False, project=root.parent.parent)
    window.show()
    assert QThreadPool.globalInstance().waitForDone(10000)
    app.processEvents()
    window.diagnostics()
    app.processEvents()
    yield window, window.tool
    window.close()
    assert QThreadPool.globalInstance().waitForDone(10000)
    app.processEvents()


def test_queue_selection_bounds_and_ignore_preview(health_ui, monkeypatch):
    from skill_manager.desktop.diagnosis import FIXABLE, IGNORED, OVERVIEW, Panel

    w, d = health_ui
    assert len(d.visible) == 5
    text = d.details.toPlainText()
    assert all(x in text for x in ("排序依据", "可能影响", "检查证据", "下一步", "第 5 行"))
    d.select_all.click()
    assert not d.bulk_repair.isEnabled() and len(d.selected()) == 5
    d.tabs[FIXABLE].click()
    assert not d.selected() and len(d.visible) == 3
    d.select_all.click()
    assert len(d.selected()) == 3 and d.bulk_repair.isEnabled()
    d.filter.setText("daily")
    assert len(d.visible) == 2 and not d.selected()
    d.select_all.click()
    monkeypatch.setattr(Panel, "exec", lambda self: 0)
    d.bulk_ignore.click()
    assert len(d.selected()) == 2 and not d.journal.ignored()
    monkeypatch.setattr(Panel, "exec", lambda self: 1)
    d.bulk_ignore.click()
    assert not d.visible and len(d.journal.ignored()) == 2
    d.tabs[IGNORED].click()
    assert not d.repair.isVisible() and not d.bulk_repair.isVisible()
    d.select_all.click()
    d.bulk_ignore.click()
    assert not d.visible and not d.journal.ignored()
    d.tabs[OVERVIEW].click()
    d.level.setCurrentIndex(1)
    assert len(d.visible) == 2
    assert not w.lib.history()


def test_batch_gui_preview_cancel_recheck_export_and_history(
    batch, health_ui, monkeypatch, tmp_path
):
    import json

    from PySide6.QtWidgets import QFileDialog, QPlainTextEdit

    from skill_manager.desktop.diagnosis import CHANGES, FIXABLE, Choice, Panel

    lib, snap, root, source = batch
    w, d = health_ui
    d.tabs[FIXABLE].click()
    d.select_all.click()
    confirmed = False
    previews = []

    def preview_ui(panel):
        chooser = panel.findChild(Choice)
        text = panel.findChild(QPlainTextEdit)
        previews.append(text.toPlainText())
        assert chooser.count() == 4 and "确认补齐 3" in panel.action.text()
        for i in range(1, 4):
            chooser.setCurrentIndex(i)
            assert "content " in text.toPlainText()
        return confirmed

    monkeypatch.setattr(Panel, "exec", preview_ui)
    d.bulk_repair.click()
    assert not lib.history() and len(d.selected()) == 3 and not (root / "weekly/x.txt").exists()
    assert "SHA-256" in previews[0] and str(source / "daily/references/a.md") in previews[0]
    confirmed = True
    d.bulk_repair.click()
    assert w.tool is d and d.mode == CHANGES and d.history.rowCount() == 2
    assert "已修复 3 / 3" in d.verdict.text() and d.repeat.isEnabled()
    assert "新增严重或警告 0" in d.verdict.text() and "已启用" in d.delta.toPlainText()
    assert len(lib.history()) == 1 and w.pending_check is None
    first = d.journal.history()[0][1]
    assert not first["warning"]
    (root / "weekly/x.txt").write_text("modified", encoding="utf8")
    d.repeat.click()
    assert "内容不符" in d.delta.toPlainText() and "已修复 2 / 3" in d.verdict.text()
    assert d.history.rowCount() == 3 and d.journal.history()[1][1] == first
    dest = tmp_path / "record.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(dest), ""))
    d.history_export.click()
    exported = json.loads(dest.read_text(encoding="utf8"))
    assert exported["verification"][-1]["result"] == "内容不符"
    assert exported["verified_against"] and exported["checked_at"]
    d.export_button.click()
    current = json.loads(dest.read_text(encoding="utf8"))
    assert current["cases"] and current["cases"][0]["evidence_ids"]
    d.reject()
    w.result_link.click()
    assert w.tool.mode == CHANGES and w.tool.history.rowCount() == 3
    assert "内容不符" in w.tool.delta.toPlainText() and len(lib.history()) == 1


def test_scope_blocks_repairs_and_keeps_profile_decisions_separate(batch, health_ui, monkeypatch):
    from skill_manager.desktop.diagnosis import FIXABLE, Panel

    lib, snap, root, source = batch
    w, d = health_ui
    d.journal.save_rules({source / "weekly": False}, {})
    d.tabs[FIXABLE].click()
    d.select_all.click()
    d.scope.setCurrentIndex(1)
    assert not d.selected() and not d.repair.isVisible() and not d.tabs[FIXABLE].isVisible()
    assert not d.bulk_repair.isVisible()
    monkeypatch.setattr(Panel, "exec", lambda self: 1)
    d.select_all.click()
    d.repair_selected()
    d.repair_reference()
    assert not lib.history()
    d.bulk_ignore.click()
    assert d.journal.ignored() and not Journal(lib.folder, w.project).ignored()
    d.scope.setCurrentIndex(0)
    assert len(d.visible) == 5 and not d.selected()


def test_pending_host_warning_does_not_claim_project_verified(health_ui, monkeypatch):
    from skill_manager.desktop.codex import CodexProbe
    from skill_manager.desktop.diagnosis import FIXABLE, Panel

    w, d = health_ui
    monkeypatch.setattr(CodexProbe, "request", lambda *_: None)
    monkeypatch.setattr(Panel, "exec", lambda *_: 1)
    d.tabs[FIXABLE].click()
    d.select_all.click()
    d.bulk_repair.click()
    assert "待 Codex 回读" in d.delta.toPlainText()
    assert not d.repeat.isEnabled() and not d.tabs[FIXABLE].isEnabled()
    assert len(d.journal.history()) == 2
    w.runtime_ready(Snapshot(warning="清单回读超时"))
    assert len(d.journal.history()) == 2 and d.repeat.isEnabled()
    assert "已修复 3 / 3" in d.verdict.text() and "清单回读超时" in d.delta.toPlainText()
    assert all(c["state"] == "未核实" for c in d.current["verification"])


def test_compact_view_keeps_selected_evidence_and_group_scope(health_ui, batch, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from skill_manager.desktop.diagnosis import Panel

    w, d = health_ui
    lib, snap, root, source = batch
    snap.entries[source / "daily"] = True
    d.refresh()
    i = next(i for i, item in enumerate(d.visible) if item.rule == "collision")
    d.list.setCurrentCell(i, 1)
    d.select_all.click()
    w.resize(940, 590)
    QApplication.processEvents()
    assert d.pair.count() == 2 and d.list.isColumnHidden(3)
    assert "daily\n" in d.list.item(0, 2).text() and len(d.selected()) == len(d.visible)
    assert d.split.width() <= w.width() - 196 and d.details.height() > 125
    d.pair.setCurrentIndex(1)
    assert d.issue.rule == "variants" and "同名来源存在差异" in d.details.toPlainText()
    monkeypatch.setattr(Panel, "exec", lambda self: 1)
    d.ignore.click()
    assert len(d.journal.ignored()) == 2 and not d.selected()
    assert not any(i.rule == "collision" for i in d.visible)


def test_example_links_are_not_bulk_fixes_and_path_aliases_are_folded(batch):
    lib, snap, root, source = batch
    body = (
        "\n[copy](./x.txt)\n[copy](x.txt#part)\n"
        "Example \x60[not a dependency](example.md)\x60.\n"
        "~~~md\n[another](code.md)\n~~~\n"
    )
    for base in (root, source):
        with (base / "weekly/SKILL.md").open("a", encoding="utf8") as stream:
            stream.write(body)
    report = scan(lib, snap, None)
    assert [
        c.primary.missing for c in cases(report) if c.primary.missing and c.names == "weekly"
    ] == ["x.txt"]
    assert len(requests(report)) == 3


def test_incomplete_inventory_never_proves_difference_or_conflict(batch):
    from skill_manager.library.diagnostics import diagnose

    lib, snap, root, source = batch
    snap.entries[source / "daily"] = True
    units = scan(lib, snap, None).units
    unit = next(u for u in units.values() if u.path == source / "daily")
    unit.digest = ""
    report = diagnose(units)
    assert not any(i.rule == "collision" for i in report.issues)
    assert any(i.rule == "listed-duplicate" for i in report.issues)
    assert not any(c.batchable and c.names == "daily" for c in cases(report))


def test_pair_evidence_order_survives_inventory_reordering(batch):
    from skill_manager.library.diagnostics import diagnose

    lib, snap, root, source = batch
    snap.entries[source / "daily"] = True
    doc = source / "daily/SKILL.md"
    doc.write_text(doc.read_text().replace("name: daily", "name: daily\nversion: '2.3'"))
    units = scan(lib, snap, None).units
    forward, backward = diagnose(units), diagnose(dict(reversed(list(units.items()))))
    pairs = [i for i in forward.issues if len(i.ids) > 1]
    assert pairs and {i.signature for i in pairs} <= {i.signature for i in backward.issues}
    issue = next(i for i in pairs if i.rule == "collision")
    ordered = " / ".join(units[k].version or "未标版本" for k in issue.ids)
    assert ordered in issue.evidence


def test_offline_batch_rechecks_without_duplicating_write_records(batch, monkeypatch):
    from PySide6.QtCore import QThreadPool

    from skill_manager.desktop.app import Window, application
    from skill_manager.desktop.diagnosis import CHANGES, FIXABLE, Panel

    app = application()
    lib, snap, root, source = batch
    w = Window(lib, root.parent.parent, False)
    w.show()
    w.diagnostics()
    d = w.tool
    d.tabs[FIXABLE].click()
    d.select_all.click()
    monkeypatch.setattr(Panel, "exec", lambda self: 1)
    d.bulk_repair.click()
    assert d.mode == CHANGES and "已修复 3 / 3" in d.verdict.text()
    assert "未连接 Codex" in d.delta.toPlainText() and w.pending_check is None
    d.repeat.click()
    assert len(d.journal.history()) == 3 and len(lib.history()) == 1
    w.close()
    assert QThreadPool.globalInstance().waitForDone(10000)
    app.processEvents()
