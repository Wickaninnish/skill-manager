"""Use real widgets and the local team registry, wholly under pytest's temp folder."""

import os
import threading
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from skill_manager.desktop import team_admin, team_dialogs, team_panel
from skill_manager.desktop.app import Window, application
from skill_manager.desktop.team_admin import Credential, MemberEditor
from skill_manager.desktop.team_dialogs import Attestation, Decision, ReleaseDetails, SuiteEditor
from skill_manager.desktop.team_panel import (
    AUDIT,
    CATALOG,
    HISTORY,
    MEMBERS,
    OWN,
    PENDING,
    TeamPanel,
)
from skill_manager.desktop.widgets import Panel
from skill_manager.library.manager import Library
from skill_manager.library.packages import inspect
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.integration import prepare_install
from skill_manager.team.protocol import TeamError, encode_bundle
from skill_manager.team.registry import Registry


def settle():
    for _ in range(5):
        QApplication.processEvents()
        assert QThreadPool.globalInstance().waitForDone(8000)
        QApplication.processEvents()


def click(widget):
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    settle()


def controls(dialog):
    return {
        b.text(): b
        for b in dialog.findChildren(QPushButton)
        if b.window() == dialog and b.isVisible()
    }


class Drive:
    """Exercise real widgets while surfacing exceptions raised inside Qt slots."""

    def __init__(self, monkeypatch):
        self.steps = []
        self.errors = []

        def execute(dialog):
            dialog.show()
            QApplication.processEvents()
            try:
                assert dialog.isVisible() and dialog.width() <= 940 and dialog.height() <= 590
                kind, act = self.steps.pop(0)
                assert isinstance(dialog, kind)
                act(dialog)
            except BaseException as exc:
                self.errors.append(exc)
            finally:
                if dialog.isVisible():
                    dialog.done(0)
            return dialog.result()

        monkeypatch.setattr(Panel, "exec", execute)

    def check(self):
        if self.errors:
            raise self.errors[0]
        assert not self.steps

    def release(self, panel, action, reason=None):
        def comment(d):
            if not d.optional:
                assert not d.action.isEnabled()
            d.comment.setPlainText(reason)
            click(d.action)

        self.steps.append((ReleaseDetails, lambda d: click(controls(d)[action])))
        if reason is not None:
            self.steps.append((Decision, comment))
        click(panel.details_button)
        self.check()

    def attest(self, panel, index, passed, text):
        def enter(d):
            d.case.setCurrentIndex(d.case.findData(index))
            assert d.case.currentData() == index
            assert panel.snapshot["suites"]["report"][index]["value"] in d.task.toPlainText()
            assert not d.action.isEnabled()
            d.outcome.setCurrentIndex(1 if passed else 2)
            assert not d.action.isEnabled()
            d.comment.setPlainText("C:/Users/example/private")
            click(d.action)
            assert d.isVisible() and "绝对路径" in d.count.text()
            d.comment.setPlainText(text)
            assert not d.case.isEnabled()
            click(d.action)

        self.steps.extend([(ReleaseDetails, lambda d: click(d.attest)), (Attestation, enter)])
        click(panel.details_button)
        self.check()


@pytest.fixture
def drive(monkeypatch):
    return Drive(monkeypatch)


class Team:
    def __init__(self, path):
        self.path = path
        self.folder = path / "team"
        self.database = Registry(self.folder)
        self.tokens = {"admin": self.database.create("报表协作组", "负责人")["token"]}
        for role, name in (("publisher", "提交人"), ("reviewer", "核对人"), ("reader", "组员")):
            self.tokens[role] = self.call("admin", "add_member", name=name, role=role)["token"]
        self.windows = []
        self.source = path / "report"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text(
            "---\nname: report\ndescription: 核实报表依据\nversion: 1.0\n---\n# 核实报表\n核对日期。\n",
            encoding="utf8",
        )
        self.raw = pack(self.source)
        self.digest = inspect(self.source).digest

    def call(self, actor, operation, **payload):
        return self.database.call(self.tokens[actor], operation, **payload)

    def submit(self, version="1.0", role="publisher", base=0):
        return self.call(
            role,
            "submit",
            bundle=encode_bundle(self.raw),
            version=version,
            digest=self.digest,
            notes="核对报表批次和统计口径。",
            base=base,
        )["release"]

    def publish(self, version="1.0", base=0):
        r = self.submit(version, base=base)
        return self.call(
            "reviewer",
            "review",
            id=r["id"],
            revision=r["revision"],
            approve=True,
            comment="验收通过",
        )["release"]

    def panel(self, role):
        client = LocalClient(self.folder, self.tokens[role])
        win = Window(Library(self.path / f"desktop-{len(self.windows)}"), self.path, False)
        win.learner.timer.stop()
        win.resize(940, 590)
        win.show()
        self.windows.append(win)
        panel = TeamPanel(win, client, client.call("snapshot"))
        win.show_tool(panel, "团队技能")
        settle()
        return panel


