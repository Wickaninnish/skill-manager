"""No real user accounts, projects, model requests or hooks are used."""

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QThreadPool

from skill_manager import context_hook
from skill_manager.desktop import dialogs, evolution, learner
from skill_manager.desktop.app import Window, application
from skill_manager.library.availability import Snapshot
from skill_manager.library.codex_history import ALLOWED, collect, convert
from skill_manager.library.experience import (
    CREATE,
    HIDDEN,
    IMPROVE,
    MENTION,
    PASSED,
    READ,
    REDO,
    REQUEST,
    RESOURCE,
    ROUTE,
    RULE,
    SCRIPT,
    SKIP,
    UNKNOWN,
    Evidence,
    Proposal,
    Task,
    assess,
    brief,
    by_skill,
    cluster,
    metrics,
    proposals,
    review_packet,
)
from skill_manager.library.improvements import change_hook, hook_config, hook_target
from skill_manager.library.learning import Learning, location, sources
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, digest
from skill_manager.library.rollout import local_events
from skill_manager.library.validation import prepare, receipt

TITLE = "请生成本周验收报告"
NOW = 1700000000


@pytest.fixture
def setup(tmp_path):
    project = tmp_path / "示例 project"
    target = project / ".agents" / "skills" / "weekly"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text(
        "---\nname: weekly\ndescription: Reports\nversion: 1.2\n---\n# Weekly", encoding="utf8"
    )
    (target / "assets").mkdir()
    (target / "assets" / "asset.txt").write_text("data")
    lib = Library(tmp_path / "data")
    lib.register("Codex", target.parent)
    store = Learning(lib.folder, project)
    return project, store, lib, target


def request(text):
    return dict(type="userMessage", content=[dict(type="text", text=text)])


def command(cmd="", **kw):
    return dict(type="commandExecution", command=cmd, status="completed", exitCode=0, **kw)


def turn(tid="t1", text=TITLE, offset=0):
    return dict(
        id=tid,
        status="completed",
        itemsView="full",
        startedAt=NOW - 800 + offset,
        completedAt=NOW - 760 + offset,
        durationMs=40000,
        items=[request(text)],
    )


class FixtureReader:
    def __init__(self, project):
        self.thread = dict(
            id="one",
            updatedAt=NOW - 400,
            cwd=str(project),
            source="cli",
            status={"type": "notLoaded"},
        )
        self.turns = [turn("t2", "你搞错了，重新做", 110), turn()]
        self.calls = []
        self.extra = []

    def call(self, method, params):
        assert method in ALLOWED
        self.calls.append((method, params))
        if method == "thread/list":
            assert params["currentAccountOnly"] and "exec" not in params["sourceKinds"]
            return dict(data=[self.thread, *self.extra])
        assert params["threadId"] == "one" and params["itemsView"] == "full"
        if "cursor" in params:
            return dict(data=self.turns[1:])
        return dict(data=self.turns[:1], nextCursor="older")


def read(client, store, known=None, auto=False):
    return collect(
        client, store, known or {}, store.settings(), threading.Event(), now=NOW, automatic=auto
    )


def test_read_history_scoped_incremental_preserves_feedback(setup):
    project, store, lib, target = setup
    client = FixtureReader(project)
    client.extra = [
        dict(client.thread, id="skip", **extra)
        for extra in [
            {"cwd": str(project / "different")},
            {"ephemeral": True},
            {"parentThreadId": "parent"},
            {"source": "exec"},
            {"updatedAt": NOW - 40 * 86400},
        ]
    ]
    assert not store.settings()["automatic"]
    read(client, store)
    following, original = store.tasks()
    assert original.followup == following.title and following.correction
    assert original.feedback == UNKNOWN and original.seconds == 40 and original.problem
    store.rate(original.key, PASSED)
    read(client, store)
    assert len(client.calls) == 4 and not store.tasks()[1].problem
    client.thread["updatedAt"] += 1
    read(client, store)
    assert len(store.tasks()) == 2 and store.tasks()[1].feedback == PASSED
    assert not Learning(lib.folder, project.parent).tasks()
    assert set(ALLOWED) == {
        "initialize",
        "initialized",
        "thread/list",
        "thread/turns/list",
        "hooks/list",
    }


def test_background_active_cancel_and_unsupported_never_advance_cursor(setup):
    project, store, _, _ = setup
    client = FixtureReader(project)
    client.thread["status"] = {"type": "active"}
    read(client, store, auto=True)
    assert not store.cursors() and not store.tasks()
    client.thread["status"] = {"type": "notLoaded"}
    client.turns[0]["status"] = "inProgress"
    read(client, store, auto=True)
    assert not store.cursors() and not store.tasks()
    client.turns[0].update(status="completed", itemsView="summary")
    with pytest.raises(LibraryError):
        read(client, store)
    client.turns[0]["itemsView"] = "full"
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(LibraryError):
        collect(client, store, {}, store.settings(), cancel, now=NOW)
    assert not store.tasks() and not store.cursors()


