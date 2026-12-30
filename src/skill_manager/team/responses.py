"""Validate untrusted RPC responses before any value reaches a desktop control."""

from __future__ import annotations

import re
from datetime import datetime

from .bundle import CASE_NAMES, MAX_CASES, MAX_ENTRIES, MAX_EXPANDED
from .protocol import MAX_BUNDLE, OPERATIONS, ROLES, STATES, TOKEN, TeamError, decode_bundle

TEAM_ID = re.compile(r"[0-9a-f]{32}")
DIGEST = re.compile(r"[0-9a-f]{64}")
SLUG = re.compile(r"[\w.-]{1,160}")
CONTROLS = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)
RELEASE = """id slug name version description package_version digest author author_id created
             notes reviewer comment change_comment state current revision passed checks failed case_count waiting"""
MEMBER = "id name role active revision has_token"
DECISIONS = {"approve", "reject", "withdraw", "promote", "retire"}
ACTIONS = OPERATIONS | {"create", "recover_admin", "restore"}
RESULT_STATES = {
    "submit": {"pending"},
    "evaluate": {"pending"},
    "attest": {"pending"},
    "review": {"published", "rejected"},
    "withdraw": {"withdrawn"},
    "promote": {"published"},
    "retire": {"retired"},
    "download": {"published"},
    "inspect": STATES,
    "detail": STATES,
}


def _require(condition):
    if not condition:
        raise ValueError()


def _record(value, keys):
    _require(isinstance(value, dict) and value.keys() == set(keys.split()))


def _text(value, limit, *, optional=False):
    _require(isinstance(value, str) and len(value) <= limit and not CONTROLS.search(value))
    _require(optional or value.strip())


def _number(value, minimum=1, maximum=2**63 - 1):
    _require(type(value) is int and minimum <= value <= maximum)


def _stamp(value):
    _number(value, 0)
    # Use the same platform conversion as the view, including Windows' range.
    datetime.fromtimestamp(value)


def _sequence(values, limit, checker):
    _require(isinstance(values, list) and len(values) <= limit)
    for value in values:
        checker(value)


def _newest_first(values):
    _require(all(a["id"] > b["id"] for a, b in zip(values, values[1:])))


def _slug(value):
    _require(
        isinstance(value, str) and SLUG.fullmatch(value) and value.lower().strip(".-") == value
    )


def _member(m):
    _record(m, MEMBER)
    _number(m["id"])
    _number(m["revision"])
    _text(m["name"], 64)
    _require(m["role"] in ROLES)
    _require(type(m["active"]) is bool and type(m["has_token"]) is bool)
    _require(m["active"] or not m["has_token"])


def _case(case):
    _record(case, "kind value")
    _require(case["kind"] in CASE_NAMES)
    _text(case["value"], 300)


def _event(event):
    _record(event, "id at actor action subject detail")
    _number(event["id"])
    _stamp(event["at"])
    _text(event["actor"], 64)
    _require(event["action"] in ACTIONS)
    _text(event["subject"], 200)
    _text(event["detail"], 512)


def _decision(event):
    _record(event, "at actor action comment")
    _stamp(event["at"])
    _text(event["actor"], 64)
    _require(event["action"] in DECISIONS)
    _text(event["comment"], 1000, optional=event["action"] == "withdraw")


def _release(r):
    _record(r, RELEASE)
    for k in ("id", "author_id", "revision"):
        _number(r[k])
    _stamp(r["created"])
    _slug(r["slug"])
    _require(DIGEST.fullmatch(r["digest"]))
    _text(r["name"], 160)
    _text(r["author"], 64)
    _text(r["version"], 64)
    _text(r["description"], 1024, optional=True)
    _text(r["package_version"], 80, optional=True)
    _text(r["notes"], 1000)
    _text(r["reviewer"], 64, optional=True)
    _text(r["comment"], 1000, optional=True)
    _text(r["change_comment"], 1000, optional=True)
    _require(r["state"] in STATES)
    _require(type(r["current"]) is bool and type(r["passed"]) is bool)
    _require(not r["current"] or r["state"] == "published")
    _require(r["state"] not in ("published", "retired") or r["passed"])
    _number(r["case_count"], 0, MAX_CASES)
    _number(r["checks"], 0, 128)
    _number(r["failed"], 0, r["checks"])
    _number(r["waiting"], 0, min(r["case_count"], r["failed"]))
    _require(not r["checks"] or r["checks"] == r["case_count"] + 3)
    _require(r["passed"] == (r["checks"] > 0 and not r["failed"]))


