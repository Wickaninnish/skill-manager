"""Validate all actual v1 RPC result shapes before exercising invalid replies."""

from copy import deepcopy

import pytest

from skill_manager.library.packages import inspect
from skill_manager.team.bundle import pack
from skill_manager.team.protocol import OPERATIONS, TeamError, encode_bundle, json_bytes, read_json
from skill_manager.team.registry import Registry
from skill_manager.team.responses import validate


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    base = tmp_path_factory.mktemp("synthetic_teams")
    db = Registry(base / "team")
    admin = db.create("Team", "Owner")["token"]
    captured = {}

    def call(op, *, token=admin, **fields):
        response = db.call(token, op, **fields)
        result = read_json(json_bytes(response))
        assert validate(result, op) is result
        captured[op] = result
        return result

    def action(op, row, **fields):
        return call(op, id=row["id"], revision=row["revision"], **fields)

    publisher = call("add_member", name="editor", role="publisher")
    changed = action("member", publisher["member"], role="publisher", active=True)
    token = action("rotate", changed["member"])["token"]
    team = call("snapshot")["team"]
    call(
        "suite",
        slug="weekly",
        cases=[{"kind": "manual", "value": "核对任务结果"}],
        revision=team["revision"],
    )
    path = base / "weekly"
    path.mkdir()
    (path / "SKILL.md").write_text(
        "---\nname: weekly\ndescription: prepare reports\n---\ncheck reports", encoding="utf8"
    )
    raw = encode_bundle(pack(path))
    digest = inspect(path).digest

    def submit(base, version):
        return call(
            "submit",
            token=token,
            bundle=raw,
            digest=digest,
            notes="weekly reports",
            version=version,
            base=base,
        )["release"]

    def publish(row):
        current = action("evaluate", row)["release"]
        done = action("attest", current, index=0, passed=True, comment="checked")["release"]
        result = action("review", done, approve=True, comment="approved")["release"]
        return result

    first = publish(submit(0, "v1"))
    second = publish(submit(first["id"], "v2"))
    current = call("detail", id=first["id"])["release"]
    action("promote", current, base=second["id"], comment="rollback")
    old = call("detail", id=second["id"])["release"]
    action("retire", old, comment="retired")
    action("withdraw", submit(first["id"], "v3"), token=token, comment="")
    call("history", slug="weekly")
    call("inspect", id=first["id"], digest=digest)
    call("download", id=first["id"], digest=digest)
    call("detail", id=first["id"])
    call("audit")
    call("snapshot")
    assert set(captured) == OPERATIONS
    return captured


def invalid(value, op):
    with pytest.raises(TeamError) as error:
        validate(value, op)
    assert error.value.status == 502 and "PRIVATE-DATA" not in str(error.value)


@pytest.mark.parametrize("op", sorted(OPERATIONS))
def test_each_operation_requires_its_own_typed_result(samples, op):
    result = samples[op]
    assert validate(result, op) is result
    invalid(None, op)
    invalid({"team_id": result["team_id"]}, op)
    invalid(dict(result, error="PRIVATE-DATA"), op)
    for key in result:
        invalid({k: v for k, v in result.items() if k != key}, op)