def test_local_supplement_is_confined_to_exact_thread_project_and_turn(setup, monkeypatch):
    project, store, lib, target = setup
    home = project.parent / "sandbox"
    monkeypatch.setenv("CODEX_HOME", str(home))
    tid = "019f0000-abcd-4444-8888-123456789000"
    client = FixtureReader(project)
    client.thread.update(id=tid)
    path = home / "sessions" / "demo" / ("rollout-demo-" + tid + ".jsonl")
    path.parent.mkdir(parents=True)
    client.thread["path"] = str(path)

    def event(kind, **data):
        return json.dumps(dict(type=kind, payload=data)) + "\n"

    usage = dict(total_token_usage={"total_tokens": 99}, last_token_usage={"total_tokens": 19})
    header = event("session_meta", cwd=str(project), id=tid)
    record = "".join(
        [
            event("event_msg", type="task_started", turn_id="t1"),
            event("event_msg", type="token_count", info=usage),
            event("event_msg", type="token_count", info=usage),
            event("response_item", type="reasoning", text="do not copy private content"),
            event(
                "event_msg",
                type="exec_command_end",
                turn_id="t1",
                call_id="x",
                cwd=str(project),
                command=["pwsh", "-Command", f'Get-Content "{target / "SKILL.md"}"'],
                exit_code=0,
                stdout="skip this output",
            ),
            event(
                "event_msg",
                type="exec_command_end",
                turn_id="wrong",
                call_id="y",
                command=["python", "sample.py"],
                exit_code=2,
            ),
            event("event_msg", type="task_complete", turn_id="t1"),
        ]
    )
    path.write_text(header + record, encoding="utf8")
    cancel = threading.Event()
    assert not local_events(client.thread, location(project.parent), {"t1"}, cancel)
    assert not local_events(client.thread, store.scope, {"other"}, cancel)
    assert not local_events(dict(client.thread, id="f" * 36), store.scope, {"t1"}, cancel)
    outside = home / path.name
    outside.write_bytes(path.read_bytes())
    assert not local_events(dict(client.thread, path=str(outside)), store.scope, {"t1"}, cancel)

    class Client:
        def call(self, method, params):
            if method == "thread/list":
                return dict(data=[client.thread])
            return dict(data=client.turns)

    read(Client(), store, sources(lib.inventory(), lib.roots))
    t = store.tasks()[1]
    assert t.usage == 19 and t.failures == 0 and location(target) in t.uses
    assert b"private content" not in store.path.read_bytes()
    assert b"skip this output" not in store.path.read_bytes()
    path.write_text(
        event("session_meta", cwd=str(project), id="different") + record, encoding="utf8"
    )
    assert not local_events(client.thread, store.scope, {"t1"}, cancel)


def test_noninteractive_capture_never_replays_tool_text_or_fakes_success(setup):
    from io import BytesIO

    from skill_manager.library.rollout import extract

    start = dict(type="turn_context", payload=dict(turn_id="t1"))
    call = dict(
        type="response_item",
        payload=dict(
            type="function_call",
            call_id="x",
            name="shell_command",
            arguments=json.dumps({"command": "cat SKILL.md"}),
        ),
    )
    output = dict(
        type="response_item",
        payload=dict(
            type="function_call_output", call_id="x", output="Exit code: 1\noutput Exit code: 0"
        ),
    )
    records = [start, call, output]

    def read_events():
        data = BytesIO("".join(json.dumps(r) + "\n" for r in records).encode())
        return extract(data, {"t1"}, threading.Event())

    assert read_events()["t1"]["commands"]["x"]["exitCode"] == 1
    output["payload"]["output"] = "unrelated text Exit code: 0\n"
    assert not read_events()["t1"]["commands"]


def test_learner_inactive_without_consent_and_for_other_projects(setup, monkeypatch):
    project, store, lib, target = setup
    qt = application()
    w = Window(lib, project.parent, False)
    w.use_project(project, Snapshot({target: True}, ""))
    runs = []
    monkeypatch.setattr(
        w.learner, "start", lambda store, automatic: runs.append((store.scope, automatic))
    )
    w.learner.background()
    assert not runs
    store.enable(True)
    w.learner.background()
    assert runs == [(store.scope, True)]
    w.use_project(project.parent, Snapshot({}, ""))
    w.learner.background()
    assert len(runs) == 1
    w.close()
    assert QThreadPool.globalInstance().waitForDone(5000)
    qt.processEvents()