@pytest.fixture
def team(tmp_path):
    application()
    team = Team(tmp_path)
    yield team
    for win in team.windows:
        win.close()
    settle()


def test_published_detail_displays_original_manual_evidence_next_to_latest_reevaluation(team):
    def suite(kind, value):
        team.call(
            "admin",
            "suite",
            slug="report",
            cases=[dict(kind=kind, value=value)],
            revision=team.call("admin", "snapshot")["team"]["revision"],
        )

    suite("manual", "请复核日期")
    draft = team.submit()
    checked = team.call(
        "reviewer",
        "attest",
        id=draft["id"],
        revision=draft["revision"],
        index=0,
        passed=True,
        comment="已按原规则复核日期",
    )["release"]
    old = team.call(
        "reviewer",
        "review",
        id=checked["id"],
        revision=checked["revision"],
        approve=True,
        comment="初次审批通过",
    )["release"]
    suite("contains", "核对日期")
    new = team.publish("2.0", old["id"])
    for version, other in ((old, new), (new, old)):
        row = team.call("admin", "detail", id=version["id"])["release"]
        team.call(
            "admin",
            "promote",
            id=row["id"],
            revision=row["revision"],
            base=other["id"],
            comment="静态复核后切换",
        )
    holder = team.panel("reader")
    data = team.call("reader", "detail", id=old["id"])
    dialog = ReleaseDetails(holder, data)
    try:
        dialog.show()
        click(dialog.tabs["评测结果"])
        original, later = dialog.body.toPlainText().split("最近切版重评")
        assert "批准时评测" in original and "已按原规则复核日期" in original
        assert "初次审批通过" in original and "请复核日期" in original
        assert "静态复核后切换" in later and "核对日期" in later
        assert "已按原规则复核日期" not in later and not dialog.attest.isVisible()
        data["approval"]["report"] = None
        dialog.switch("评测结果")
        assert "未保存批准时的完整评测" in dialog.body.toPlainText()
        data.pop("approval")
        data.pop("reevaluation")
        dialog.switch("评测结果")
        assert "无法区分批准与后续重评" in dialog.body.toPlainText()
    finally:
        dialog.reject()


def test_reader_sees_current_release_and_install_receives_exact_version(team, monkeypatch):
    old = team.publish()
    current = team.publish("2.0", old["id"])
    team.submit("3.0", base=current["id"])
    panel = team.panel("reader")
    assert panel.allowed == {CATALOG} and not panel.submit.isVisible()
    assert [entry["id"] for entry in panel.entries] == [current["id"]]
    assert panel.grid.item(0, 2).text() == "未安装"
    win = panel.window()
    calls = []
    monkeypatch.setattr(win, "team_install", lambda p, r: calls.append(("install", r["id"])))
    monkeypatch.setattr(win, "team_inspect", lambda p, r: calls.append(("inspect", r["id"])))
    panel.query.setText("report")
    click(panel.versions)
    assert panel.mode == HISTORY and len(panel.entries) == 2
    panel.grid.setCurrentCell(1, 0)
    click(panel.preview)
    click(panel.install)
    assert calls == [("inspect", old["id"]), ("install", old["id"])]
    click(panel.back)
    assert panel.query.text() == "report" and panel.selected["id"] == current["id"]
    plan = prepare_install(
        win.lib, win.snapshot, None, panel.snapshot["team"]["id"], old, team.raw, []
    )
    plan.apply(win.lib, win.snapshot, None)
    win.refresh()
    panel.reload()
    settle()
    assert panel.grid.item(0, 2).text() == "版本不同" and "1.0" in panel.details.toPlainText()
    assert panel.install.text() == "切换版本"
    click(panel.versions)
    panel.grid.setCurrentCell(1, 0)
    assert panel.install.text() == "核对安装"
    assert "仅仓库" in panel.details.toPlainText()
    for size in ((1340, 826), (940, 590)):
        win.resize(*size)
        settle()
        assert win.width() == size[0]
        for b in (
            panel.refresh_button,
            panel.disconnect_button,
            panel.install,
            panel.back,
            panel.preview,
        ):
            assert b.isVisible() and win.rect().contains(b.mapTo(win, b.rect().bottomRight()))


