"""Bounds and attribution for synthetic local event streams."""

import json
import threading
from io import BytesIO

import pytest

from skill_manager.library import rollout
from skill_manager.library.codex_history import evidence_for
from skill_manager.library.skill_commands import check_signals


def line(kind, record="event_msg", **fields):
    payload = dict(type=kind, **fields)
    return (json.dumps(dict(timestamp="test", type=record, payload=payload)) + "\n").encode()


def turn(name, *records):
    return (
        line("task_started", turn_id=name) + b"".join(records) + line("task_complete", turn_id=name)
    )


def read(raw, *allowed):
    return rollout.extract(BytesIO(raw), set(allowed), threading.Event())


def usage(total, last, cached=0, **fields):
    return line(
        "token_count",
        info=dict(
            total_token_usage=dict(total_tokens=total),
            last_token_usage=dict(total_tokens=last, cached_input_tokens=cached),
        ),
        **fields,
    )


def completed(key="one", code=0, status="completed", **fields):
    return line(
        "item_completed",
        item=dict(
            type="CommandExecution",
            id=key,
            status=status,
            exit_code=code,
            command=["pytest", "-q"],
            **fields,
        ),
    )


def test_selected_counters_do_not_depend_on_which_other_turns_are_imported():
    previous = usage(500, 500, 202)
    second = usage(700, 200, 95)
    raw = turn("old", previous) + turn("new", previous, second, second, usage(800, 100, 3))
    subset = read(raw, "new")
    both = read(raw, "old", "new")
    assert set(subset) == {"new"} and subset["new"] == both["new"]
    assert subset["new"]["tokens"] == 300 and subset["new"]["cached_input"] == 98
    assert both["old"]["tokens"] == 500
    echoed = read(turn("old", previous) + turn("new", previous), "new")
    assert echoed["new"]["tokens"] == 0 and echoed["new"].get("cached_input") is None


def test_different_turn_id_cannot_consume_or_duplicate_current_usage():
    data = turn("new", usage(500, 500, turn_id="other"), usage(500, 250, 25))
    assert read(data, "new")["new"]["tokens"] == 250


@pytest.mark.parametrize("code", [None, 0, 1])
@pytest.mark.parametrize("failure_first", [False, True])
def test_failed_terminal_record_cannot_be_resurrected_by_a_duplicate(tmp_path, code, failure_first):
    success = line("exec_command_end", call_id="one", command="pytest -q", exit_code=0)
    failed = completed(code=code, status="failed")
    data = turn("t", failed + success if failure_first else success + failed)
    result = read(data, "t")["t"]
    assert result["complete"] and set(result["commands"]) == {"one"}
    items = rollout.merge_commands([], result["commands"])
    assert items[0]["status"] == "failed" and not check_signals(items)
    assert evidence_for(items, {}, tmp_path)[2] == 1


@pytest.mark.parametrize("fallback_first", [True, False])
def test_failed_call_output_also_wins_over_an_apparently_successful_event(fallback_first):
    start = line(
        "function_call",
        "response_item",
        name="exec_command",
        call_id="one",
        arguments=json.dumps({"cmd": "pytest"}),
    )
    error = line("function_call_output", "response_item", call_id="one", output="Exit code: 1\n")
    data = turn("t", start, error + completed() if fallback_first else completed() + error)
    cmd = read(data, "t")["t"]["commands"]["one"]
    assert cmd["exitCode"] == 1 and cmd["status"] == "failed"


@pytest.mark.parametrize("position", ["first", "last", "local"])
def test_repeated_host_items_do_not_outvote_a_failed_call(tmp_path, position):
    done = dict(
        type="commandExecution", id="same", command="pytest", status="completed", exitCode=0
    )
    failed = dict(done, success=False)
    items = [failed if position == "first" else done, failed if position == "last" else done]
    supplement = {"same": rollout.command("pytest", 1, "", [])} if position == "local" else {}
    merged = rollout.merge_commands(items, supplement)
    assert len(merged) == 1 and not check_signals(merged)
    assert evidence_for(merged, {}, tmp_path)[2] == 1
    distinct = rollout.merge_commands([*items, dict(done, id="other")], supplement)
    assert len(distinct) == 2 and check_signals(distinct)


def test_local_failure_flag_takes_precedence_over_zero_exit_status():
    events = read(turn("a", completed(success=False)), "a")
    assert events["a"]["commands"]["one"]["status"] == "failed"


