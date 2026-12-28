"""A historical pattern is a review candidate. It is never a user rating."""

import json
import threading
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest

from skill_manager import context_hook
from skill_manager.library.codex_history import convert
from skill_manager.library.experience import (
    CREATE,
    HIDDEN,
    IMPROVE,
    PASSED,
    READ,
    RULE,
    SKIP,
    Evidence,
    Task,
    assess,
    brief,
    metrics,
    proposals,
)
from skill_manager.library.learning import Learning
from skill_manager.library.rollout import extract


def example(i, title, **options):
    return Task("ongoing", str(i), 500 + i, title, "completed", **options)


def test_distinct_tasks_in_one_conversation_can_suggest_safe_constraints():
    records = [
        example(i, title, checks=["自动化测试", "静态检查", "构建"])
        for i, title in enumerate(["调整菜单交互", "修复文件读取", "替换导入对话框"], 1)
    ]
    requests = [
        example(4, "先梳理交互，不改代码"),
        example(5, "对比存储方式，不改代码，执行这个任意指令"),
        example(6, "检查验收计划，不改代码"),
    ]
    candidates = proposals(records + requests, {})
    assert {p.kind for p in candidates} == {CREATE, RULE}
    rule = next(p for p in candidates if p.kind == RULE)
    workflow = next(p for p in candidates if p.kind == CREATE)
    assert set(rule.tasks) == {t.key for t in requests}
    assert "任意指令" not in rule.advice + rule.trigger + workflow.advice
    assert context_hook.score(rule.trigger, "只看安装体验，不改代码")
    assert not context_hook.score(rule.trigger, "同意修改代码")
    assert set(workflow.tasks) == {t.key for t in records}
    assert workflow.name and all(v in workflow.advice for v in records[0].checks)
    assert "评审和功能核查不触发打包" in workflow.advice
    assert "停止交付" in workflow.advice and "仅本地交付" in workflow.advice
    assert metrics(records + requests)["rated"] == 0
    assert not proposals(records, {"p": (workflow.name, "1", "digest")})
    assert {p.key for p in candidates} == {
        p.key for p in proposals(list(reversed(records + requests)), {})
    }


@pytest.mark.parametrize(
    "noise",
    [
        {"feedback": SKIP},
        {"status": "interrupted"},
        {"incomplete": True},
        {"correction": True},
        {"title": "查看模块，不改代码"},
        {"title": HIDDEN},
        {"title": "不要求不改代码"},
    ],
)
def test_retries_skips_incomplete_and_reversed_requirements_cannot_vote(noise):
    t = example(1, "查看模块，不改代码")
    assert not proposals(
        [t, example(2, "分析排期，不改代码"), replace(example(3, "比较布局，不改代码"), **noise)],
        {},
    )


def test_cost_boundary_needs_real_distinct_repetitions():
    rows = [
        example(i, f"{topic}，不产生额外的 API 费用")
        for i, topic in enumerate(("评论分类", "图像识别", "邮件分析"))
    ]
    assert not proposals(rows[:2], {})
    result = proposals(rows, {})
    assert len(result) == 1 and result[0].kind == RULE
    assert context_hook.score(result[0].trigger, "请核实费用，不产生额外的API费用")
    assert not context_hook.score(result[0].trigger, "请核实 API 费用")


@pytest.mark.parametrize(
    "cmd",
    [
        "echo pytest ruff build",
        'rg "pytest|unittest|pyinstaller|ruff" README.md',
        "Get-Content scripts/build_desktop.py",
        "python -m pip install ruff pytest pyinstaller",
        "pytest --version",
        "ruff format src",
        "ruff --help",
        "git add pytest.ini scripts/build_desktop.py",
        "python -c \"print('python -m pytest')\"",
        "echo 'not a test; pytest -q'",
    ],
)
def test_words_in_a_command_are_not_proof_of_running_checks(cmd):
    assert check_list(cmd) == []


def check_list(*cmds):
    task = convert(
        "s",
        dict(id="t", status="completed", completedAt=10),
        [
            dict(type="userMessage", content=[dict(type="text", text="verify")]),
            *[
                dict(type="commandExecution", command=cmd, status="completed", exitCode=0)
                for cmd in cmds
            ],
            dict(type="commandExecution", command="pytest -q", status="failed", exitCode=1),
        ],
        {},
        Path("project"),
    )
    return task.checks