def test_approval_rechecks_changed_suite_and_records_reviewer(team, drive):
    before = team.call("admin", "snapshot")
    team.call(
        "reviewer",
        "suite",
        slug="report",
        revision=before["team"]["revision"],
        cases=[dict(kind="file", value="references/missing.md")],
    )
    item = team.submit()
    panel = team.panel("reviewer")
    assert panel.allowed == {CATALOG, PENDING}
    click(panel.tabs[PENDING])
    assert not panel.install.isVisible() and "未通过" in panel.details.toPlainText()

    def review(d):
        assert not controls(d)["批准发布"].isEnabled()
        assert "references/missing.md" in d.body.toPlainText()
        click(d.tabs["文件清单"])
        assert "SKILL.md" in d.files.toPlainText()
        click(controls(d)["评测用例"])

    def edit(d):
        d.grid.cellWidget(0, 0).setCurrentIndex(0)
        d.grid.cellWidget(0, 1).setText("核对日期")
        click(d.add)
        d.grid.cellWidget(1, 1).setText("核对日期")
        click(d.action)
        assert "重复" in d.hint.text() and d.isVisible()
        click(d.grid.cellWidget(1, 2))
        click(d.action)

    drive.steps.extend([(ReleaseDetails, review), (SuiteEditor, edit)])
    panel.grid.setFocus()
    QTest.keyClick(panel.grid, Qt.Key.Key_Return)
    settle()
    drive.check()
    assert panel.selected["checks"] == 0 and not panel.selected["passed"]
    drive.release(panel, "重新评测")
    assert panel.selected["passed"] and panel.selected["checks"] == 4
    drive.release(panel, "批准发布", "核对内容和用例")
    assert (
        panel.mode == CATALOG and panel.selected["id"] == item["id"] and panel.selected["current"]
    )
    assert panel.selected["comment"] == "核对内容和用例" and panel.install.isVisible()
    assert team.call("reader", "snapshot")["releases"][0]["id"] == item["id"]


def test_editing_current_rules_takes_reviewer_to_affected_submission(team, drive):
    published = team.publish()
    pending = team.submit("2.0", base=published["id"])
    panel = team.panel("reviewer")
    assert panel.selected["id"] == published["id"]

    def manual(d):
        assert d.grid.verticalHeader().isVisible()
        click(d.add)
        selector = d.grid.cellWidget(0, 0)
        selector.setCurrentIndex(selector.findData("manual"))
        field = d.grid.cellWidget(0, 1)
        assert "预期" in field.placeholderText()
        field.setText("生成缺失数据的报告，预期注明缺失项。")
        click(d.action)

    drive.steps.extend(
        [
            (ReleaseDetails, lambda d: click(controls(d)["评测用例"])),
            (SuiteEditor, manual),
        ]
    )
    click(panel.details_button)
    drive.check()
    assert panel.mode == PENDING and panel.selected["id"] == pending["id"]
    assert not panel.selected["checks"] and "重新评测" in panel.status.text()
    drive.release(panel, "重新评测")
    assert panel.selected["waiting"] == 1
    assert team.call("reader", "snapshot")["releases"][0]["id"] == published["id"]