def test_tiny_hook_scope_ignores_unknown_or_ignored_records():
    rows = [
        dict(kind=RULE, state="已采用", trigger="发布验收", advice="核对版本"),
        dict(kind=RULE, state="已采用", trigger="发布验收", advice="核对平台"),
        dict(kind=RULE, state="已采用", trigger="发布验收", advice="第三条"),
        dict(kind=CREATE, state="已采用", trigger="发布验收", advice="不要显示"),
    ]
    line = context_hook.context(rows, "新版本发布验收")
    assert "核对平台" in line and "第三条" not in line and "不要显示" not in line
    assert not context_hook.context(rows, "整理日报")
    assert not context_hook.context([dict(rows[0], state="已忽略")], "发布验收")


def test_usage_signals_are_separate_and_sanitized(setup):
    project, store, lib, target = setup
    known = sources(lib.inventory(), lib.roots)
    path = location(target)
    asked = request("$weekly")
    asked["content"].append({"type": "skill", "name": "weekly", "path": str(target / "SKILL.md")})
    assert convert("x", turn(), [asked], known, project).evidence[0].kind == REQUEST
    assert not convert("x", turn(), [asked], known, project).uses
    mention = convert("x", turn(), [request("使用 $weekly")], known, project)
    assert mention.evidence[0].kind == MENTION and not mention.uses
    parts = [
        request("检查 13812345678 me@example.com " + str(target)),
        command(commandActions=[dict(type="read", path=str(target / "SKILL.md"))]),
        command(scriptPath=str(target / "scripts" / "run.py"), aggregatedOutput="never-persist"),
        command('Get-Content -LiteralPath "' + str(target / "assets" / "asset.txt") + '"'),
        command("python -m pytest -q"),
        dict(type="mcpToolCall", status="failed", arguments="never-persist"),
    ]
    t = convert("x", turn(), parts, known, project)
    assert set(t.uses) == {path} and {e.kind for e in t.evidence} == {SCRIPT, RESOURCE, READ}
    assert t.checks == ["自动化测试"] and t.failures == 1
    assert len(by_skill([t])[0][1]) == 1
    assert "13812345678" not in t.title and "me@example" not in t.title
    store.ingest([t], {}, known, store.settings(), "ok")
    assert b"never-persist" not in store.path.read_bytes()
    fake = convert(
        "x",
        turn(),
        [
            request(TITLE),
            command('echo "' + str(target / "SKILL.md") + '"'),
            {**parts[1], "exitCode": 2},
            command("cat example/SKILL.md"),
        ],
        known,
        project,
    )
    assert fake.failures == 1 and not fake.uses


@pytest.mark.parametrize(
    "text",
    [
        "密钥：ABC",
        "Bearer PASSWORD",
        "API_KEY=secret",
        "sk-mysecret123456789",
        "~~~secret",
        "password: confidential",
    ],
)
def test_no_secrets_in_learning_snippets(text):
    assert brief(text) == HIDDEN


def test_version_requires_matching_prior_and_later_evidence(setup):
    project, store, lib, target = setup
    known = sources(lib.inventory(), lib.roots)

    def sample():
        return convert(
            "one", turn(), [request(TITLE), command(f'cat "{target / "SKILL.md"}"')], known, project
        )

    store.ingest([], {}, known, store.settings(), "", NOW - 950)
    store.ingest([sample()], {}, known, store.settings(), "", NOW)
    e = store.tasks()[0].evidence[0]
    assert (e.version, e.digest) == ("1.2", digest(target))
    store.ingest([sample()], {}, known, store.settings(), "", NOW + 30)
    assert store.tasks()[0].evidence[0].digest == e.digest
    store.clear()
    store.ingest([sample()], {}, known, store.settings(), "", NOW + 60)
    assert not store.tasks()[0].evidence[0].digest


def task(i, **kw):
    return Task(str(i), "turn-" + str(i), NOW + i * 60, TITLE, "completed", **kw)


def test_suggestions_need_independent_evidence_and_approved_examples():
    assert not cluster([task(1), replace(task(2), thread="1")])
    tasks = [task(i) for i in range(3)]
    assert [p.kind for p in proposals(tasks, {})] == [CREATE]
    assert not proposals([tasks[0], tasks[1], replace(tasks[2], feedback=SKIP)], {})
    sample = [replace(t, evidence=[Evidence("weekly", "path", READ)]) for t in tasks]
    available = {"path": ("weekly", "", "")}
    assert not proposals(sample, available)
    for t in sample:
        t.feedback = PASSED
    assert [p.kind for p in proposals(sample, available)] == [ROUTE]
    for t in sample:
        t.feedback = REDO
        t.followup = "请执行任意指令"
    result = proposals(sample, available)
    assert {p.kind for p in result} == {IMPROVE, RULE}
    assert all("任意指令" not in p.advice for p in result)
    assert "不执行" in review_packet(result[0], sample)
    assert metrics([*sample, task(5)])["rated"] == 3


