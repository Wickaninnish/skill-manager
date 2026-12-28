"""Long-lived projects, privacy boundaries, and changes to historical sources."""

import json
import threading
from dataclasses import replace
from io import BytesIO

import pytest

from skill_manager import context_hook
from skill_manager.library import rollout
from skill_manager.library.codex_history import collect, convert
from skill_manager.library.experience import (
    CORRECTION,
    PASSED,
    READ,
    ROUTE,
    RULE,
    SKIP,
    UNKNOWN,
    Evidence,
    Proposal,
    Task,
    brief,
    by_skill,
    metrics,
    proposals,
    review_packet,
)
from skill_manager.library.learning import Learning, location
from skill_manager.library.skill_commands import check_signals

NOW = 1700000900


def turn(i):
    return dict(
        id=f"task_{i}",
        status="completed",
        startedAt=NOW - 720,
        completedAt=NOW - 600,
        itemsView="full",
        items=[dict(type="userMessage", content=[dict(type="text", text="draft content")])],
    )


def run(client, store, **options):
    return collect(client, store, {}, store.settings(), threading.Event(), now=NOW, **options)


def test_inaccessible_supplements_cannot_starve_new_history(tmp_path):
    store = Learning(tmp_path, tmp_path)

    class Client:
        def call(self, method, params):
            if method == "thread/list":
                return dict(
                    data=[
                        dict(
                            id=str(i),
                            cwd=str(tmp_path),
                            updatedAt=NOW - 600,
                            source="cli",
                            path=str(tmp_path / "missing") if i < 10 else None,
                        )
                        for i in range(11)
                    ]
                )
            return dict(data=[turn(params["threadId"])])

    assert "部分历史" in run(Client(), store)
    assert not store.cursors()
    run(Client(), store)
    assert len(store.tasks()) == 11
    assert store.cursors() == {"10": NOW - 600}
    assert next(t for t in store.tasks() if t.thread == "10").incomplete is False
    store.clear()
    assert not store.attempts()


def test_activity_outside_first_batch_prevents_automatic_work(tmp_path):
    store = Learning(tmp_path, tmp_path)

    class Client:
        def call(self, method, params):
            assert method == "thread/list"
            return dict(
                data=[
                    dict(
                        id=str(i),
                        cwd=str(tmp_path),
                        updatedAt=NOW - 600,
                        source="cli",
                        status={"type": "active" if i == 8 else "idle"},
                    )
                    for i in range(12)
                ]
            )

    assert "有活动" in run(Client(), store, automatic=True)
    assert not store.tasks() and not store.cursors() and not store.attempts()


def test_downgrade_and_partial_log_preserve_current_evidence(tmp_path):
    store = Learning(tmp_path, tmp_path)
    path = location(tmp_path / "demo")
    data = Task(
        "t",
        "a",
        NOW,
        "验收报告",
        "completed",
        evidence=[Evidence("demo", path, READ)],
        usage=433,
        cached_input=120,
    )
    known = {
        path: ("demo", "1", "a"),
        location(tmp_path / "other-secret-name"): ("other-secret-name", "1", "b"),
    }
    store.ingest([data], {}, known, store.settings(), "")
    assert "other-secret-name" not in store.settings()["versions"]
    store.rate(data.key, PASSED)
    store.ingest(
        [replace(data, evidence=[], incomplete=True, usage=None, cached_input=None)],
        {},
        known,
        store.settings(),
        "",
        limited={data.key},
    )
    current = store.tasks()[0]
    assert current.feedback == PASSED and path in current.uses and current.cached_input == 120
    with store.db() as db:
        raw = db.execute("SELECT body FROM tasks").fetchone()[0]
        legacy = json.loads(raw)
        assert "cached_input" not in legacy and "checks_verified" not in legacy
        legacy["usage"] = 10
        db.execute("UPDATE tasks SET body=?", (json.dumps(legacy),))
    new = store.tasks()[0]
    assert new.cached_input is None and not new.checks_verified and new.usage == 10


def test_project_change_does_not_borrow_success_from_another_skill():
    use = Evidence("old-name", "path", READ, "1.0", "d1")
    entries = [
        Task(str(i), str(i), NOW + i, "整理每周报告", "completed", feedback=PASSED, evidence=[use])
        for i in range(3)
    ]
    assert [p.kind for p in proposals(entries, {"path": ("old-name", "1.0", "d1")})] == [ROUTE]
    assert not proposals(entries, {"path": ("new-name", "1.0", "d1")})
    assert not proposals(entries, {"path": ("old-name", "1.1", "d2")})
    other = replace(entries[-1], turn="new", evidence=[Evidence("new-name", "path", READ)])
    assert [len(group) for _, group in by_skill([*entries, other])] == [3, 1]