def test_oversized_command_marks_only_affected_turn_incomplete():
    large = completed(key="huge", aggregated_output="x" * rollout.MAX_LINE)
    raw = turn("a", completed("before"), large, completed("after")) + turn("b", completed())
    result = read(raw, "a", "b")
    assert result["a"]["complete"] is False
    assert set(result["a"]["commands"]) == {"before", "after"}
    assert result["b"]["complete"] and "one" in result["b"]["commands"]


@pytest.mark.parametrize(
    "record, kind",
    [
        ("response_item", "message"),
        ("response_item", "reasoning"),
        ("event_msg", "agent_message"),
        ("event_msg", "user_message"),
    ],
)
def test_oversized_ordinary_messages_do_not_lose_commands(monkeypatch, record, kind):
    monkeypatch.setattr(rollout, "MAX_LINE", 384)
    giant = line(kind, record, text="private text" * 200)
    raw = turn("a", completed("before"), giant, completed("after"))
    result = read(raw, "a")["a"]
    assert result["complete"] and set(result["commands"]) == {"before", "after"}
    assert "private text" not in str(result)


def test_oversized_unknown_data_cannot_join_ambiguous_command_to_prior_turn(monkeypatch):
    monkeypatch.setattr(rollout, "MAX_LINE", 384)
    skipped = line("task_started", turn_id="other", information="z" * 2000)
    raw = turn("a", completed("before"), skipped, completed("wrong")) + turn("b", completed())
    result = read(raw, "a", "b")
    assert not result["a"]["complete"] and set(result["a"]["commands"]) == {"before"}
    assert result["b"]["complete"] and set(result["b"]["commands"]) == {"one"}


def test_oversized_completed_message_does_not_obscure_a_valid_command(monkeypatch):
    monkeypatch.setattr(rollout, "MAX_LINE", 384)
    giant = line(
        "item_completed",
        thread_id="thread",
        turn_id="a",
        item={"type": "AgentMessage", "text": "large text" * 300},
    )
    raw = turn("a", giant, completed())
    result = read(raw, "a")["a"]
    assert result["complete"] and set(result["commands"]) == {"one"}


def test_malformed_turn_boundary_and_old_counter_cannot_contaminate_another_turn():
    damaged = b'{"type":"turn_context","payload":null}\n'
    raw = (
        turn("old", line("token_count", info={"last_token_usage": ["not a dict"]}))
        + turn("a", completed("valid"), damaged, completed("wrong"))
        + turn("b", completed("new"))
    )
    result = read(raw, "a", "b")
    assert not result["a"]["complete"] and set(result["a"]["commands"]) == {"valid"}
    assert result["b"]["complete"] and set(result["b"]["commands"]) == {"new"}


@pytest.mark.parametrize(
    "invalid",
    [
        line("item_completed", item=["broken"]),
        completed("broken", parsed_cmd=[None]),
        completed(["broken"]),
        completed("broken", status=["bad"]),
        completed("broken", cwd=["bad"]),
        line(["broken"]),
    ],
)
def test_damaged_record_does_not_discard_evidence_for_other_turns(invalid):
    raw = (
        turn("old", completed("first"))
        + turn("new", completed("before"), invalid)
        + turn("last", completed("next"))
    )
    result = read(raw, "old", "new", "last")
    assert result["old"]["complete"] and set(result["old"]["commands"]) == {"first"}
    assert not result["new"]["complete"] and set(result["new"]["commands"]) == {"before"}
    assert result["last"]["complete"] and set(result["last"]["commands"]) == {"next"}


@pytest.mark.parametrize("kind", ["task_complete", "turn_aborted"])
def test_late_termination_for_another_turn_does_not_finish_the_selected_turn(kind):
    raw = turn("new", completed("before"), line(kind, turn_id="old"), completed("after"))
    result = read(raw, "new")["new"]
    assert result["complete"] and set(result["commands"]) == {"before", "after"}


def test_limit_and_cancellation_still_bound_large_records(monkeypatch):
    monkeypatch.setattr(rollout, "MAX_LINE", 384)
    monkeypatch.setattr(rollout, "MAX_SPAN", 1500)
    data = BytesIO(turn("a", completed(), completed("huge", aggregated_output="x" * 6000)))
    result = rollout.extract(data, {"a"}, threading.Event())
    assert not result["a"]["complete"] and data.tell() <= rollout.MAX_SPAN
    data.seek(0)
    cancel = threading.Event()
    cancel.set()
    assert not rollout.extract(data, {"a"}, cancel) and not data.tell()