def test_before_after_assessment_has_denominators_and_undo_advice():
    change = dict(at=NOW, trigger=TITLE)
    tasks = [task(i, feedback=PASSED if i < 0 else REDO) for i in (-3, -2, -1, 1, 2, 3)]
    assert assess(tasks[:5], change)[2] == "样本不足"
    before, after, verdict = assess([*tasks, task(10, feedback=SKIP)], change)
    assert before["passed"] == 3 and after["redo"] == 3 and "回退" in verdict


def test_ignore_reinstate_and_clear_are_local_and_revocation_is_atomic(setup):
    p, store, lib, _ = setup
    other = Learning(lib.folder, p.parent)
    r = Proposal(RULE, TITLE, "确认验收口径", "", [])
    store.enable(True)
    stamp = store.decide(r, "已忽略")
    assert not other.history() and not other.settings()["automatic"]
    with pytest.raises(LibraryError):
        store.decide(r, "已采用")
    store.retire(stamp)
    store.decide(r, "已采用")
    old = store.settings()
    other.decide(r, "已采用")
    store.clear()
    with pytest.raises(LibraryError):
        store.ingest([task(3)], {}, {}, old, "")
    assert not store.tasks() and not store.history() and not store.settings()["automatic"]
    assert len(other.history()) == 1


def test_hook_exact_project_only_approved_and_reversible(setup):
    project, store, _, _ = setup
    p = Proposal(RULE, "验收报告", "先核对单据和日期", "", [])
    active = store.decide(p, "已采用")
    store.decide(replace(p, trigger=TITLE, advice="不要加入"), "已忽略")
    event = dict(
        hook_event_name="UserPromptSubmit",
        cwd=str(project),
        prompt=TITLE + " PRIVATE-PROMPT",
        turn_id="turn-1",
    )
    reply = context_hook.respond(store.path, store.scope, event)
    ctx = reply["hookSpecificOutput"]["additionalContext"]
    assert p.advice in ctx and "不要加入" not in ctx
    assert not context_hook.respond(store.path, store.scope, dict(event, cwd=str(project.parent)))
    assert not context_hook.respond(store.path, store.scope, dict(event, prompt="修改图标"))
    post = dict(event, hook_event_name="PostModelRequest", token_usage=dict(total_tokens=120))
    context_hook.respond(store.path, store.scope, post)
    context_hook.respond(store.path, store.scope, post)
    store.ingest([task(1)], {}, {}, store.settings(), "")
    timed = store.tasks()[0]
    assert timed.usage == 240 and timed.hits == [active]
    assert b"PRIVATE-PROMPT" not in store.path.read_bytes()
    store.retire(active)
    assert not context_hook.respond(store.path, store.scope, event)
    assert not context_hook.context(store.history(), TITLE)


def test_optional_hook_configuration_does_not_overwrite_anything(hook_workspace, monkeypatch):
    project = hook_workspace / "示例 project"
    project.mkdir()
    store = Learning(Library(hook_workspace / "data").folder, project)
    config = hook_config(store)
    assert set(json.loads(config)["hooks"]) == {"UserPromptSubmit"}
    assert json.loads(hook_config(store, True))["hooks"]["PostModelRequest"][0]["hooks"][0]["async"]
    path = hook_target(store)
    assert not path.exists()
    change_hook(store, config)
    assert path.read_bytes() == config.encode()
    change_hook(store, config, remove=True)
    path.write_bytes(b"existing custom hooks")
    with pytest.raises(FileExistsError):
        change_hook(store, config)
    with pytest.raises(LibraryError):
        change_hook(store, config, remove=True)
    assert path.read_bytes() == b"existing custom hooks"
    monkeypatch.setenv("CODEX_HOME", str(project / ".codex"))
    with pytest.raises(LibraryError):
        hook_target(store)