def test_no_self_review_withdraw_and_reject_are_distinct(team, drive):
    team.submit(role="admin")
    panel = team.panel("admin")
    click(panel.tabs[PENDING])

    def inspect_own(d):
        assert "批准发布" not in controls(d) and "驳回" not in controls(d)
        assert "其他审批者" in d.body.toPlainText()
        click(controls(d)["撤回提交"])

    drive.steps.extend(
        [(ReleaseDetails, inspect_own), (Decision, lambda d: click(controls(d)["取消"]))]
    )
    click(panel.details_button)
    drive.check()
    assert panel.selected["state"] == "pending"
    drive.release(panel, "撤回提交", "")
    assert panel.selected["state"] == "withdrawn" and not panel.install.isVisible()
    newest = team.submit("2.0")
    panel.reload(focus_id=newest["id"])
    settle()
    assert panel.mode == PENDING and panel.selected["id"] == newest["id"]
    drive.release(panel, "驳回", "请补充完整依据")
    assert panel.selected["state"] == "rejected" and not panel.install.isVisible()
    mine = team.panel("publisher")
    click(mine.tabs[OWN])
    assert mine.selected["comment"] == "请补充完整依据"
    assert not team.call("reader", "snapshot")["releases"]


def test_manual_evidence_stays_on_exact_case_and_blocks_until_all_pass(team, drive, monkeypatch):
    team.call(
        "reviewer",
        "suite",
        slug="report",
        revision=team.call("admin", "snapshot")["team"]["revision"],
        cases=[
            dict(kind="contains", value="核对日期"),
            dict(kind="manual", value="按周汇总，核实结算日"),
            dict(kind="manual", value="故意缺一行，确认有提示"),
        ],
    )
    version = team.submit(role="admin")
    panel = team.panel("reviewer")
    click(panel.tabs[PENDING])
    assert panel.grid.item(0, 2).text() == "2 项待验收"
    assert "未通过" not in panel.details.toPlainText()
    drive.attest(panel, 1, False, "结算日计算有误")
    assert panel.grid.item(0, 2).text() == "1 项未通过，1 项待验收"
    assert panel.selected["waiting"] == 1 and not panel.selected["passed"]
    author = team.panel("admin")
    click(author.tabs[PENDING])

    def check_record(d):
        assert not d.attest.isVisible() and "批准发布" not in controls(d)
        assert "结算日计算有误" in d.body.toPlainText() and "核对人" in d.body.toPlainText()
        assert "待验收" in d.body.toPlainText()

    drive.steps.append((ReleaseDetails, check_record))
    click(author.details_button)
    drive.check()
    drive.attest(panel, 2, True, "缺行时显示提醒")
    assert panel.grid.item(0, 2).text() == "1 项未通过"
    drive.attest(panel, 1, True, "按约定的结算日重新核实后相符")
    assert panel.selected["passed"]
    evidence = team.call("admin", "detail", id=version["id"])["attestations"]
    assert [(e["index"], e["passed"]) for e in evidence] == [(1, True), (2, True)]
    assert evidence[0]["comment"] == "按约定的结算日重新核实后相符"

    prompts = []
    monkeypatch.setattr(team_dialogs, "confirm", lambda *a: prompts.append(a) or False)
    drive.release(panel, "重新评测")
    assert len(prompts) == 1 and "人工验收" in prompts[0][1] and panel.selected["passed"]
    monkeypatch.setattr(team_dialogs, "confirm", lambda *a: True)
    drive.release(panel, "重新评测")
    assert panel.selected["waiting"] == 2 and not panel.selected["passed"]
    assert not team.call("admin", "detail", id=version["id"])["attestations"]
    drive.attest(panel, 1, True, "日期符合预期")
    drive.attest(panel, 2, True, "缺行会提示")
    drive.release(panel, "批准发布", "人工核验和基础检查均已通过")
    assert panel.selected["current"] and panel.install.isVisible()


def test_history_promotion_retirement_preserve_approval_and_readback(team, drive):
    old = team.publish()
    new = team.publish("2.0", old["id"])
    panel = team.panel("admin")
    click(panel.versions)
    panel.grid.setCurrentCell(1, 0)
    assert panel.selected["id"] == old["id"]
    drive.release(panel, "设为当前版", "保留初版流程")
    assert panel.mode == CATALOG and panel.selected["id"] == old["id"]
    assert (
        panel.selected["comment"] == "验收通过"
        and panel.selected["change_comment"] == "保留初版流程"
    )
    drive.release(panel, "下架版本", "旧流程已停用")
    assert (
        panel.mode == HISTORY
        and panel.selected["state"] == "retired"
        and not panel.install.isVisible()
    )

    def record(d):
        click(d.tabs["处理记录"])
        text = d.body.toPlainText()
        assert "旧流程已停用" in text and "保留初版流程" in text and "验收通过" in text
        assert "设为当前版" not in controls(d)

    drive.steps.append((ReleaseDetails, record))
    click(panel.details_button)
    drive.check()
    panel.grid.setCurrentCell(0, 0)
    assert panel.selected["id"] == new["id"]
    drive.release(panel, "设为当前版", "启用第二版")
    assert panel.selected["id"] == new["id"] and panel.selected["current"]
    reader = team.panel("reader")
    click(reader.versions)
    reader.grid.setCurrentCell(1, 0)
    assert reader.selected["state"] == "retired" and not reader.preview.isVisible()
    assert not reader.install.isVisible()


