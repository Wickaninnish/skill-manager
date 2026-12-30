"""Release QA for learning. Only synthetic projects, history and model replies."""

import json
import time
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pytest

from skill_manager import context_hook
from skill_manager.library import codex_review, review_log, review_queue
from skill_manager.library.availability import Snapshot
from skill_manager.library.codex_history import collect
from skill_manager.library.experience import (
    CREATE,
    IMPROVE,
    PASSED,
    READ,
    REDO,
    RESOURCE,
    ROUTE,
    RULE,
    SCRIPT,
    UNKNOWN,
    Evidence,
    Proposal,
    Task,
    by_skill,
    compare,
    metrics,
    proposals,
)
from skill_manager.library.learning import (
    Learning,
    destinations,
    location,
    routable,
    sources,
    suggestions,
)
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, digest
from skill_manager.library.retrospective import prepare, suggested
from skill_manager.library.validation import prepare as preview
from skill_manager.library.validation import receipt

TITLE = "检查便携版本交付"
NAME = "release"
BEFORE = "构建并检查版本。"
AFTER = "解压至新目录并启动，版本不符则停止。"


@pytest.fixture
def workspace(monkeypatch):
    # Leave room for the content-addressed package paths under Windows' sandbox TEMP.
    with TemporaryDirectory(prefix="ev-") as root:
        yield _workspace(Path(root), monkeypatch)


def _workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "fake-codex"))
    project = tmp_path / "演示 project"
    folder = project / ".agents" / "skills" / NAME
    (folder / "scripts").mkdir(parents=True)
    (folder / "references").mkdir()
    (folder / "scripts" / "check.py").write_bytes(b"# fixture")
    (folder / "references" / "check.md").write_bytes(b"checklist")
    header = "\ufeff---\r\nname: release\r\ndescription: 检查交付\r\nversion: '1.0'\r\n---\r\n"
    (folder / "SKILL.md").write_bytes((header + "# 核对\r\n\r\n" + BEFORE + "\r\n").encode())
    lib = Library(tmp_path / "独立库")
    lib.register("Codex", folder.parent)
    return lib, Learning(lib.folder, project), folder


def task(i, stamp, folder=None, title=TITLE):
    evidence = [Evidence(NAME, location(folder), READ)] if folder else []
    return Task(f"session-{i}", f"turn-{i}", stamp, title, "completed", evidence, started=stamp - 1)


def test_paginated_history_reopens_with_feedback_and_distinct_sources(workspace):
    lib, store, folder = workspace
    now = int(time.time())
    known = sources(lib.inventory(), lib.roots)
    store.ingest([], {}, known, store.settings(), "", now - 2000)
    threads = [
        dict(id=f"session-{i}", cwd=str(store.project), source="cli", updatedAt=now - 300 - i)
        for i in range(11)
    ]
    threads += [
        dict(threads[0], id="skip", **extra)
        for extra in (
            {"cwd": str(store.project.parent)},
            {"forkedFromId": "another"},
            {"parentThreadId": "another"},
            {"source": "exec"},
            {"ephemeral": True},
            {"updatedAt": now - 31 * 86400},
        )
    ]

    class History:
        def call(self, method, params):
            if method == "thread/list":
                assert params["currentAccountOnly"] and not params["archived"]
                if params.get("cursor") == "remaining":
                    return {"data": threads[8:]}
                return {"data": threads[:8], "nextCursor": "remaining"}
            assert method == "thread/turns/list" and params["threadId"] != "skip"
            i = int(params["threadId"].split("-")[1])
            cmd = dict(type="commandExecution", status="completed", exitCode=0)
            read = dict(cmd, command=f'Get-Content "{folder / "SKILL.md"}"')
            items = [
                dict(type="userMessage", content=[dict(type="text", text=TITLE + " $release")])
            ]
            if i == 1:
                items += [dict(read, exitCode=1)]
            elif i != 2:
                items += [
                    read,
                    read,
                    dict(cmd, scriptPath=str(folder / "scripts" / "check.py")),
                    dict(cmd, command=f'Get-Content "{folder / "references" / "check.md"}"'),
                ]
            row = dict(
                id=f"turn-{i}",
                startedAt=now - 600 - i,
                completedAt=now - 500 - i,
                status="completed",
                itemsView="full",
                items=items,
            )
            return {"data": [row]}

    def scan(db):
        return collect(History(), db, known, db.settings(), Event(), now=now)

    assert "仅覆盖部分历史" in scan(store)
    first, failed, mention, *_ = store.tasks()
    assert (
        len(store.tasks()) == 10 and failed.failures == 1 and not failed.uses and not mention.uses
    )
    assert {e.kind for e in first.evidence} == {READ, SCRIPT, RESOURCE}
    assert {e.digest for e in first.evidence} == {digest(folder)}
    store.rate(first.key, PASSED)
    store.annotate(first.key, "核实了启动版本")
    threads[0]["updatedAt"] += 1
    reopened = Learning(lib.folder, store.project)
    scan(reopened)
    scan(reopened)
    tasks = reopened.tasks()
    assert len(tasks) == len(reopened.cursors()) == 11
    assert metrics(tasks)["rated"] == 1 and tasks[0].note == "核实了启动版本"
    (group,) = by_skill(tasks)
    assert group[0] == location(folder) and len(group[1]) == 9
    assert not Learning(lib.folder, store.project.parent).tasks()