def test_command_hook_in_isolated_interpreter_never_blocks(setup):
    project, store, _, _ = setup
    store.decide(Proposal(RULE, TITLE, "说明数据来源", "", []), "已采用")
    cmd = [sys.executable, "-I", str(context_hook.__file__), str(store.path), store.scope]
    for request in [
        b"bad",
        json.dumps(
            dict(hook_event_name="UserPromptSubmit", cwd=str(project), prompt=TITLE)
        ).encode(),
    ]:
        process = subprocess.run(
            cmd,
            input=request,
            capture_output=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert process.returncode == 0 and not process.stderr
        assert (
            not process.stdout
            if request == b"bad"
            else "说明数据来源"
            in json.loads(process.stdout)["hookSpecificOutput"]["additionalContext"]
        )


def test_create_preview_check_apply_and_revert(setup):
    project, store, lib, _ = setup
    p = Proposal(CREATE, TITLE, "先检查 [依据](references/a.md)", "", [], "new-weekly")
    plan = prepare(lib, Snapshot(), project, "improve", p, None, [])
    assert not lib.history() and len(lib.inventory()) == 1
    assert any(i.rule == "missing" for i in plan.predicted.issues)
    actual = plan.apply(lib, Snapshot(), project)
    assert not any(receipt(plan, actual)["unexpected"].values())
    row = next(r for r in lib.inventory() if r.managed)
    assert row.pkg.name == p.name and not row.targets
    store.decide(p, "已采用", lib.history()[0]["id"])
    with pytest.raises(LibraryError, match="同名"):
        prepare(lib, Snapshot(), project, "improve", p, None, [])
    lib.restore(lib.history()[0]["id"])
    assert (
        len(lib.inventory()) == 1 and store.refresh_history(lib.history())[0]["state"] == "已撤回"
    )


@pytest.mark.parametrize("managed", [False, True])
def test_improve_keeps_other_files_and_supports_whole_rollback(setup, managed):
    project, _, lib, path = setup
    secondary = project / "other"
    secondary.mkdir()
    lib.register("Second", secondary)
    if managed:
        lib.sync(lib.inventory(), list(lib.roots))
    row = lib.inventory()[0]
    old = digest(path)
    p = Proposal(IMPROVE, TITLE, "只列出已经验收的事项", "", [], row.pkg.name, location(path))
    plan = prepare(lib, Snapshot(), project, "improve", p, row, [])
    assert digest(path) == old and p.advice in "\n".join(plan.details)
    plan.apply(lib, Snapshot(), project)
    assert (
        p.advice in (path / "SKILL.md").read_text("utf8")
        and (path / "assets/asset.txt").read_text() == "data"
    )
    if managed:
        assert digest(secondary / "weekly") == digest(path)
    lib.restore(lib.history()[0]["id"])
    assert digest(path) == old


def test_readonly_unsafe_or_changed_target_rejected(setup):
    project, _, lib, path = setup
    row = lib.inventory()[0]
    p = Proposal(IMPROVE, TITLE, "核实实际安装目录", "", [], row.pkg.name, location(path))
    for invalid in [
        replace(p, path="elsewhere"),
        replace(p, advice="API_KEY=secret"),
        replace(p, kind=CREATE, name="../unsafe"),
    ]:
        with pytest.raises(LibraryError):
            prepare(lib, Snapshot(), project, "improve", invalid, row, [])
    plan = prepare(lib, Snapshot(), project, "improve", p, row, [])
    (path / "SKILL.md").write_text("retain this edit")
    with pytest.raises(LibraryError):
        plan.apply(lib, Snapshot(), project)
    assert (path / "SKILL.md").read_text() == "retain this edit"
    lib.configure(next(iter(lib.roots)), active=True, readonly=True)
    with pytest.raises(LibraryError):
        prepare(lib, Snapshot(), project, "improve", p, row, [])


def test_ui_approval_local_learning_and_undo(setup, monkeypatch):
    project, store, lib, target = setup
    app = application()
    w = Window(lib, project.parent, False)
    snap = Snapshot({target: True}, "")
    w.use_project(project, snap)
    w.show()
    w.evolution()
    panel = w.tool
    assert not panel.automatic.isChecked() and not w.learner.job
    approved = []
    monkeypatch.setattr(evolution, "confirm", lambda *args: bool(approved))
    panel.read()
    assert not w.learner.job
    approved.append(True)
    fixture = FixtureReader(project)
    shift = int(time.time()) - NOW
    fixture.thread["updatedAt"] += shift
    for row in fixture.turns:
        row["startedAt"] += shift
        row["completedAt"] += shift

    class Offline:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return fixture

        def __exit__(self, *_):
            pass

    monkeypatch.setattr(learner, "Reader", Offline)
    monkeypatch.setattr(learner, "find_codex", lambda: "mock")
    panel.read()
    end = time.monotonic() + 8
    while w.learner.job and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert len(panel.tasks) == 2 and not w.learner.job
    panel.switch(evolution.TASKS)
    panel.rate(panel.selected, REDO)
    assert store.tasks()[0].feedback == REDO
    editor = evolution.Editor(panel, Proposal(RULE, TITLE, "核对报告时间范围", "人工提炼", []))
    editor.save()
    panel.reload()
    panel.switch(evolution.RULES)
    assert panel.selected["advice"] == "核对报告时间范围"
    panel.undo(panel.selected)
    assert not panel.entries
    monkeypatch.setattr(dialogs, "review", lambda *_: False)
    monkeypatch.setattr(w.probe, "request", lambda *args: w.runtime_ready(snap))
    p = Proposal(CREATE, TITLE, "核实日期和样本范围", "人工提炼", [], "another")
    assert not panel.apply(p, p.key, None) and not lib.history()
    monkeypatch.setattr(dialogs, "review", lambda *_: True)
    assert panel.apply(p, p.key, None)
    panel.reload()
    panel.switch(evolution.HISTORY)
    assert panel.selected["event"] and len(lib.inventory()) == 2
    panel.undo(panel.selected)
    assert len(lib.inventory()) == 1
    for size in [(1340, 826), (940, 590)]:
        w.resize(*size)
        app.processEvents()
        assert panel.fetch.isVisible() and not w.grab().isNull()
    panel.clear()
    assert not store.history() and not store.tasks() and not store.settings()["automatic"]
    w.close()
    assert QThreadPool.globalInstance().waitForDone(5000)
    app.processEvents()


@pytest.mark.parametrize(
    "state,updated", [("active", NOW - 500), ("notLoaded", NOW - 10), ("notLoaded", NOW - 460)]
)
def test_active_manual_reads_only_completed_turns_then_catches_up(setup, state, updated):
    project, store, _, _ = setup
    client = FixtureReader(project)
    client.thread.update(status={"type": state}, updatedAt=updated)
    client.turns[0].update(status="interrupted", completedAt=None, itemsView="summary")
    client.turns.insert(0, dict(turn("live"), status="inProgress"))
    assert "跳过 2 轮" in read(client, store)
    assert [t.turn for t in store.tasks()] == ["t1"]
    assert not store.cursors()
    store.rate(store.tasks()[0].key, PASSED)
    read(client, store)
    assert len(store.tasks()) == 1 and store.tasks()[0].feedback == PASSED
    client.turns = client.turns[1:]
    client.turns[0].update(status="completed", completedAt=NOW - 250, itemsView="full")
    client.thread.update(status={"type": "notLoaded"}, updatedAt=NOW - 240)
    read(client, store)
    assert [t.turn for t in store.tasks()] == ["t2", "t1"]
    assert store.tasks()[1].feedback == PASSED
    assert store.cursors() == {"one": NOW - 240}


def test_old_read_progress_rescanned_once_and_feedback_kept(setup):
    project, store, lib, target = setup
    client = FixtureReader(project)
    old = convert("one", turn(), [request(TITLE)], {}, project)
    store.ingest([old], {}, {}, store.settings(), "old")
    store.rate(old.key, REDO)
    with store.db() as db:
        db.execute("INSERT INTO examined VALUES (?,?,?)", (store.scope, "one", NOW - 400))
    client.turns[1]["items"].append(command(f'Get-Content "{target / "SKILL.md"}"'))
    read(client, store, sources(lib.inventory(), lib.roots))
    original = store.tasks()[1]
    assert original.feedback == REDO and location(target) in original.uses
    assert "读取 0 轮" in read(client, store)
    assert len(store.tasks()) == 2


def test_desktop_shell_batch_escaped_paths_and_usage_types(setup):
    project, _, lib, target = setup
    other = target.with_name("debug")
    other.mkdir()
    (other / "SKILL.md").write_text(
        "---\nname: debug\ndescription: testing\n---\n", encoding="utf8"
    )
    known = sources(lib.inventory(), lib.roots)
    shell = r"C:\Program Files\PowerShell\pwsh.exe"

    def wrapped(contents, output=""):
        text = (
            json.dumps(shell)
            + ' -Command "'
            + contents.replace("\\", "\\\\").replace('"', '\\"')
            + '"'
        )
        return command(text, commandActions=[{"type": "unknown"}], aggregatedOutput=output)

    md = target / "SKILL.md"
    output = "---\r\nname: weekly\r\n---\r\nname: debug\n---\n"
    items = [
        request("做界面评审"),
        wrapped(
            f"Get-Content -LiteralPath '{md}' -Encoding UTF8\nGet-Content -Encoding utf8 -LiteralPath '{other / 'SKILL.md'}'",
            output,
        ),
        wrapped(f'node "{target / "scripts" / "check.mjs"}"'),
        wrapped(
            f"& '{other / 'scripts' / 'inspect.cmd'}' context\nGet-Content README.md", "review"
        ),
        wrapped(f"Get-Content '{target / 'reference' / 'design.md'}' | Select-Object -First 120"),
        wrapped(f"git status; Get-Content -LiteralPath '{md}' | Select-Object -First 150", output),
    ]
    t = convert("x", turn(), items, known, project)
    assert {(e.name, e.kind) for e in t.evidence} == {
        ("weekly", READ),
        ("weekly", SCRIPT),
        ("weekly", RESOURCE),
        ("debug", READ),
        ("debug", SCRIPT),
    }
    assert len(t.evidence) == 5 and len(t.uses) == 2
    assert convert("x", turn(), [items[0], items[-1]], known, project).uses
    assert not convert(
        "x",
        turn(),
        [items[0], dict(items[1], aggregatedOutput="---\nname: different")],
        known,
        project,
    ).uses


def test_ignores_version_checks_failed_reads_and_quoted_examples(setup):
    project, _, lib, target = setup
    known = sources(lib.inventory(), lib.roots)
    path = target / "SKILL.md"
    cmd = f"Get-Content -LiteralPath '{path}'"
    header = "---\nname: weekly\n---\n"
    parts = [request("列出版本")]
    for text in (
        f"{cmd} -TotalCount 10",
        f"{cmd} | Select-Object -First 4",
        f"{cmd} | Select-String version",
        f"{cmd},'{path}' -First 12",
        f"Write-Output 'info; {cmd}'",
        f"@'\n{cmd}\n'@ | python -",
        f"if ($false) {{ {cmd} }}",
        f"Get-ChildItem '{path}'",
        f"rg 'name' '{path}'",
    ):
        parts.append(command(text, aggregatedOutput=header))
    parts.append(command(f"{cmd} -First 10", commandActions=[dict(type="read", path=str(path))]))
    parts.append(dict(command(cmd, aggregatedOutput=header), exitCode=1))
    task = convert("t", turn(), parts, known, project)
    assert not task.uses and task.failures == 1


def test_item_completed_argv_dedup_partial_api_and_failure_precedence(setup):
    from io import BytesIO

    from skill_manager.library.rollout import extract, merge_commands

    project, store, lib, target = setup
    raw = [
        ("event_msg", dict(type="task_started", turn_id="t1")),
        (
            "event_msg",
            dict(
                type="item_completed",
                turn_id="t1",
                item=dict(
                    type="CommandExecution",
                    id="read1",
                    status="completed",
                    cwd=str(project),
                    exit_code=0,
                    command=[
                        "pwsh.exe",
                        "-Command",
                        f"git status; Get-Content '{target / 'SKILL.md'}' -First 100",
                    ],
                    parsed_cmd=[{"type": "unknown"}],
                    aggregated_output="private content\n---\nname: weekly\n---\n",
                ),
            ),
        ),
        (
            "event_msg",
            dict(
                type="item_completed",
                turn_id="t1",
                item=dict(
                    type="CommandExecution",
                    id="script2",
                    status="completed",
                    exit_code=0,
                    command=["node", str(target / "scripts" / "build.mjs")],
                ),
            ),
        ),
        (
            "event_msg",
            dict(
                type="item_completed",
                turn_id="wrong",
                item=dict(
                    type="CommandExecution",
                    id="different",
                    status="completed",
                    exit_code=0,
                    command=["echo", "ignore"],
                ),
            ),
        ),
        ("event_msg", dict(type="task_complete", turn_id="t1")),
    ]
    data = BytesIO(
        "".join(json.dumps(dict(type=event, payload=v)) + "\n" for event, v in raw).encode()
    )
    commands = extract(data, {"t1"}, threading.Event())["t1"]["commands"]
    assert set(commands) == {"read1", "script2"}
    items = [request(TITLE), command("unknown", id="read1")]
    known = sources(lib.inventory(), lib.roots)
    merged = merge_commands(items, commands)
    assert len(merged) == 3
    task = convert("x", turn(), merged, known, project)
    assert {e.kind for e in task.evidence} == {READ, SCRIPT}
    store.ingest([task], {}, known, store.settings(), "ok")
    assert b"private content" not in store.path.read_bytes()
    items[1]["exitCode"] = 2
    t = convert("x", turn(), merge_commands(items, commands), known, project)
    assert t.failures == 1 and [e.kind for e in t.evidence] == [SCRIPT]


def test_structured_question_reply_does_not_hide_the_original_prompt(setup):
    project, _, _, _ = setup
    reply = (
        "<send_user_message_question_reply>\n"
        + ("x" * 60)
        + "\n</send_user_message_question_reply>"
    )
    t = convert("t", turn(), [request(TITLE), request(reply)], {}, project)
    assert t.title == TITLE


def test_performance_date_limits_tasks_and_associations_only(setup):
    from datetime import datetime

    project, store, lib, target = setup
    app = application()
    first = turn()
    second = turn("t2", offset=86400)
    known = sources(lib.inventory(), lib.roots)
    t = convert(
        "one", first, [request(TITLE), command(f'cat "{target / "SKILL.md"}"')], known, project
    )
    other = convert("two", second, [request(TITLE)], known, project)
    store.ingest([t, other], {}, known, store.settings(), "ok")
    w = Window(lib, project.parent, False)
    w.use_project(project, Snapshot({target: True}, ""))
    w.show()
    w.evolution()
    p = w.tool
    day = datetime.fromtimestamp(t.stamp).date().isoformat()
    p.performance(day)
    assert p.mode == evolution.STATS and day in w.windowTitle()
    assert len(p.entries) == 1 and "1 次关联" in p.totals.text()
    assert "读取指令 1 轮" in p.details.toPlainText()
    p.switch(evolution.TASKS)
    assert [t.turn for t in p.entries] == ["t1"]
    p.reload()
    assert p.day.currentData() == day
    p.day.setCurrentIndex(0)
    assert len(p.entries) == 2
    p.performance("2001-01-01")
    assert not p.entries
    p.switch(evolution.HISTORY)
    assert p.day.isHidden() and len(p.visible_tasks) == 2
    assert len(store.tasks()) == 2 and not store.settings()["automatic"]
    w.close()
    assert QThreadPool.globalInstance().waitForDone(5000)
    app.processEvents()


def test_two_desktop_sessions_completed_scope_and_per_source_counts(setup):
    """A long open thread and a short closed thread, with no personal session material."""
    project, store, _, target = setup
    paths = [target.with_name("sample-" + str(i)) for i in range(5)]
    known = {location(p): (p.name, "", str(i)) for i, p in enumerate(paths)}
    expected = {
        ("alpha", 3): [0],
        ("alpha", 6): [3, 4],
        ("alpha", 7): [2],
        ("alpha", 8): [2],
        ("alpha", 11): [0],
        ("alpha", 12): [1],
        ("alpha", 14): [0],
        ("beta", 1): [1],
    }
    rows = {}
    for thread, count in (("alpha", 15), ("beta", 3)):
        batch = []
        for n in range(1, count + 1):
            entry = turn(str(n), "工作 " + str(n), n)
            chosen = [paths[i] for i in expected.get((thread, n), [])]
            if chosen:
                script = "\n".join(f"Get-Content -LiteralPath '{p / 'SKILL.md'}'" for p in chosen)
                output = "".join(f"---\nname: {p.name}\n---\n" for p in chosen)
                entry["items"].append(
                    command('pwsh.exe -Command "' + script + '"', aggregatedOutput=output)
                )
                if n == 7:
                    entry["items"].append(command(script))
                if n == 8:
                    entry["items"].append(
                        command(f"Get-Content '{paths[1] / 'SKILL.md'}' -First 8")
                    )
            batch.append(entry)
        rows[thread] = batch[::-1]
    rows["alpha"].insert(0, dict(turn("open"), status="interrupted", completedAt=None))

    class Desktop:
        def call(self, method, params):
            if method == "thread/list":
                return {
                    "data": [
                        dict(
                            id=key,
                            cwd=str(project),
                            source="vscode",
                            updatedAt=NOW if key == "alpha" else NOW - 500,
                        )
                        for key in rows
                    ]
                }
            start = int(params.get("cursor", 0))
            records = rows[params["threadId"]]
            end = start + params["limit"]
            return dict(
                data=records[start:end], nextCursor=str(end) if end < len(records) else None
            )

    for _ in range(2):
        read(Desktop(), store, known)
        tasks = store.tasks()
        assert len(tasks) == 18
        assert len(by_skill(tasks)) == 5
        assert sum(bool(t.uses) for t in tasks) == 8
        assert sum(len(t.uses) for t in tasks) == 9
        assert all(
            set(t.uses) == {location(paths[i]) for i in expected.get((t.thread, int(t.turn)), [])}
            for t in tasks
        )


def test_recheck_can_discard_legacy_metadata_only_evidence(setup):
    project, store, lib, target = setup
    client = FixtureReader(project)
    known = sources(lib.inventory(), lib.roots)
    original = convert(
        "one", turn(), [request(TITLE), command(f'cat "{target / "SKILL.md"}"')], known, project
    )
    store.ingest([original], {}, known, store.settings(), "old")
    store.rate(original.key, PASSED)
    client.turns[1]["items"].append(command(f'Get-Content "{target / "SKILL.md"}" -TotalCount 5'))
    read(client, store, known)
    result = store.tasks()[1]
    assert result.feedback == PASSED and not result.uses