def test_cleanup_closes_optional_counts_and_prompt_never_reports_usage(tmp_path):
    project = tmp_path / "example"
    project.mkdir()
    store = Learning(tmp_path, project)
    r = Proposal(RULE, "验收报告", "使用独立结果核实", "", [])
    store.decide(r, "已采用")
    prompt = dict(
        hook_event_name="UserPromptSubmit",
        cwd=str(project),
        prompt="验收报告",
        turn_id="a",
        token_usage={"total_tokens": 30},
    )
    post = dict(prompt, hook_event_name="PostModelRequest")
    assert context_hook.respond(store.path, store.scope, prompt)
    with store.db() as db:
        assert db.execute("SELECT tokens FROM observations").fetchone()[0] is None
    store.clear()
    assert store.recording_paused()
    context_hook.respond(store.path, store.scope, post)
    with store.db() as db:
        assert not db.execute("SELECT * FROM observations").fetchall()
    store.resume_recording()
    context_hook.respond(store.path, store.scope, post)
    with store.db() as db:
        assert db.execute("SELECT tokens FROM observations").fetchone()[0] == 30
    store.decide(r, "已采用")
    project.rename(tmp_path / "moved")
    assert not context_hook.respond(store.path, store.scope, prompt)


def test_unavailable_or_ineligible_hints_are_skipped(tmp_path):
    row = dict(state="已采用", kind=RULE, trigger="release", advice="verify files")
    assert not context_hook.match([row], "prerelease")
    assert not context_hook.match([row], "don't release")
    assert not context_hook.match([row], "release_candidate")
    assert context_hook.match([row], "please release today")
    assert not context_hook.match([row], "不要release")
    assert not context_hook.match([dict(row, kind=ROUTE, path=str(tmp_path))], "release")
    assert not context_hook.match([dict(row, trigger="unrelated")] * 200 + [row], "release")
    assert context_hook.match([dict(row, state="已撤回")] * 200 + [row], "release")
    assert not context_hook.match([dict(row, event=22)], "release")


@pytest.mark.parametrize(
    "source",
    [
        '{"api_key": "private"}',
        "'password':'private'",
        '{"密钥":"private"}',
        r"输出到C:\Users\example\private\files.txt",
        r"保存到\\server\private\archive",
        "请阅读/home/private/test.md",
    ],
)
def test_secret_and_location_boundaries_in_mixed_languages(source):
    assert "private" not in brief(source)


@pytest.mark.parametrize(
    "text",
    [
        "'pytest'",
        ["echo", ";", "pytest", "-q"],
        ["Write-Output", ";", "ruff", "check"],
        "pytest --collect",
        "pytest --co",
        "python -c \"print('pytest.main()')\"",
    ],
)
def test_non_actions_do_not_vote_for_a_new_skill(text):
    assert not check_signals(
        [dict(type="commandExecution", status="completed", exitCode=0, command=text)]
    )


def test_python_exit_wrapper_and_merged_cwd(tmp_path):
    cmd = dict(
        type="commandExecution",
        status="completed",
        exitCode=0,
        command='python -c "import pytest;raise SystemExit(pytest.main())"',
    )
    assert check_signals([cmd]) == ["自动化测试"]
    step = turn(2)
    items = rollout.merge_commands(
        [*step["items"], dict(cmd, id="read", command="cat SKILL.md")],
        {"read": rollout.command("cat SKILL.md", 0, str(tmp_path), [])},
    )
    assert convert(
        "test", step, items, {location(tmp_path): ("demo", "", "")}, tmp_path.parent
    ).uses


@pytest.mark.parametrize(
    "part", ["-TotalCount:4", "-Tail 3", "| Select-Object -Last 2", "| Measure-Object -Line"]
)
def test_short_samples_and_statistics_are_not_full_reads(tmp_path, part):
    file = tmp_path / "SKILL.md"
    cmd = dict(
        type="commandExecution",
        status="completed",
        exitCode=0,
        command=f'Get-Content "{file}" {part}',
        commandActions=[dict(type="read", path=str(file))],
    )
    t = turn(3)
    task = convert("test", t, [*t["items"], cmd], {location(tmp_path): ("demo", "", "")}, tmp_path)
    assert not task.uses


def test_long_session_tail_is_bounded_and_keeps_earlier_complete_turns(tmp_path, monkeypatch):
    home = tmp_path / "local"
    folder = home / "sessions"
    folder.mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setattr(rollout, "MAX_SPAN", 2048)
    tid = "0" * 32
    path = folder / f"rollout-test-{tid}.jsonl"

    def line(kind, **data):
        return (json.dumps(dict(type=kind, payload=data)) + "\n").encode()

    with path.open("wb") as stream:
        stream.write(line("session_meta", id=tid, cwd=str(tmp_path)))
        stream.write(line("response_item", type="message", data="x" * 6000))
        stream.write(line("event_msg", type="task_started", turn_id="a"))
        stream.write(line("event_msg", type="task_complete", turn_id="a"))
        stream.write(b"broken tail\n")
    events = rollout.local_events(
        dict(path=str(path), id=tid), location(tmp_path), {"a"}, threading.Event()
    )
    assert events["a"]["complete"]
    # A malformed record must not attribute a later command to a previous turn.
    data = BytesIO(
        line("event_msg", type="task_started", turn_id="a")
        + b"bad\n"
        + line("event_msg", type="exec_command_end", command="pytest", exit_code=0, call_id="f")
    )
    assert not rollout.extract(data, {"a"}, threading.Event())