def test_four_local_suggestions_recommendation_and_warehouse_only_undo(workspace):
    lib, store, folder = workspace
    now = int(time.time())
    known = sources(lib.inventory(), lib.roots)
    rows = lib.inventory()
    targets = destinations(rows, lib.roots)
    store.ingest([], {}, known, store.settings(), "", now - 1000)
    work = [task(i, now - 500 + i, folder) for i in range(2)]
    work += [task(i, now - 500 + i, folder, "整理季度统计清单") for i in range(2, 4)]
    work += [task(i, now - 500 + i, None, "输出每周风险报告") for i in range(4, 7)]
    store.ingest(work, {}, known, store.settings(), "", now)
    for t, rating in zip(work, [REDO, REDO, PASSED, PASSED]):
        store.rate(t.key, rating)

    def pending(enabled):
        snapshot = Snapshot({folder: enabled}, "", project=store.project)
        routes = routable(snapshot, store.project)
        return suggestions(store.tasks(), known, store.history(), rows, targets, routes)

    assert ROUTE not in {p.kind for p in pending(False)}
    candidates = {p.kind: p for p in pending(True)}
    assert set(candidates) == {RULE, ROUTE, CREATE, IMPROVE}
    ignored = store.decide(candidates[RULE], "已忽略")
    assert RULE not in {p.kind for p in pending(True)}
    store.retire(ignored)
    assert RULE in {p.kind for p in pending(True)}
    store.decide(candidates[ROUTE], "已采用")
    active = store.active_prompts()
    assert location(folder) in context_hook.context(active, "整理季度统计清单")
    assert not context_hook.context(active, "不要整理季度统计清单")

    draft = replace(candidates[CREATE], name="risk-weekly")
    plan = preview(lib, Snapshot(), store.project, "improve", draft, None, [])
    assert not lib.history() and len(lib.inventory()) == 1
    applied = plan.apply(lib, Snapshot(), store.project)
    assert not any(receipt(plan, applied)["unexpected"].values())
    event = lib.history()[0]
    decision = store.decide(draft, "已采用", event["id"])
    assert not store.anchor_change(lib, decision)
    row = next(r for r in lib.inventory() if r.pkg.name == draft.name)
    assert not row.targets and not (folder.parent / draft.name).exists()
    assert draft.advice in (row.folder / "SKILL.md").read_text(encoding="utf8")
    lib.restore(event["id"])
    assert store.refresh_history(lib.history())[0]["state"] == "已撤回"
    assert len(lib.inventory()) == 1 and store.active_prompts() == active