def _releases(rows, limit):
    _sequence(rows, limit, _release)
    _newest_first(rows)
    active = set()
    for row in rows:
        if row["current"] or row["state"] == "pending":
            key = (row["slug"], row["state"])
            _require(key not in active)
            active.add(key)


def _snapshot(result):
    _record(result, "team_id team me releases members suites audit")
    team, me = result["team"], result["me"]
    _record(team, "id name revision")
    _require(team["id"] == result["team_id"])
    _number(team["revision"])
    _text(team["name"], 64)
    _member(me)
    _require(me["active"] and me["has_token"])
    _sequence(result["members"], 512, _member)
    _newest_first(result["members"])
    _sequence(result["audit"], 50, _event)
    _newest_first(result["audit"])
    if me["role"] == "admin":
        _require(me in result["members"])
    else:
        _require(not result["members"] and not result["audit"])
    _releases(result["releases"], 256 * 4 + 100)
    suites = result["suites"]
    _require(isinstance(suites, dict) and len(suites) <= 256)
    for slug, cases in suites.items():
        _slug(slug)
        _sequence(cases, MAX_CASES, _case)


def _file(item):
    _record(item, "path size sha256" + (" execute" if "execute" in item else ""))
    if "execute" in item:
        _number(item["execute"], 1, 0o111)
        _require(not item["execute"] & ~0o111)
    path = item["path"]
    _text(path, 240)
    _require("\\" not in path and ":" not in path)
    _require(all(part not in ("", ".", "..") for part in path.split("/")))
    _number(item["size"], 0, MAX_EXPANDED)
    _require(DIGEST.fullmatch(item["sha256"]))


def _result(item):
    _record(item, "name passed detail")
    _text(item["name"], 160)
    _require(type(item["passed"]) is bool)
    _text(item["detail"], 1000, optional=True)


def _attestation(item):
    _record(item, "index passed at actor comment")
    _number(item["index"], 0, MAX_CASES - 1)
    _require(type(item["passed"]) is bool)
    _stamp(item["at"])
    _text(item["actor"], 64)
    _text(item["comment"], 1000)


def _evaluation(value, release=None):
    cases, results = value["cases"], value["results"]
    _sequence(cases, MAX_CASES, _case)
    _sequence(results, MAX_CASES + 3, _result)
    if release is None:
        _require(len(results) == len(cases) + 3 and all(r["passed"] for r in results))
    else:
        _require(len(cases) == release["case_count"] and len(results) == release["checks"])
        _require(sum(not r["passed"] for r in results) == release["failed"])
    _sequence(value["attestations"], MAX_CASES, _attestation)
    seen = set()
    for item in value["attestations"]:
        i = item["index"]
        _require(i not in seen and i < len(cases) and cases[i]["kind"] == "manual")
        _require(len(results) > i + 3 and results[i + 3]["passed"] == item["passed"])
        seen.add(i)
    for i, case in enumerate(cases):
        if case["kind"] == "manual" and results:
            _require(len(results) > i + 3 and (i in seen or not results[i + 3]["passed"]))
    pending = sum(case["kind"] == "manual" for case in cases) - len(seen) if results else 0
    _require((release["waiting"] if release else 0) == pending)