def test_member_activation_role_token_and_self_rotation(team, drive, monkeypatch):
    panel = team.panel("admin")
    click(panel.tabs[MEMBERS])
    tokens = []
    confirmations = []
    monkeypatch.setattr(team_admin, "confirm", lambda *a: confirmations.append(a) or False)

    def save_token(d):
        assert d.value.text() and d.value.text() not in d.value.displayText()
        tokens.append(d.value.text())
        click(d.reveal)
        assert d.value.displayText() == tokens[-1]
        click(d.reveal)
        QTest.keyClick(d, Qt.Key.Key_Escape)
        assert d.isVisible() and confirmations
        click(d.done_button)
        assert not d.value.text()

    def add(d):
        assert not d.action.isEnabled() and d.role.currentData() == "reader"
        d.name.setText("新成员" * 22)
        assert not d.action.isEnabled()
        d.name.setText("新成员")
        click(d.action)

    drive.steps.extend([(MemberEditor, add), (Credential, save_token)])
    click(panel.add)
    drive.check()
    newcomer = panel.selected
    assert newcomer["name"] == "新成员" and newcomer["has_token"]
    assert team.database.call(tokens[-1], "snapshot")["me"]["role"] == "reader"

    def change_role(d):
        assert d.name.isReadOnly() and not d.action.isEnabled()
        d.role.setCurrentIndex(d.role.findData("publisher"))
        click(d.action)

    def toggle(d):
        d.active.setChecked(not d.active.isChecked())
        assert "令牌" in d.hint.text()
        click(d.action)

    drive.steps.append((MemberEditor, change_role))
    click(panel.edit)
    drive.check()
    assert team.database.call(tokens[-1], "snapshot")["me"]["role"] == "publisher"
    drive.steps.append((MemberEditor, toggle))
    click(panel.edit)
    drive.check()
    assert not panel.selected["active"] and not panel.rotate.isVisible()
    with pytest.raises(TeamError):
        team.database.call(tokens[-1], "snapshot")
    drive.steps.append((MemberEditor, toggle))
    click(panel.edit)
    drive.check()
    assert (
        panel.selected["active"]
        and not panel.selected["has_token"]
        and panel.rotate.text() == "生成令牌"
    )
    drive.steps.append((Credential, save_token))
    click(panel.rotate)
    drive.check()
    assert team.database.call(tokens[-1], "snapshot")["me"]["id"] == newcomer["id"]
    assert all(token not in str(panel.snapshot) for token in tokens)

    panel.query.setText("负责人")
    assert panel.selected["id"] == panel.me["id"] and not panel.edit.isVisible()
    disconnected = []
    panel.disconnect_requested.connect(lambda: disconnected.append(True))
    monkeypatch.setattr(team_panel, "confirm", lambda *a: False)
    click(panel.rotate)
    assert not disconnected and team.call("admin", "snapshot")["me"] == panel.me
    monkeypatch.setattr(team_panel, "confirm", lambda *a: True)
    drive.steps.append((Credential, save_token))
    click(panel.rotate)
    drive.check()
    assert disconnected == [True]
    with pytest.raises(TeamError):
        team.call("admin", "snapshot")
    assert team.database.call(tokens[-1], "snapshot")["me"]["role"] == "admin"