@pytest.mark.parametrize(
    "op,path,bad",
    [
        ("snapshot", ("team", "name"), ["x"]),
        ("snapshot", ("team", "id"), "0" * 32),
        ("snapshot", ("team", "revision"), True),
        ("snapshot", ("me", "role"), []),
        ("snapshot", ("me", "role"), "OWNER"),
        ("snapshot", ("me", "active"), "false"),
        ("snapshot", ("me", "active"), False),
        ("snapshot", ("me", "has_token"), False),
        ("snapshot", ("members", 0, "role"), {}),
        ("snapshot", ("members", 0, "revision"), -1),
        ("snapshot", ("suites", "weekly", 0, "kind"), "unknown"),
        ("snapshot", ("suites", "weekly", 0, "value"), "long" * 80),
        ("snapshot", ("releases", 0), None),
        ("snapshot", ("releases", 0, "slug"), "../weekly"),
        ("snapshot", ("releases", 0, "created"), 2**62),
        ("snapshot", ("releases", 0, "state"), ["published"]),
        ("snapshot", ("releases", 0, "author_id"), 0),
        ("snapshot", ("releases", 0, "version"), "v" * 65),
        ("snapshot", ("releases", 0, "current"), True),
        ("snapshot", ("audit", 0, "at"), 2**62),
        ("snapshot", ("audit", 0, "action"), []),
        ("audit", ("next_before",), 1),
        ("audit", ("audit", 0, "actor"), "\ud800"),
        ("history", ("next_before",), -1),
        ("history", ("releases", 0, "digest"), "PRIVATE-DATA"),
        ("history", ("releases", 0, "name"), "bad\x00name"),
        ("download", ("release", "state"), "retired"),
        ("download", ("bundle",), "invalid-base64"),
        ("inspect", ("bundle",), []),
        ("member", ("member", "active"), 1),
        ("add_member", ("token",), "x" * 42),
        ("rotate", ("token",), "x" * 42 + "!"),
        ("rotate", ("member", "has_token"), False),
        ("suite", ("cases", 0, "kind"), {}),
        ("suite", ("cases", 0, "value"), ""),
        ("submit", ("release", "passed"), 1),
        ("evaluate", ("release", "checks"), 10000),
        ("attest", ("release", "waiting"), 99),
        ("review", ("release", "state"), "pending"),
        ("withdraw", ("release", "state"), "published"),
        ("retire", ("release", "id"), False),
        ("promote", ("release", "failed"), True),
        ("detail", ("files", 0, "path"), "../SKILL.md"),
        ("detail", ("files", 0, "size"), -1),
        ("detail", ("files", 0, "sha256"), 1),
        ("detail", ("decision_count",), 1),
        ("detail", ("decisions", 0, "action"), "incorrect"),
        ("detail", ("decisions", 0, "at"), -1),
        ("detail", ("attestations", 0, "passed"), False),
        ("detail", ("attestations", 0, "index"), 50),
        ("detail", ("attestations", 0, "comment"), ""),
        ("detail", ("attestations",), []),
        ("detail", ("results", 0, "passed"), False),
        ("detail", ("cases",), []),
        ("detail", ("approval", "decision", "action"), "promote"),
        ("detail", ("approval", "decision", "actor"), "PRIVATE-DATA"),
        ("detail", ("approval", "report", "suite_revision"), -1),
        ("detail", ("approval", "report", "results", 0, "passed"), False),
        ("detail", ("approval", "report", "attestations"), []),
        ("detail", ("approval", "report", "evaluation"), True),
        ("detail", ("reevaluation", "decision", "comment"), "PRIVATE-DATA"),
        ("detail", ("reevaluation", "evaluation"), 0),
        ("detail", ("reevaluation",), None),
    ],
)
def test_reject_wrong_types_invalid_states_unrepresentable_dates_and_missing_evidence(
    samples, op, path, bad
):
    result = deepcopy(samples[op])
    target = result
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = bad
    invalid(result, op)


def test_client_rejects_unknown_ops_and_excessive_or_conflicting_rows(samples):
    invalid(samples["snapshot"], "recover_admin")
    invalid(samples["snapshot"], [])
    for op, key, count in [
        ("snapshot", "members", 513),
        ("history", "releases", 51),
        ("suite", "cases", 51),
        ("detail", "files", 513),
        ("audit", "audit", 51),
    ]:
        result = deepcopy(samples[op])
        result[key] = [result[key][0]] * count
        invalid(result, op)
    history = deepcopy(samples["history"])
    first = next(x for x in history["releases"] if x["current"])
    history["releases"].insert(0, dict(first, id=800))
    invalid(history, "history")


def test_permission_metadata_and_unconfirmed_records_cannot_bypass_evidence_checks(samples):
    record = deepcopy(samples["detail"])
    for bad in (False, 0, -1, 0o020, 0o755, "111"):
        record["files"][0]["execute"] = bad
        invalid(record, "detail")
    record["files"][0]["execute"] = 0o111
    assert validate(record, "detail") == record
    record["approval"]["legacy_attempts"] = []
    invalid(record, "detail")
    record["approval"]["report"] = None
    assert validate(record, "detail") == record
    record["approval"]["legacy_attempts"] = [{"task": "PRIVATE-DATA"}]
    invalid(record, "detail")