def test_saved_review_commits_only_selected_text_then_verifies_three_by_three(
    workspace, monkeypatch
):
    lib, store, folder = workspace
    now = int(time.time())
    known = sources(lib.inventory(), lib.roots)
    doc = folder / "SKILL.md"
    original, old = doc.read_bytes(), digest(folder)
    store.ingest([], {}, known, store.settings(), "", now - 1000)
    prior = [task(i, now - 500 + i, folder) for i in range(3)]
    store.ingest(prior, {}, known, store.settings(), "", now)
    for t, rating in zip(prior, [REDO, REDO, PASSED], strict=True):
        store.rate(t.key, rating)
    candidates = proposals(store.tasks(), known)
    improvement = next(p for p in candidates if p.kind == IMPROVE)
    packet = prepare(improvement, store.tasks(), old)
    assert packet.blocks == {8: BEFORE}
    reply = dict(
        decision="revise",
        reason="两个返工任务缺少启动核验",
        paragraph=8,
        evidence=[1, 2],
        advice=AFTER,
        checks=["旧版本须停止", "新版本可继续"],
    )
    calls = []

    def fake_review(binary, prompt, cancel, *, schema, before_start):
        before_start()
        assert all(s not in prompt for s in ("session-", "turn-", str(store.project)))
        calls.append(prompt)
        return json.dumps(reply)

    monkeypatch.setattr(codex_review, "run_review", fake_review)
    review_queue.analyze(store, "fixture", packet, Event())
    store = Learning(lib.folder, store.project)
    (entry,) = review_log.recent(store, candidates, known)
    opened, result = entry.open(store.tasks(), known)
    assert result == reply and len(calls) == 1 and entry.origin == "手动"
    draft = suggested(opened, result)
    edited = replace(draft, advice=AFTER + "记录实测结果。")
    plan = preview(lib, Snapshot(), store.project, "improve", edited, lib.inventory()[0], [])
    assert doc.read_bytes() == original and not lib.history()
    review_log.verify(store, opened, result)
    plan.apply(lib, Snapshot(), store.project)
    event = lib.history()[0]
    decision = store.decide(edited, "已采用", event["id"])
    assert store.anchor_change(lib, decision) == 1
    assert doc.read_bytes() == original.replace(BEFORE.encode(), edited.advice.encode())
    record = store.history()[0]
    checks = [["未通过", "缺少版本"], ["通过", "符合预期"]]
    review_log.record_results(store, record, checks, review_log.results_for(store, record))
    assert metrics(store.tasks())["rated"] == 3
    at = max(record["at"], int(time.time()))
    later = [task(i, at + i * 10, folder) for i in range(3, 6)]
    store.ingest(later, {}, sources(lib.inventory(), lib.roots), store.settings(), "", at + 60)
    assert all(
        t.feedback == UNKNOWN and t.uses[location(folder)].digest == digest(folder)
        for t in store.tasks()[:3]
    )
    for t in later[:2]:
        store.rate(t.key, PASSED)
    assert compare(store.tasks(), record, event=event).summary()[2] == "样本不足"
    store.rate(later[-1].key, PASSED)
    first, second, verdict = compare(store.tasks(), record, event=event).summary()
    assert (first["rated"], second["rated"], first["passed"], second["passed"]) == (3, 3, 1, 3)
    assert verdict == "通过占比上升"
    lib.restore(event["id"])
    reopened = Learning(lib.folder, store.project)
    assert reopened.refresh_history(lib.history())[0]["state"] == "已撤回"
    assert review_log.results_for(reopened, record) == checks
    assert digest(folder) == old and doc.read_bytes() == original
    with pytest.raises(LibraryError):
        review_log.record_results(reopened, record, checks, checks)