def _evidence(value):
    release, approval, latest = value["release"], value["approval"], value["reevaluation"]
    _require(release["state"] in ("published", "retired"))
    historical = "legacy_attempts" in approval
    _record(approval, "decision report" + (" legacy_attempts" if historical else ""))
    decision = approval["decision"]
    _decision(decision)
    _require(decision["action"] == "approve" and decision["actor"] == release["reviewer"])
    _require(decision["comment"] == release["comment"])
    log = value["decisions"]
    if value["decision_count"] <= len(log):
        _require(log and log[-1] == decision)
    promoted = next((entry for entry in log if entry["action"] == "promote"), None)
    if latest is not None:
        _record(latest, "decision evaluation suite_revision")
        _number(latest["evaluation"])
        _number(latest["suite_revision"], 0)
        _require(promoted is not None and latest["decision"] == promoted)
    else:
        _require(promoted is None)
    report = approval["report"]
    if report is None:
        # An old server may already have replaced the approval on its first rollback.
        _require(latest is not None)
        if historical:
            _sequence(approval["legacy_attempts"], MAX_CASES, _legacy_attempt)
        return
    _require(not historical)
    _record(report, "evaluation suite_revision cases results attestations")
    _number(report["evaluation"])
    _number(report["suite_revision"], 0)
    _evaluation(report)
    if latest is None:
        _require(all(report[key] == value[key] for key in ("cases", "results", "attestations")))
    else:
        for key in ("evaluation", "suite_revision"):
            _require(report[key] <= latest[key])


def _legacy_attempt(item):
    _record(item, "evaluation index task passed at actor comment")
    _number(item["evaluation"])
    _text(item["task"], 300)
    _attestation({k: v for k, v in item.items() if k not in {"evaluation", "task"}})


def _detail(value):
    keys = "team_id release files results cases decision_count decisions attestations"
    expanded = "approval" in value or "reevaluation" in value
    _record(value, keys + (" approval reevaluation" if expanded else ""))
    files = value["files"]
    _sequence(files, MAX_ENTRIES, _file)
    paths = {f["path"] for f in files}
    _require("SKILL.md" in paths and len(paths) == len(files))
    _require(sum(f["size"] for f in files) <= MAX_EXPANDED)
    _number(value["decision_count"], 0)
    _sequence(value["decisions"], 10, _decision)
    _require(len(value["decisions"]) == min(10, value["decision_count"]))
    _evaluation(value, value["release"])
    if expanded:
        _evidence(value)


def _page(value, op):
    field = "audit" if op == "audit" else "releases"
    _record(value, f"team_id {field} next_before")
    rows = value[field]
    if op == "history":
        _releases(rows, 50)
        _require(len({r["slug"] for r in rows}) <= 1)
    else:
        _sequence(rows, 50, _event)
        _newest_first(rows)
    before = value["next_before"]
    _number(before, 0)
    _require(not before or (len(rows) == 50 and before > 1 and before == rows[-1]["id"]))


def _validate(value, op):
    _require(op in OPERATIONS and isinstance(value, dict) and TEAM_ID.fullmatch(value["team_id"]))
    if op == "snapshot":
        _snapshot(value)
    elif op in ("audit", "history"):
        _page(value, op)
    elif op in ("add_member", "rotate", "member"):
        _member(value["member"])
        if op == "member":
            _record(value, "team_id member")
        else:
            _record(value, "team_id token member")
            _require(TOKEN.fullmatch(value["token"]) and value["member"]["has_token"])
    elif op == "suite":
        _record(value, "team_id cases")
        _sequence(value["cases"], MAX_CASES, _case)
    else:
        _release(value["release"])
        _require(value["release"]["state"] in RESULT_STATES[op])
        if op in ("review", "promote") and value["release"]["state"] == "published":
            _require(value["release"]["current"])
        if op == "detail":
            _detail(value)
        elif op in ("download", "inspect"):
            _record(value, "team_id release bundle")
            _require(
                isinstance(value["bundle"], str)
                and len(value["bundle"]) <= 4 * ((MAX_BUNDLE + 2) // 3)
            )
            decode_bundle(value["bundle"])
        else:
            _record(value, "team_id release")


def validate(value, op):
    """Accept a complete, typed v1 result only. Do not echo untrusted response data."""
    try:
        _validate(value, op)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise TeamError("团队服务返回的内容不完整或格式无效，请刷新并核对服务版本", 502) from None
    return value
