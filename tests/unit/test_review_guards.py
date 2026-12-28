"""Quota, scope and disclosure boundaries for a single review. No account access."""

import json
import threading
from dataclasses import replace

import pytest

from skill_manager.library import codex_review as cli
from skill_manager.library import review_log, review_queue
from skill_manager.library.codex_history import Reader
from skill_manager.library.experience import (
    HIDDEN,
    IMPROVE,
    READ,
    ROUTE,
    RULE,
    Evidence,
    Proposal,
    Task,
    brief,
)
from skill_manager.library.learning import Learning
from skill_manager.library.packages import LibraryError, inspect
from skill_manager.library.retrospective import prepare, safe, validate_result


def _quota(**snapshot):
    return {
        "ordinaryUsageAllowed": True,
        "rateLimits": {"limitId": "codex", "primary": {"usedPercent": 6}, **snapshot},
    }


def test_quota_is_not_part_of_history_and_supports_single_window_accounts():
    assert "account/rateLimits/read" not in Reader.allowed
    assert "hooks/list" not in cli._ReviewReader.allowed
    cli._require_quota(_quota(secondary=None))
    cli._require_quota(_quota(primary=None, secondary={"usedPercent": 0}))
    cli._require_quota(
        {
            **_quota(),
            "rateLimitsByLimitId": {
                "codex": _quota()["rateLimits"],
                "other": {"primary": {"usedPercent": 100}},
            },
        }
    )


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"rateLimits": {"primary": {"usedPercent": 0}}},
        {**_quota(), "ordinaryUsageAllowed": None},
        {**_quota(), "ordinaryUsageAllowed": 1},
        {**_quota(), "ordinaryUsageAllowed": False},
        {**_quota(), "rateLimitsByLimitId": []},
        {**_quota(), "rateLimitsByLimitId": {"codex": {"primary": {"usedPercent": 100}}}},
        _quota(limitId="other"),
        _quota(primary=None, secondary=None, credits={"hasCredits": True, "unlimited": True}),
        _quota(primary={"usedPercent": -5}),
        _quota(primary={"usedPercent": False}),
        _quota(primary={"usedPercent": "0"}),
        _quota(secondary={}),
        _quota(secondary={"usedPercent": 100}, credits={"hasCredits": True}),
        _quota(rateLimitReachedType="workspace_member_credits_depleted"),
        _quota(spendControlReached=True),
        _quota(individualLimit={"remainingPercent": 0}),
    ],
)
def test_never_infer_included_quota_from_paid_credits_or_incomplete_windows(response):
    with pytest.raises(cli.ReviewError) as error:
        cli._require_quota(response)
    assert error.value.code == "quota"


def test_quota_probe_respects_cancellation():
    cancel = threading.Event()

    class Slow:
        def call(self, method, params):
            assert method == "account/rateLimits/read"
            assert not params["supportsLunaReserve"]
            cancel.set()
            raise LibraryError("private network error")

    with pytest.raises(cli.ReviewError) as err:
        cli._Activity(cancel).quota(Slow())
    assert err.value.code == "cancelled" and "private" not in str(err.value)


@pytest.mark.parametrize("automatic,allowed", [(True, True), (False, "True"), (0, True)])
def test_parallel_override_requires_explicit_manual_grant(automatic, allowed):
    with pytest.raises(LibraryError, match="手动"):
        review_queue.analyze(None, None, None, None, automatic=automatic, allow_busy=allowed)


def test_manual_parallel_review_cancelled_during_save_rolls_back(tmp_path, monkeypatch):
    store = Learning(tmp_path, tmp_path)
    task = Task("thread", "turn", 101, "测试人工验收", "completed")
    store.ingest([task], {}, {}, store.settings(), "")
    packet = prepare(Proposal(RULE, task.title, "任务约定", "", [task.key]), store.tasks())
    cancel = threading.Event()
    save = review_log.save

    def cancel_during_save(*args):
        save(*args)
        cancel.set()

    def run(binary, prompt, token, *, schema, before_start, allow_busy):
        assert allow_busy is True and token is cancel
        before_start()
        return json.dumps(
            dict(
                decision="insufficient",
                reason="没有人工验收。",
                advice="",
                checks=[],
                paragraph=0,
                evidence=[],
            )
        )

    monkeypatch.setattr(cli, "run_review", run)
    monkeypatch.setattr(review_log, "save", cancel_during_save)
    with pytest.raises(LibraryError, match="已取消"):
        review_queue.analyze(store, "stub", packet, cancel, allow_busy=True)
    assert not review_queue.cached(store)
    assert not review_log.recent(store, [], {})
    assert not store.settings()["automatic"]


REFERENCE = ".agents/skills/impeccable/scripts/impeccable"
SECRET_TEXT = "请核验sk-proj-" + "X" * 55 + "并确认"