def test_retention_caps_apply_per_project_and_clear_leaves_neighbour_intact(workspace):
    lib, store, _ = workspace
    neighbour = Learning(lib.folder, store.project.parent)
    oldest = task(0, 500)
    for db in (store, neighbour):
        db.ingest([oldest], {}, {}, db.settings(), "")
        db.rate(oldest.key, REDO)
        db.annotate(oldest.key, "保留验收依据")
    store.ingest([task(i, 500 + i) for i in range(1, 1001)], {}, {}, store.settings(), "")
    tasks = store.tasks()
    assert len(tasks) == 1000 and oldest.key not in {t.key for t in tasks}
    with store.db() as db:
        for table, expected in (("task_details", 1000), ("feedback_notes", 0)):
            count = db.execute(f"SELECT COUNT(*) FROM {table} WHERE project=?", (store.scope,))
            assert count.fetchone()[0] == expected

    result = dict(
        decision="insufficient",
        reason="当前证据不够充分",
        evidence=[],
        paragraph=0,
        advice="",
        checks=[],
    )
    candidates = [
        Proposal(RULE, f"核对清单 {i}", "", "人工提炼", [tasks[0].key]) for i in range(51)
    ]
    with store.db() as db:
        for candidate in candidates:
            review_log.save(db, store, prepare(candidate, tasks), result, "历史回放")
    reopened = Learning(lib.folder, store.project)
    items = review_log.recent(reopened, candidates, {})
    assert len(items) == 50 and {r.key for r in items} == {p.key for p in candidates[1:]}
    assert all(r.origin == "历史回放" for r in items)
    assert not review_log.recent(neighbour, candidates, {})
    reopened.clear()
    assert not reopened.tasks() and not review_log.recent(reopened, candidates, {})
    assert neighbour.tasks()[0].note == "保留验收依据" and neighbour.tasks()[0].feedback == REDO


def test_automatic_review_failed_attempt_survives_restart_then_becomes_eligible_next_day(
    workspace, monkeypatch
):
    lib, store, folder = workspace
    now = int(time.time())
    known = sources(lib.inventory(), lib.roots)
    pending = [task(i, now - 400 + i, folder) for i in range(2)]
    store.ingest(pending, {}, known, store.settings(), "")
    for t in pending:
        store.rate(t.key, REDO)
    original = digest(folder)
    calls = []

    class Calendar:
        today_value = date(2026, 1, 1)

        @classmethod
        def today(cls):
            return cls.today_value

    def model(binary, prompt, cancel, *, schema, before_start):
        before_start()
        calls.append(Calendar.today())
        if len(calls) == 1:
            return "invalid"
        return json.dumps(
            dict(
                decision="insufficient",
                reason="当前证据不够充分",
                evidence=[],
                paragraph=0,
                advice="",
                checks=[],
            )
        )

    def run_once(db):
        tasks = db.tasks()
        return review_queue.background_review(
            db,
            "fixture",
            Event(),
            proposals(tasks, known),
            tasks,
            known,
            destinations(lib.inventory(), lib.roots),
        )

    monkeypatch.setattr(review_queue, "date", Calendar)
    monkeypatch.setattr(codex_review, "run_review", model)
    assert not run_once(store)
    store.enable(True)
    assert not run_once(store)
    review_queue.configure(store, 2)
    with pytest.raises(LibraryError):
        run_once(store)
    reopened = Learning(lib.folder, store.project)
    assert review_queue.allowance(reopened) == (2, 1)
    assert not run_once(reopened) and len(calls) == 1
    assert not review_queue.cached(reopened)
    Calendar.today_value += timedelta(days=1)
    assert review_queue.allowance(reopened) == (2, 0)
    assert run_once(reopened) and review_queue.allowance(reopened) == (2, 1)
    assert not run_once(reopened)
    Calendar.today_value += timedelta(days=1)
    assert not run_once(reopened) and len(calls) == 2
    reopened.enable(False)
    reopened.enable(True)
    assert review_queue.allowance(reopened) == (0, 0)
    assert not lib.history() and digest(folder) == original