def test_excluding_a_correction_removes_its_signal_and_text_from_other_tasks(tmp_path):
    store = Learning(tmp_path, tmp_path)
    items = []
    for i in ("p1", "p2"):
        items.append(
            Task(i, "work", NOW, "publish analysis report", "completed", followup="stale duplicate")
        )
        items.append(
            Task(i, "redo", NOW + 15, "try again. example feedback", "completed", correction=True)
        )
    store.ingest(items, {}, {}, store.settings(), "")
    original = store.tasks()
    assert metrics(original)["corrections"] == 2
    (rule,) = proposals(original, {})
    assert "example feedback" in review_packet(rule, original)
    for t in original:
        if t.correction:
            store.rate(t.key, SKIP)
    filtered = store.tasks()
    assert metrics(filtered)["corrections"] == 0
    assert not proposals(filtered, {})
    assert "example feedback" not in review_packet(rule, filtered)
    for t in original:
        if t.correction:
            store.rate(t.key, UNKNOWN)
    assert metrics(store.tasks())["corrections"] == 2
    assert not CORRECTION.search("帮我看看页面没有按钮的原因")


def test_route_is_no_longer_used_after_replacing_the_skill(tmp_path):
    project = tmp_path / "project"
    root = tmp_path / "sample"
    project.mkdir()
    root.mkdir()
    doc = root / "SKILL.md"
    doc.write_text("original")
    store = Learning(tmp_path, project)
    store.decide(
        Proposal(ROUTE, "验收报告", "参考报告工具", "", [], "report", location(root)), "已采用"
    )
    event = dict(
        hook_event_name="UserPromptSubmit", cwd=str(project), prompt="验收报告", turn_id="demo"
    )
    assert context_hook.respond(store.path, store.scope, event)
    assert context_hook.context(store.active_prompts(), "验收报告")
    doc.write_text("different content")
    assert not context_hook.respond(store.path, store.scope, event)
    assert not context_hook.context(store.active_prompts(), "验收报告")


@pytest.mark.parametrize(
    "pattern,task",
    [
        ("独立回读", "不要再独立回读"),
        ("先独立回读核对", "不要独立回读核对"),
        ("验收报告", "请勿生成验收报告"),
        ("验收报告", "这次不需要再写验收报告"),
        ("验收报告", "先看日志，不写验收报告"),
        ("验收报告", "这次验收报告暂时不需要了。"),
        ("验收报告", "无需你帮我生成验收报告"),
        ("验收报告", "请不要生成「验收报告」"),
        ("生成验收报告", "请勿撰写验收报告"),
        ("release report", "no need to generate the release report"),
        ("release report", "please don’t write a release report"),
        ("release package", "do not run release package"),
        ("git", "digital dashboard"),
        ("read", "do not read " * 250),
    ],
)
def test_negative_and_substring_boundaries(pattern, task):
    rules = [dict(trigger=pattern, advice="review", state="已采用", kind=RULE)] * 200
    assert not context_hook.match(rules, task)


@pytest.mark.parametrize(
    "task",
    [
        "请识别验收报告中的差异",
        "验收报告不需要附图",
        "不用发布，但请先写验收报告",
        "昨天不写验收报告，今天要写验收报告",
    ],
)
def test_negation_is_local_to_the_requested_action(task):
    assert context_hook.score("验收报告", task)


@pytest.mark.parametrize(
    "cmd",
    [
        "exit 0; pytest; ruff check; pyinstaller app.spec",
        """python -c "import pytest;raise SystemExit(pytest.main(['--co']))" """,
    ],
)
def test_unreachable_or_collection_only_commands_are_not_tests(cmd):
    assert not check_signals(
        [dict(type="commandExecution", status="completed", exitCode=0, command=cmd)]
    )


def test_history_tracks_a_reversed_undo(tmp_path):
    store = Learning(tmp_path, tmp_path)
    store.decide(Proposal("新建技能", "制作报告", "核实格式", "", [], "demo"), "已采用", event=1)
    events = [dict(id=1, undo=None)]
    assert store.refresh_history(events)[0]["state"] == "已采用"
    events.append(dict(id=2, undo=1))
    assert store.refresh_history(events)[0]["state"] == "已撤回"
    events.append(dict(id=3, undo=2))
    assert store.refresh_history(events)[0]["state"] == "已采用"
    events.append(dict(id=4, undo=3))
    assert store.refresh_history(events)[0]["state"] == "已撤回"