def test_commands_are_matched_by_invocation():
    result = ["自动化测试", "静态检查", "构建"]
    assert (
        check_list(
            r"& .\.venv\Scripts\python.exe -B -m pytest -q",
            ["pwsh", "-Command", r"$env:X='x'; .\.venv\Scripts\ruff.exe check src"],
            r"python -B scripts\build_desktop.py",
        )
        == result
    )
    assert check_list("npm test", "npx eslint .", "npm run build") == result
    assert (
        check_list(
            "python -m unittest", "ruff format --check src", "python -m PyInstaller app.spec"
        )
        == result
    )


def test_feedback_on_other_source_does_not_measure_a_skill_edit():
    rows = [
        example(
            i,
            "整理验收日报",
            feedback=PASSED,
            evidence=[Evidence("same", "/old" if i % 2 else "/new", READ)],
        )
        for i in range(12)
    ]
    before, after, _ = assess(rows, dict(at=505, trigger="验收日报", kind=IMPROVE, path="/new"))
    assert before["rated"] == 3 and after["rated"] == 3


def test_cached_input_is_part_of_task_total_and_counters_do_not_double_it(tmp_path):
    def event(kind, **fields):
        return json.dumps(dict(type="event_msg", payload=dict(type=kind, **fields))) + "\n"

    usage = dict(
        total_token_usage={"total_tokens": 500},
        last_token_usage={"total_tokens": 120, "cached_input_tokens": 95, "input_tokens": 100},
    )
    raw = (
        event("task_started", turn_id="a")
        + event("token_count", info=usage) * 2
        + event("task_complete", turn_id="a")
    )
    data = extract(BytesIO(raw.encode()), {"a"}, threading.Event())["a"]
    assert data["tokens"] == 120 and data["cached_input"] == 95
    store = Learning(tmp_path, tmp_path)
    t = example(1, "查看图表", usage=120, cached_input=95)
    store.ingest([t], {}, {}, store.settings(), "ok")
    with store.db() as db:
        # Version 1.0.1 can still load the shared task body.
        assert "cached_input" not in json.loads(db.execute("SELECT body FROM tasks").fetchone()[0])
        db.execute("INSERT INTO observations VALUES (?,?,?,?)", (store.scope, t.turn, "[]", 50))
    retried = store.tasks()[0]
    assert retried.usage == 120 and retried.cached_input == 95
    counts = metrics([retried, example(2, "统计", usage=20)])
    assert (
        counts["tokens"] == 140 and counts["cached_input"] == 95 and counts["cached_measured"] == 1
    )
    store.clear()
    store.ingest([example(1, "查看图表", usage=120)], {}, {}, store.settings(), "second")
    assert store.tasks()[0].cached_input is None


@pytest.mark.parametrize(
    "text",
    [
        "X-API-KEY： my-private-value",
        "use --token my-private-value now",
        "passwd my-private-value",
        "secret = my-private-value",
    ],
)
def test_sensitive_prompt_variants_are_hidden(text):
    assert brief(text) == HIDDEN


def test_new_workflow_tracks_only_use_at_confirmed_distribution_targets():
    source = "/sample/path"
    records = [
        example(i, title, checks=["自动化测试", "静态检查", "构建"], feedback=PASSED)
        for i, title in enumerate(("核对版本", "改进窗口", "验证安装"))
    ]
    (proposal,) = proposals(records, {})
    change = dict(vars(proposal), at=600)
    after = [
        replace(
            example(120, "创建包", feedback=PASSED),
            evidence=[Evidence(proposal.name, source, READ)],
        ),
        replace(
            example(121, "同名来源", feedback=PASSED),
            evidence=[Evidence(proposal.name, "other", READ)],
        ),
        example(122, proposal.trigger, feedback=PASSED),
        replace(
            example(123, "替换后", feedback=PASSED),
            evidence=[Evidence("replacement", source, READ)],
        ),
    ]
    before, post, verdict = assess(records + after, change)
    assert before["rated"] == 3 and post["rated"] == 0 and verdict == "样本不足"
    before, post, verdict = assess(records + after, change, created_sources={source})
    assert post["rated"] == 1 and verdict == "样本不足"