def _packet(tmp_path, extra):
    folder = tmp_path / "impeccable"
    scripts = folder / "scripts"
    scripts.mkdir(parents=True)
    for script in ("impeccable", "impeccable.cmd"):
        (scripts / script).write_bytes(b"local only")
    body = (
        "---\nname: impeccable\ndescription: 检查设计\n---\n"
        f"Use `{REFERENCE} shot`. On Windows use `{REFERENCE}.cmd`.\n\n"
        "检查界面可用性。\n\n" + extra
    )
    (folder / "SKILL.md").write_text(body, encoding="utf8")
    use = Evidence("impeccable", str(folder), READ)
    task = Task("thread", "turn", 101, "检查界面", "completed", [use])
    p = Proposal(IMPROVE, task.title, "", "", [task.key], use.name, use.path)
    return prepare(p, [task], inspect(folder).digest)


def test_verified_script_path_no_longer_blocks_other_prose_and_is_not_sent(tmp_path):
    packet = _packet(tmp_path, REFERENCE.replace(".agents", ".codex"))
    assert "检查界面可用性。" in packet.prompt
    assert "/scripts/" not in packet.prompt and "local only" not in packet.prompt
    assert brief(REFERENCE) == HIDDEN  # No exception for history, prompts or model responses.


@pytest.mark.parametrize(
    "text",
    [
        SECRET_TEXT,
        "请核验ghp_1234567890并确认",
        "请核验AKIA1234567890并确认",
        "请核验xoxb-1234567890并确认",
        "请核验eyJ1234567890并确认",
        "请核验" + "k" * 35 + "并确认",
        "请核验+" + "k" * 33 + "=并确认",
        "请核验password　sample并确认",
    ],
)
def test_chinese_adjacent_credentials_redacted(text):
    assert brief(text) == HIDDEN
    assert not safe(text)
    assert brief("请核验技能并确认") == "请核验技能并确认"


@pytest.mark.parametrize("value", ["192.168.1.1", "12345678901234567X"])
def test_chinese_adjacent_personal_data(value):
    text = "请核验" + value + "并确认"
    assert value not in brief(text)
    assert not safe(text)


def test_chinese_adjacent_secret_excluded_from_tasks_notes_and_model_output(tmp_path):
    store = Learning(tmp_path, tmp_path)
    task = Task("thread", "ok", 101, "检查界面", "completed")
    blocked = replace(task, turn="blocked", title=SECRET_TEXT)
    store.ingest([task, blocked], {}, {}, store.settings(), "")
    assert next(t for t in store.tasks() if t.key == blocked.key).title == HIDDEN
    with pytest.raises(LibraryError, match="敏感"):
        store.annotate(task.key, SECRET_TEXT)
    task.note = task.followup = SECRET_TEXT
    task.checks = [SECRET_TEXT]
    prop = Proposal(RULE, task.title, "", "", [task.key, blocked.key])
    packet = prepare(prop, [task, blocked])
    assert packet.ids == [task.key]
    assert "sk-proj-" not in packet.prompt
    raw = dict(
        decision="revise",
        reason="没有足够的验收记录",
        evidence=[1],
        paragraph=0,
        advice=SECRET_TEXT,
        checks=["确认采用后再写入"],
    )
    with pytest.raises(LibraryError, match="复盘结果"):
        validate_result(packet, json.dumps(raw))


def test_route_checks_live_skill_and_does_not_include_description_or_body(tmp_path):
    reviewed = _packet(tmp_path, "仅供优化技能的原始正文")
    p = replace(reviewed.proposal, kind=ROUTE)
    task = Task("thread", "turn", 101, p.trigger, "completed", [Evidence(p.name, p.path, READ)])
    packet = prepare(p, [task], reviewed.digest)
    assert not packet.blocks
    assert "技能描述" not in packet.data
    assert "检查设计" not in packet.prompt and "仅供优化技能" not in packet.prompt
    folder = tmp_path / "impeccable"
    (folder / "scripts" / "impeccable").write_bytes(b"new version")
    with pytest.raises(LibraryError, match="已变"):
        prepare(p, [task], reviewed.digest)
    (folder / "SKILL.md").write_text("---\nname: changed\n---\n", encoding="utf8")
    with pytest.raises(LibraryError, match="已变"):
        prepare(p, [task], inspect(folder).digest)
    with pytest.raises(LibraryError, match="安装来源"):
        prepare(p, [task])


@pytest.mark.parametrize(
    "extra",
    [
        SECRET_TEXT,
        "api-key: " + REFERENCE,
        "Bearer " + REFERENCE,
        REFERENCE + " api_key=not-for-transmission",
        REFERENCE + " sk-longsecretvalue",
        REFERENCE + " " + "X" * 40,
        REFERENCE + ".missing",
        REFERENCE + "/other",
        REFERENCE.replace("/impeccable/", "/other-skill/"),
        "prefix" + REFERENCE,
        "z" * 18 + "/" + "a" * 20,
    ],
)
def test_unknown_or_mixed_script_and_credential_references_stay_blocked(tmp_path, extra):
    with pytest.raises(LibraryError, match="密钥"):
        _packet(tmp_path, extra)