def test_history_audit_and_keyboard_filter_load_older_rows(team):
    active = team.publish()
    for i in range(51):
        r = team.submit(f"候选{i:02d}", base=active["id"])
        team.call("publisher", "withdraw", id=r["id"], revision=r["revision"], comment="")
    panel = team.panel("admin")
    click(panel.versions)
    assert len(panel.entries) == 50 and panel.more.isVisible()
    assert (
        panel.selected is None
        and not panel.install.isVisible()
        and not panel.details_button.isVisible()
    )
    assert "更早记录" in panel.details.toPlainText()
    click(panel.more)
    assert panel.selected["id"] == active["id"] and panel.install.isVisible()
    click(panel.back)
    click(panel.versions)
    QTest.keyClick(panel.grid, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert panel.query.hasFocus()
    panel.query.setText("候选00")
    assert not panel.entries and panel.empty.isVisible() and panel.more.isVisible()
    click(panel.more)
    assert len(panel.entries) == 1 and panel.selected["version"] == "候选00"
    panel.query.clear()
    assert len({r["id"] for r in panel.entries}) == 52 and not panel.more.isVisible()
    click(panel.tabs[AUDIT])
    assert len(panel.entries) == 50 and panel.more.isVisible()
    while panel.more.isVisible():
        click(panel.more)
    assert len({r["id"] for r in panel.entries}) == len(panel.entries) == 108
    panel.query.setText("创建团队")
    assert len(panel.entries) == 1 and panel.selected["action"] == "create"
    assert not panel.install.isVisible() and not panel.details_button.isVisible()


def test_stale_decision_and_revoked_permission_require_refresh(team, drive):
    selected = team.submit()
    panel = team.panel("reviewer")
    click(panel.tabs[PENDING])

    def change_and_approve(d):
        team.call(
            "publisher", "withdraw", id=selected["id"], revision=selected["revision"], comment=""
        )
        d.comment.setPlainText("应因撤回而无法通过")
        click(d.action)

    drive.steps.extend(
        [(ReleaseDetails, lambda d: click(controls(d)["批准发布"])), (Decision, change_and_approve)]
    )
    click(panel.details_button)
    drive.check()
    assert panel.stale and not panel.content.isEnabled() and panel.refresh_button.isEnabled()
    assert "刷新" in panel.status.text() and not team.call("reader", "snapshot")["releases"]
    team.submit("2.0")
    panel.window().activateWindow()
    panel.refresh_button.setFocus()
    settle()
    QTest.keyClick(panel.refresh_button, Qt.Key.Key_F5)
    settle()
    assert panel.content.isEnabled() and panel.selected["version"] == "2.0"
    account = panel.me
    team.call(
        "admin",
        "member",
        id=account["id"],
        revision=account["revision"],
        role="reader",
        active=True,
    )
    click(panel.details_button)
    assert panel.stale and not panel.entries and not panel.details.toPlainText()
    click(panel.refresh_button)
    assert not panel.stale and panel.allowed == {CATALOG} and panel.mode == CATALOG
    assert not panel.tabs[PENDING].isVisible() and not panel.entries
    account = panel.me
    team.call(
        "admin",
        "member",
        id=account["id"],
        revision=account["revision"],
        role="reader",
        active=False,
    )
    click(panel.refresh_button)
    assert not panel.content.isEnabled() and panel.disconnect_button.isEnabled()


def test_writes_are_serial_and_late_reads_cannot_reopen_a_closed_panel(team):
    panel = team.panel("admin")
    release = threading.Event()
    running = threading.Event()
    ui = threading.get_ident()
    events = []
    answer = panel.snapshot

    def deferred(op, **fields):
        assert threading.get_ident() != ui
        running.set()
        if not release.wait(5):
            raise TimeoutError
        return answer

    panel.client = SimpleNamespace(call=deferred)
    try:
        panel.request("member", {}, lambda _: events.append("updated"), writing=True)
        assert running.wait(3) and panel.busy and panel.writing and not panel.window().leave_tool()
        assert panel.window().tool is panel and not panel.disconnect_button.isEnabled()
        panel.request("member", {}, lambda _: events.append("duplicate"), writing=True)
    finally:
        release.set()
        settle()
    assert events == ["updated"] and not panel.busy
    running.clear()
    release.clear()
    try:
        panel.request("detail", {}, lambda _: events.append("late"))
        assert running.wait(3) and panel.busy and not panel.writing
        assert panel.window().leave_tool()
    finally:
        release.set()
        settle()
    assert events == ["updated"]
