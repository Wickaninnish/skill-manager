"""End-to-end team policy and real package checks, using only disposable storage."""

import hashlib
import json
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from skill_manager.library.packages import inspect
from skill_manager.team import bundle, registry
from skill_manager.team.protocol import MAX_RESPONSE, TeamError, decode_bundle, encode_bundle
from skill_manager.team.registry import Registry
from skill_manager.team.responses import validate


@contextmanager
def denied(*expected):
    with pytest.raises(TeamError) as error:
        yield
    assert error.value.status in expected


class Team:
    def __init__(self, root):
        self.root = root
        self.server = Registry(root / "团队数据 #1")
        assert not self.server.initialized() and not self.server.folder.exists()
        owner = self.server.create("技能管理", "Owner")
        self.team_id = owner["team_id"]
        self.tokens = {"admin": owner["token"]}
        self.people = {"admin": self.call("admin", "snapshot")["me"]}
        for role in ("publisher", "reviewer", "reader", "other"):
            result = self.call(
                "admin", "add_member", name=role, role=role if role != "other" else "publisher"
            )
            self.people[role] = result["member"]
            self.tokens[role] = result["token"]

    def call(self, who, op, **data):
        result = self.server.call(self.tokens[who], op, _team=self.team_id, **data)
        assert result["team_id"] == self.team_id
        assert validate(result, op) is result
        return result

    def action(self, who, op, row, **data):
        return self.call(who, op, id=row["id"], revision=row["revision"], **data)

    def payload(self, version="R1", base=0, *, name="weekly", body="Review weekly", notes="说明"):
        path = self.root / "author"
        path.mkdir(exist_ok=True)
        (path / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: weekly report\nversion: 1.3\n---\n{body}",
            encoding="utf8",
        )
        return dict(
            bundle=encode_bundle(bundle.pack(path)),
            digest=inspect(path).digest,
            version=version,
            notes=notes,
            base=base,
        )

    def submit(self, *args, who="publisher", **kwargs):
        return self.call(who, "submit", **self.payload(*args, **kwargs))["release"]

    def approve(self, row, who="reviewer"):
        return self.action(who, "review", row, approve=True, comment="核对通过")["release"]

    def released(self, *args, **kwargs):
        return self.approve(self.submit(*args, **kwargs))

    def get(self, row, who="admin"):
        return self.call(who, "detail", id=row["id"])["release"]

    def suite(self, value, slug="weekly"):
        rev = self.call("reviewer", "snapshot")["team"]["revision"]
        cases = [{"kind": "contains", "value": value}] if value else []
        return self.call("reviewer", "suite", slug=slug, cases=cases, revision=rev)


@pytest.fixture
def team(tmp_path):
    return Team(tmp_path)


def test_creation_and_credentials_are_persistent_without_plaintext_or_private_data(team):
    db = Registry(team.server.folder)
    assert db.initialized()
    with denied(409):
        db.create("other", "other")
    snap = db.call(team.tokens["admin"], "snapshot")
    assert snap["team"]["id"] == team.team_id and len(team.team_id) == 32
    assert len(snap["members"]) == 5 and len(set(team.tokens.values())) == 5
    assert [m["id"] for m in snap["members"]] == [5, 4, 3, 2, 1]
    assert not team.call("reader", "snapshot")["members"]
    assert not team.call("reader", "snapshot")["audit"]
    with closing(sqlite3.connect(db.db)) as conn:
        digests = {bytes(r[0]) for r in conn.execute("SELECT token_hash FROM members")}
    stored = db.db.read_bytes()
    for token in team.tokens.values():
        assert len(token) == 43 and token not in json.dumps(snap)
        assert token.encode() not in stored and hashlib.sha256(token.encode()).digest() in digests
    with denied(409):
        db.call(team.tokens["reader"], "snapshot", _team="Other")
    with denied(401):
        db.call("invalid", "snapshot")
    with denied(401):
        db.call(team.tokens["admin"] + " ", "snapshot")


@pytest.mark.parametrize(
    "op", ["create", "initialized", "recover_admin", "_access", "_connection", "__dict__", "x", []]
)
def test_only_declared_rpcs_are_callable(team, op):
    with denied(404):
        team.call("admin", op)


@pytest.mark.parametrize(
    "op,data",
    [
        ("audit", {"before": True}),
        ("snapshot", {"role": "admin"}),
        ("rotate", {"id": 1}),
        ("rotate", {"id": -1, "revision": 1}),
        ("member", {"id": 2, "revision": 1, "role": "admin", "active": 1}),
        ("history", {"slug": "../a"}),
        ("detail", {"id": 2**80}),
        ("detail", {"id": "1"}),
        ("add_member", {"name": "same\nline", "role": "reader"}),
        ("add_member", {"name": "x" * 65, "role": "reader"}),
        ("add_member", {"name": "bad", "role": []}),
        ("review", {"id": 1, "revision": 1, "approve": 1, "comment": "ok"}),
        ("review", {"id": 1, "revision": 1, "approve": True, "comment": ""}),
        ("retire", {"id": 1, "revision": 1, "comment": "\t"}),
        ("promote", {"id": 1, "revision": 1, "base": 0, "comment": "x" * 1001}),
    ],
)
def test_invalid_input_does_not_mutate_the_team(team, op, data):
    snapshot = team.call("admin", "snapshot")
    with denied(400):
        team.call("admin", op, **data)
    assert snapshot == team.call("admin", "snapshot")


def test_token_rotation_disabling_and_recovery_are_revision_checked(team):
    reader = team.people["reader"]
    first = team.tokens["reader"]
    changed = team.action("admin", "rotate", reader)
    assert changed["token"] != first
    with denied(401):
        team.call("reader", "snapshot")
    with denied(409):
        team.action("admin", "rotate", reader)
    team.tokens["reader"] = changed["token"]
    assert team.call("reader", "snapshot")["me"] == changed["member"]
    disabled = team.action("admin", "member", changed["member"], role="admin", active=False)[
        "member"
    ]
    assert not disabled["active"] and not disabled["has_token"]
    with denied(401):
        team.call("reader", "snapshot")
    with denied(409):
        team.action("admin", "rotate", disabled)
    with denied(404):
        team.server.recover_admin(disabled["name"])
    active = team.action("admin", "member", disabled, role="reader", active=True)["member"]
    assert active["active"] and not active["has_token"]
    with denied(401):
        team.call("reader", "snapshot")
    with denied(404):
        team.server.recover_admin("reader")
    team.tokens["reader"] = team.action("admin", "rotate", active)["token"]
    assert team.call("reader", "snapshot")["me"]["has_token"]
    for name in ("owner", "Owner ", "Owner\n"):
        with denied(400, 404):
            team.server.recover_admin(name)
    recovered = team.server.recover_admin("Owner")
    with denied(401):
        team.call("admin", "snapshot")
    team.tokens["admin"] = recovered["token"]
    assert team.call("admin", "audit")["audit"][0]["action"] == "recover_admin"
    assert recovered["member"]["revision"] == 2


def test_duplicate_member_names_and_self_governance_are_rejected(team):
    for name in ("owner", "ＯＷＮＥＲ", " Publisher "):
        with denied(409):
            team.call("admin", "add_member", name=name, role="reader")
    for active in (True, False):
        with denied(403):
            team.action("admin", "member", team.people["admin"], role="reader", active=active)
    assert team.call("admin", "snapshot")["me"]["active"]


def test_private_drafts_do_not_escape_through_suites_details_or_list_pages(team):
    team.suite("private draft case", slug="hidden")
    team.suite("unsubmitted", slug="not-submitted")
    draft = team.submit(name="hidden")
    for who in ("reader", "other"):
        snap = team.call(who, "snapshot")
        assert not snap["releases"] and not snap["suites"]
        assert not team.call(who, "history", slug="hidden")["releases"]
        for op in ("detail", "download", "inspect"):
            extra = {} if op == "detail" else {"digest": draft["digest"]}
            with denied(404):
                team.call(who, op, id=draft["id"], **extra)
    assert set(team.call("publisher", "snapshot")["suites"]) == {"hidden"}
    assert set(team.call("reviewer", "snapshot")["suites"]) == {"hidden", "not-submitted"}
    assert draft["state"] == "pending" and not draft["passed"] and draft["failed"] == 1
    for who in ("admin", "publisher", "reviewer"):
        response = team.call(who, "inspect", id=draft["id"], digest=draft["digest"])
        assert decode_bundle(response["bundle"]) == bundle.pack(team.root / "author")
        with denied(403):
            team.call(who, "download", id=draft["id"], digest=draft["digest"])
    with denied(409):
        team.approve(draft)
    rejected = team.action("reviewer", "review", draft, approve=False, comment="缺少测试要求")[
        "release"
    ]
    assert rejected["state"] == "rejected" and not team.call("reader", "snapshot")["suites"]
    with denied(409):
        team.submit("ｒ１", name="hidden")
    another = team.submit("R2", name="hidden")
    with denied(403):
        team.action("reviewer", "withdraw", another, comment="")
    withdrawn = team.action("publisher", "withdraw", another, comment="")["release"]
    assert withdrawn["state"] == "withdrawn"
    with denied(409):
        team.approve(withdrawn)


@pytest.mark.parametrize("who", ["publisher", "reader", "reviewer"])
def test_no_role_can_bypass_the_operation_allowlist(team, who):
    for op in ("add_member", "member", "rotate", "retire", "promote", "audit"):
        with denied(403):
            team.call(who, op)
    if who != "reviewer":
        for op in ("review", "evaluate", "suite"):
            with denied(403):
                team.call(who, op)
    if who != "publisher":
        with denied(403):
            team.call(who, "submit")
    draft = team.submit(who="admin")
    for approve in (True, False):
        with denied(403):
            team.action("admin", "review", draft, approve=approve, comment="自审")
    assert team.approve(draft)["current"]


def test_changing_a_suite_invalidates_approvals_and_rechecks_against_current_rules(team):
    draft = team.submit()
    assert draft["checks"] == 3 and draft["passed"]
    old_rev = team.call("admin", "snapshot")["team"]["revision"]
    team.suite("missing")
    with denied(409):
        team.call("reviewer", "suite", slug="weekly", revision=old_rev, cases=[])
    pending = team.get(draft)
    assert pending["revision"] > draft["revision"] and not pending["passed"]
    assert pending["case_count"] == 1 and pending["checks"] == 0
    assert not team.call("reviewer", "detail", id=draft["id"])["results"]
    for row in (draft, pending):
        with denied(409):
            team.approve(row)
    failed = team.action("reviewer", "evaluate", pending)["release"]
    assert failed["checks"] == 4 and failed["failed"] == 1
    with denied(409):
        team.approve(failed)
    team.suite("Review weekly")
    evaluated = team.action("admin", "evaluate", team.get(failed))["release"]
    assert evaluated["checks"] == 4 and evaluated["passed"]
    release = team.approve(evaluated)
    assert release["current"] and release["package_version"] == "1.3"
    for op in ("evaluate", "withdraw"):
        with denied(409):
            team.action("admin", op, release, **({"comment": ""} if op == "withdraw" else {}))
    team.suite("new rule")
    detail = team.call("reader", "detail", id=release["id"])
    assert detail["cases"][0]["value"] == "Review weekly"
    assert detail["results"][-1]["passed"]
    assert detail["decision_count"] == 1 and detail["decisions"][0]["action"] == "approve"
    assert list(detail["files"][0]) == ["path", "size", "sha256"]
    assert detail["files"][0]["path"] == "SKILL.md"
    assert not {"files", "results", "bundle", "cases"}.intersection(
        team.call("reader", "snapshot")["releases"][0]
    )


def test_outdated_or_mutated_packages_and_competing_names_do_not_publish(team):
    payload = team.payload()
    with denied(409):
        team.call("publisher", "submit", **dict(payload, digest="0" * 64))
    with denied(400):
        team.call("publisher", "submit", **dict(payload, bundle="garbage"))
    for changes in (dict(notes=""), dict(version=""), dict(version="x" * 65), dict(base=True)):
        with denied(400):
            team.call("publisher", "submit", **dict(payload, **changes))
    first = team.submit(name="weekly report")
    with denied(409):
        team.submit("R2", name="weekly report")
    released = team.approve(first)
    with denied(409):
        team.submit("R2", name="weekly report")
    with denied(409):
        team.submit("R2", base=released["id"], name="weekly-report")
    with denied(409):
        team.submit("r1", base=released["id"], name="weekly report")
    latest = team.submit("R2", base=released["id"], name="weekly report")
    assert latest["state"] == "pending"
    with denied(409):
        team.call("reader", "download", id=released["id"], digest="0" * 64)
    with closing(sqlite3.connect(team.server.db)) as db, db:
        db.execute("UPDATE artifacts SET data=?", (b"altered",))
    with denied(409):
        team.call("reader", "download", id=released["id"], digest=released["digest"])
    with denied(409):
        team.approve(latest)


def test_rollback_reassesses_the_intended_package_and_preserves_original_decisions(team):
    older = team.released(body="first approved")
    newer = team.released("R2", base=older["id"], body="second approved")
    other = team.submit("R3", base=newer["id"])
    assert team.get(older)["state"] == "published" and not team.get(older)["current"]
    fetch = team.call("reader", "download", id=older["id"], digest=older["digest"])
    assert decode_bundle(fetch["bundle"])
    with denied(409):
        team.action("admin", "promote", older, base=newer["id"], comment="旧行")
    team.suite("second approved")
    with denied(409):
        team.action("admin", "promote", team.get(older), base=newer["id"], comment="未通过")
    assert (
        team.get(newer)["current"]
        and len(team.call("admin", "detail", id=older["id"])["decisions"]) == 1
    )
    team.suite("approved")
    with denied(409):
        team.action("admin", "promote", team.get(older), base=0, comment="过期")
    current = team.action(
        "admin", "promote", team.get(older), base=newer["id"], comment="恢复旧版"
    )["release"]
    assert current["current"] and current["checks"] == 4 and current["passed"]
    assert current["reviewer"] == "reviewer" and current["comment"] == "核对通过"
    assert current["change_comment"] == "恢复旧版"
    assert not team.get(newer)["current"]
    # A -> B -> A must not make a stale pending submission eligible again.
    team.action("admin", "promote", team.get(newer), base=older["id"], comment="切回新版")
    with denied(409):
        team.action("reviewer", "evaluate", team.get(other))
    with denied(409):
        team.approve(team.get(other))
    team.action("admin", "withdraw", team.get(other), comment="需要重新提交")
    retired = team.action("admin", "retire", team.get(older), comment="旧版下架")["release"]
    assert retired["state"] == "retired" and not retired["current"]
    assert team.get(newer)["current"]
    detail = team.call("reader", "detail", id=retired["id"])
    assert [d["action"] for d in detail["decisions"]] == ["retire", "promote", "approve"]
    assert detail["decision_count"] == 3
    assert detail["decisions"][1]["comment"] == "恢复旧版"
    for who in ("admin", "reader", "publisher", "reviewer"):
        with denied(403):
            team.call(who, "download", id=retired["id"], digest=retired["digest"])
    with denied(403):
        team.call("reader", "inspect", id=retired["id"], digest=retired["digest"])
    with denied(409):
        team.action("admin", "promote", retired, base=newer["id"], comment="不再可用")
    team.action("admin", "retire", team.get(newer), comment="当前下架")
    assert not any(row["current"] for row in team.call("reader", "snapshot")["releases"])
    assert team.submit("R4", base=0)["state"] == "pending"


def test_metadata_bounds_and_audit_never_capture_notes_bodies_or_credentials(team):
    secret = team.tokens["reader"]
    for text in (secret, str(team.root / "private.txt"), "password=real-example-secret"):
        with denied(400) as _:
            team.submit(notes=text)
    raw = "PRIVATE-MARKER-" + "长" * 970
    released = team.released(notes=raw, body="intentionally-private-body")
    assert team.call("reader", "detail", id=released["id"])["release"]["notes"] == raw
    snap = team.call("admin", "snapshot")
    assert len(snap["releases"][0]["notes"]) == 320
    assert "intentionally-private-body" not in json.dumps(snap)
    assert "PRIVATE-MARKER" not in json.dumps(team.call("admin", "audit"))
    assert secret.encode() not in team.server.db.read_bytes()


def race(*jobs):
    start = Barrier(len(jobs))

    def run(job):
        start.wait(timeout=10)
        try:
            return job()
        except TeamError as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(run, jobs))


def test_simultaneous_creation_has_one_owner_even_across_instances(tmp_path):
    first, second = Registry(tmp_path / "new"), Registry(tmp_path / "new")
    results = race(lambda: first.create("team", "one"), lambda: second.create("team", "two"))
    assert results.count(409) == 1
    owner = next(r for r in results if isinstance(r, dict))
    current = first.call(owner["token"], "snapshot")
    assert current["team_id"] == owner["team_id"] and len(current["members"]) == 1
    assert len(current["audit"]) == 1


def test_simultaneous_reviewers_and_publishers_cannot_produce_two_current_releases(team):
    payload = team.payload()
    other = Registry(team.server.folder)
    results = race(
        lambda: team.call("publisher", "submit", **payload),
        lambda: other.call(team.tokens["other"], "submit", **dict(payload, version="R2")),
    )
    assert results.count(409) == 1
    row = next(r["release"] for r in results if isinstance(r, dict))
    results = race(lambda: team.approve(row), lambda: team.approve(row, "admin"))
    assert results.count(409) == 1
    assert team.get(row)["current"]
    assert team.call("admin", "detail", id=row["id"])["decision_count"] == 1
    assert [r["action"] for r in team.call("admin", "audit")["audit"]].count("review") == 1


def test_two_admins_cannot_remove_the_last_admin_or_reuse_a_stale_member_revision(team):
    one = team.people["admin"]
    two = team.action("admin", "member", team.people["other"], role="admin", active=True)["member"]
    results = race(
        lambda: team.action("admin", "member", two, role="reader", active=False),
        lambda: team.action("other", "member", one, role="reader", active=False),
    )
    assert results.count(401) == 1
    winner = "other" if results[0] == 401 else "admin"
    active = [
        m["id"]
        for m in team.call(winner, "snapshot")["members"]
        if m["role"] == "admin" and m["active"]
    ]
    assert active == [team.people[winner]["id"]]
    change = team.people["reader"]
    results = race(*[lambda: team.action(winner, "rotate", change) for _ in range(5)])
    assert results.count(409) == 4
    new = next(r for r in results if isinstance(r, dict))
    assert team.server.call(new["token"], "snapshot")["me"] == new["member"]


@pytest.mark.parametrize(
    "event,expected", [("disabled", 401), ("rotated", 401), ("demoted", 403), ("suite", 409)]
)
def test_cannot_commit_using_authority_or_rules_that_expired_during_evaluation(
    team, monkeypatch, event, expected
):
    payload = team.payload()
    entering, resume = Event(), Event()
    evaluate = bundle.evaluate

    def paused(folder, cases):
        entering.set()
        assert resume.wait(timeout=10)
        return evaluate(folder, cases)

    monkeypatch.setattr(bundle, "evaluate", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(team.call, "publisher", "submit", **payload)
        try:
            assert entering.wait(timeout=10)
            publisher = team.people["publisher"]
            if event == "suite":
                team.suite("rule changed during review")
            elif event == "rotated":
                team.action("admin", "rotate", publisher)
            else:
                team.action("admin", "member", publisher, role="reader", active=event != "disabled")
        finally:
            resume.set()
        with denied(expected):
            pending.result(timeout=10)
    snap = team.call("admin", "snapshot")
    assert not snap["releases"] and not any(r["action"] == "submit" for r in snap["audit"])


def test_repeated_decision_records_and_audit_paging_have_no_gaps(team):
    p = team.released()
    for _ in range(53):
        team.call("reader", "download", id=p["id"], digest=p["digest"])
    top = team.call("admin", "audit")
    assert len(top["audit"]) == 50 and top["next_before"] == top["audit"][-1]["id"]
    team.call("reader", "inspect", id=p["id"], digest=p["digest"])
    next_page = team.call("admin", "audit", before=top["next_before"])
    ids = [e["id"] for e in top["audit"] + next_page["audit"]]
    assert ids == list(range(ids[0], 0, -1)) and next_page["next_before"] == 0
    assert team.call("admin", "snapshot")["team"]["revision"] == 7
    q = team.released("R2", p["id"])
    for _ in range(10):
        for target, current in ((p, q), (q, p)):
            team.action("admin", "promote", team.get(target), base=current["id"], comment="调整")
    detail = team.call("reader", "detail", id=p["id"])
    assert detail["decision_count"] == 11 and len(detail["decisions"]) == 10


def test_release_history_pages_only_include_versions_visible_to_the_caller(team):
    payload = team.payload()
    published = team.released()
    for index in range(103):
        data = dict(payload, version=f"blocked-{index}", base=published["id"])
        row = team.call("publisher", "submit", **data)["release"]
        team.action("publisher", "withdraw", row, comment="")
    snap = team.call("admin", "snapshot")
    assert len(snap["releases"]) == 101 and snap["releases"][-1]["current"]
    rows = []
    before = 0
    while True:
        page = team.call("reviewer", "history", slug="weekly", before=before)
        rows.extend(page["releases"])
        if not (before := page["next_before"]):
            break
    assert [r["id"] for r in rows] == list(range(104, 0, -1))
    for who in ("reader", "other"):
        public = team.call(who, "history", slug="weekly")
        assert public["releases"] == [published] and public["next_before"] == 0


def test_missing_or_redirected_database_is_not_created_by_a_read_operation(tmp_path, monkeypatch):
    db = Registry(tmp_path / "container" / "private")
    assert not db.initialized()
    with denied(400):
        db.create("team", "")
    assert not db.folder.exists()
    with denied(409):
        db.call("X" * 43, "snapshot")
    assert not db.folder.exists()
    monkeypatch.setattr(registry, "linked", lambda path: path == db.folder.parent)
    with denied(503):
        db.create("team", "owner")
    assert not db.folder.exists()


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
@pytest.mark.parametrize("reparse", [False, True])
def test_team_database_refuses_linked_sqlite_files(tmp_path, monkeypatch, suffix, reparse):
    db = Registry(tmp_path / "service")
    db.folder.mkdir()
    target = db.db.with_name(db.db.name + suffix)
    target.write_bytes(b"untouched")
    original = Path.lstat

    def redirected(path):
        if path == target:
            return SimpleNamespace(
                st_mode=stat.S_IFREG,
                st_nlink=1 if reparse else 2,
                st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT if reparse else 0,
            )
        return original(path)

    monkeypatch.setattr(Path, "lstat", redirected)
    with denied(503):
        db.create("team", "owner")
    assert target.read_bytes() == b"untouched"


def test_registry_never_adopts_an_unrelated_sqlite_database(tmp_path):
    db = Registry(tmp_path)
    with closing(sqlite3.connect(db.db)) as conn, conn:
        conn.execute("CREATE TABLE existing (id INTEGER PRIMARY KEY)")
    before = db.db.read_bytes()
    assert not db.initialized()
    with denied(409):
        db.create("team", "owner")
    assert db.db.read_bytes() == before


def test_full_unicode_snapshot_remains_within_the_wire_budget(team):
    # Generate worst-width Unicode metadata directly, independent of disk ZIP I/O.
    from skill_manager.team.protocol import json_bytes

    char = "\U00010428"
    cases = [{"kind": "contains", "value": char * 296 + str(i)} for i in range(13)]
    rules = json_bytes(cases)
    assert len(rules) * registry.MAX_SKILLS < registry.MAX_SUITES_BYTES
    with closing(sqlite3.connect(team.server.db)) as db, db:
        db.executemany(
            "INSERT INTO members(name,name_key,role,active,revision) VALUES (?,?,'reader',1,1)",
            [(char * 60 + str(i), str(i)) for i in range(5, registry.MAX_MEMBERS)],
        )
        db.execute("UPDATE members SET name=? WHERE id IN (2,3)", (char * 64,))
        for i in range(registry.MAX_SKILLS):
            slug = char * 157 + f"{i:03d}"
            db.execute("INSERT INTO skills(slug,cases) VALUES (?,?)", (slug, rules.decode()))
            states = ["published", "pending", "retired", "retired"]
            if i == registry.MAX_SKILLS - 1:
                states += ["retired"] * 99
            for pos, state in enumerate(states):
                result = db.execute(
                    """INSERT INTO releases(slug,name,version,label,description,package_version,digest,
                    author_id,created,notes,reviewer_id,comment,change_comment,state,base,generation,
                    suite_rev,cases,results,passed,checks,failed,case_count)
                    VALUES (?,?,?,?,?,?,?,2,1798371761,?,3,?,?,?,0,0,0,'[]','[]',1,3,0,0)""",
                    (
                        slug,
                        slug,
                        char * 64,
                        str(pos),
                        char * 1024,
                        char * 80,
                        "0" * 64,
                        char * 1000,
                        char * 1000,
                        char * 1000,
                        state,
                    ),
                )
                if state == "published":
                    db.execute(
                        "UPDATE skills SET current_id=? WHERE slug=?", (result.lastrowid, slug)
                    )
    snap = team.call("admin", "snapshot")
    assert len(snap["members"]) == registry.MAX_MEMBERS
    assert len(snap["suites"]) == registry.MAX_SKILLS
    assert len(snap["releases"]) == registry.MAX_SKILLS * 4 + 98
    assert len(json_bytes(snap)) < MAX_RESPONSE
    with denied(409):
        team.call("admin", "add_member", name="extra member", role="reader")
    with denied(409):
        team.suite("extra", "overflow")


def manual_suite(team, text="核对任务 A 与预期结果"):
    rev = team.call("admin", "snapshot")["team"]["revision"]
    cases = [
        {"kind": "manual", "value": text},
        {"kind": "contains", "value": "weekly"},
        {"kind": "manual", "value": "核对任务 B 与预期结果"},
    ]
    team.call("reviewer", "suite", slug="weekly", cases=cases, revision=rev)


def attest(team, row, index, passed=True, who="reviewer", comment="已检查实际结果"):
    return team.action(who, "attest", row, index=index, passed=passed, comment=comment)["release"]


def test_each_manual_decision_is_revision_scoped_and_cannot_overwrite_a_static_check(team):
    manual_suite(team)
    draft = team.submit(who="admin")
    assert (draft["checks"], draft["failed"], draft["waiting"]) == (6, 2, 2)
    for who in ("admin", "reader", "publisher"):
        with denied(403):
            attest(team, draft, 0, who=who)
    for index in (1, 3, -1, True, 1.5):
        with denied(400):
            attest(team, draft, index)
    for comment in ("", "x" * 1001, "password=real-secret"):
        with denied(400):
            attest(team, draft, 0, comment=comment)
    with denied(400):
        attest(team, draft, 0, passed=1)
    with denied(409):
        team.approve(draft)
    first = attest(team, draft, 0, False, comment="任务不合格")
    assert first["failed"] == 2 and first["waiting"] == 1
    with denied(409):
        attest(team, draft, 2)
    one = attest(team, first, 2)
    assert one["failed"] == 1 and not one["waiting"]
    with denied(409):
        team.approve(one)
    both = attest(team, one, 0)
    assert both["passed"] and not both["waiting"] and not both["failed"]
    detail = team.call("admin", "detail", id=both["id"])
    assert [a["index"] for a in detail["attestations"]] == [0, 2]
    assert all(a["actor"] == "reviewer" and a["passed"] for a in detail["attestations"])
    assert all(detail["results"][i]["passed"] for i in [3, 4, 5])
    approved = team.approve(both)
    with denied(409):
        attest(team, approved, 0)
    events = [e for e in team.call("admin", "audit")["audit"] if e["action"] == "attest"]
    assert len(events) == 3 and "任务不合格" not in json.dumps(events, ensure_ascii=False)
    with closing(sqlite3.connect(team.server.db)) as db:
        assert (
            db.execute("SELECT comment FROM attestations ORDER BY id").fetchone()[0] == "任务不合格"
        )


def test_reassessment_and_changed_rules_never_reuse_superseded_manual_evidence(team):
    manual_suite(team)
    done = attest(team, attest(team, team.submit(), 2), 0)
    new = team.action("reviewer", "evaluate", done)["release"]
    assert new["waiting"] == new["failed"] == 2 and not new["passed"]
    assert not team.call("reviewer", "detail", id=new["id"])["attestations"]
    with denied(409):
        team.approve(new)
    changed = attest(team, new, 0)
    manual_suite(team, "changed")
    stale = team.get(changed)
    assert not stale["checks"] and not stale["waiting"]
    assert not team.call("reviewer", "detail", id=new["id"])["attestations"]
    for old in (changed, stale):
        with denied(409):
            attest(team, old, 2)
    current = team.action("reviewer", "evaluate", stale)["release"]
    assert current["waiting"] == 2
    with denied(409):
        team.approve(attest(team, current, 2))


def test_manual_rollback_preserves_only_same_revision_evidence_and_rechecks_packages(team):
    manual_suite(team)

    def publish(version, base):
        draft = team.submit(version, base)
        return team.approve(attest(team, attest(team, draft, 0), 2))

    first = publish("R1", 0)
    second = publish("R2", first["id"])
    target = team.get(first)
    report = team.call("reader", "detail", id=first["id"])
    promoted = team.action("admin", "promote", target, base=second["id"], comment="回退测试")[
        "release"
    ]
    assert promoted["current"] and promoted["passed"] and not promoted["waiting"]
    assert team.call("reader", "detail", id=first["id"])["attestations"] == report["attestations"]
    manual_suite(team, "changed")
    manual_suite(team)
    with denied(409):
        team.action(
            "admin", "promote", team.get(second), base=first["id"], comment="不能复用旧规则"
        )
    assert team.get(first)["current"] and not team.get(second)["current"]
    # Once all manual requirements are removed, fresh static checks suffice.
    team.suite("weekly")
    switched = team.action(
        "admin", "promote", team.get(second), base=first["id"], comment="新规则"
    )["release"]
    assert switched["passed"] and switched["checks"] == 4
    assert not team.call("reader", "detail", id=switched["id"])["attestations"]


@pytest.mark.parametrize("legacy", [False, True])
def test_approval_report_and_latest_promotion_remain_independent_across_switches(team, legacy):
    from skill_manager.team.maintenance import backup, restore

    manual_suite(team)
    one = team.submit("R1")
    superseded = attest(team, one, 0, passed=False, comment="需重试")
    revised = team.action("reviewer", "evaluate", superseded)["release"]
    first = team.approve(attest(team, attest(team, revised, 0), 2))
    second = team.approve(attest(team, attest(team, team.submit("R2", first["id"]), 2), 0))
    if legacy:
        # This is the v2.2.0 schema. A read must not rewrite a previously released database.
        with closing(sqlite3.connect(team.server.db)) as db, db:
            db.execute("DROP TABLE approved_evaluations")
    database = team.server.db.read_bytes()
    before = team.call("reader", "detail", id=first["id"])
    assert database == team.server.db.read_bytes()
    original = before["approval"]["report"]
    assert original["evaluation"] == 2 and before["reevaluation"] is None
    assert [r["index"] for r in original["attestations"]] == [0, 2]
    assert all(r["passed"] for r in original["attestations"])
    assert "需重试" not in str(original)
    team.suite("Review weekly")
    for _ in range(11):
        for row, previous in ((first, second), (second, first)):
            team.action(
                "admin", "promote", team.get(row), base=previous["id"], comment="依据新规则复核"
            )
    detail = team.call("reader", "detail", id=first["id"])
    assert not detail["release"]["current"]
    assert detail["approval"] == before["approval"]
    assert detail["approval"]["decision"]["actor"] == "reviewer"
    assert detail["decision_count"] == 12 and len(detail["decisions"]) == 10
    assert all(d["action"] == "promote" for d in detail["decisions"])
    latest = detail["reevaluation"]
    assert latest["decision"] == detail["decisions"][0]
    assert latest["suite_revision"] > original["suite_revision"]
    assert latest["evaluation"] > original["evaluation"]
    assert not detail["attestations"] and len(detail["results"]) == 4
    assert len(original["results"]) == 6
    assert not any("依据新规则复核" in e["detail"] for e in team.call("admin", "audit")["audit"])
    retired = team.action("admin", "retire", team.get(first), comment="停用")["release"]
    after = team.call("reader", "detail", id=retired["id"])
    assert after["approval"] == before["approval"] and after["reevaluation"] == latest
    snapshot = team.root / "archive"
    backup(team.server, snapshot)
    fresh = Registry(team.root / "restored")
    restore(fresh, snapshot)
    restored = fresh.recover_admin("Owner")
    assert fresh.call(restored["token"], "detail", id=first["id"]) == after


def test_legacy_overwritten_approval_is_marked_missing_and_never_replaced_by_newer_tests(team):
    manual_suite(team)
    first = team.approve(attest(team, attest(team, team.submit(), 0), 2))
    team.suite("Review weekly")
    second = team.released("2", first["id"])
    team.action("admin", "promote", team.get(first), base=second["id"], comment="旧服务切换")
    with closing(sqlite3.connect(team.server.db)) as db, db:
        db.execute("DROP TABLE approved_evaluations")
    initial = team.call("reader", "detail", id=first["id"])
    assert initial["approval"]["report"] is None
    assert initial["approval"]["decision"]["comment"] == "核对通过"
    assert "legacy_attempts" not in initial["approval"]
    attempts = team.call("admin", "detail", id=first["id"])["approval"]["legacy_attempts"]
    assert len(attempts) == 2 and attempts[0]["task"] == "核对任务 B 与预期结果"
    assert attempts[0]["comment"] == "已检查实际结果"
    assert initial["reevaluation"]["decision"]["comment"] == "旧服务切换"
    for row, previous in ((second, first), (first, second)):
        team.action("admin", "promote", team.get(row), base=previous["id"], comment="再次切换")
    repeated = team.call("reader", "detail", id=first["id"])
    assert repeated["approval"] == initial["approval"]
    assert repeated["reevaluation"]["decision"]["comment"] == "再次切换"


def test_approval_snapshot_and_decision_commit_together_or_not_at_all(team, monkeypatch):
    pending = team.submit()
    orig = registry._log

    def failed(*args, **kwargs):
        orig(*args, **kwargs)
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(registry, "_log", failed)
        with pytest.raises(RuntimeError):
            team.approve(pending)
    with closing(sqlite3.connect(team.server.db)) as db:
        assert not db.execute("SELECT * FROM approved_evaluations").fetchall()
        assert not db.execute("SELECT * FROM decisions").fetchall()
    assert team.get(pending) == pending
    assert team.approve(pending)["current"]


def test_identical_suite_save_is_idempotent_and_unused_empty_presets_do_not_take_slots(team):
    before = team.call("admin", "snapshot")
    team.suite("", slug="unused")
    assert team.call("admin", "snapshot") == before
    team.suite("first", slug="reserved")
    assert "reserved" in team.call("reviewer", "snapshot")["suites"]
    team.suite("", slug="reserved")
    assert "reserved" not in team.call("reviewer", "snapshot")["suites"]
    manual_suite(team)
    ready = attest(team, attest(team, team.submit(), 0), 2)
    before = team.call("admin", "snapshot")
    manual_suite(team)
    assert team.call("admin", "snapshot") == before
    assert team.get(ready) == ready
    assert team.approve(ready)["current"]


def test_disabling_a_signed_in_reviewer_revokes_all_ops_and_earlier_clients_stay_invalid(team):
    from skill_manager.team.client import LocalClient
    from skill_manager.team.protocol import OPERATIONS

    client = LocalClient(team.server.folder, team.tokens["reviewer"])
    client.call("snapshot")
    draft = team.submit()
    assert client.call("detail", id=draft["id"])["release"] == draft
    disabled = team.action(
        "admin", "member", team.people["reviewer"], role="reviewer", active=False
    )["member"]
    current = team.call("admin", "snapshot")
    for op in OPERATIONS:
        with denied(401):
            client.call(op)
    assert team.call("admin", "snapshot") == current
    active = team.action("admin", "member", disabled, role="reader", active=True)["member"]
    rotated = team.action("admin", "rotate", active)
    with denied(401):
        client.call("snapshot")
    with denied(401):
        client.call(
            "review", id=draft["id"], revision=draft["revision"], approve=True, comment="too late"
        )
    fresh = LocalClient(team.server.folder, rotated["token"])
    assert fresh.call("snapshot")["me"]["role"] == "reader"
    with denied(404):
        fresh.call("detail", id=draft["id"])
    with denied(403):
        fresh.call(
            "review", id=draft["id"], revision=draft["revision"], approve=True, comment="downgraded"
        )


def test_audit_failure_rolls_back_decisions_version_selection_and_credentials(team):
    row = team.submit()
    before = team.call("admin", "snapshot")
    with closing(sqlite3.connect(team.server.db)) as db, db:
        db.execute("""CREATE TRIGGER stop_events BEFORE INSERT ON events
                      BEGIN SELECT RAISE(ABORT, 'simulated audit failure'); END""")
    with denied(409):
        team.approve(row)
    issued = []
    with denied(409):
        team.server.recover_admin("Owner", deliver=issued.append)
    assert not issued
    with denied(409):
        team.action("admin", "member", team.people["reader"], role="reader", active=False)
    assert team.call("admin", "snapshot") == before
    assert team.call("reader", "snapshot")["me"]["active"]
    assert not team.call("reviewer", "detail", id=row["id"])["decisions"]


@pytest.mark.parametrize("failure", [TeamError("交接失败", 507), OSError("disk full")])
def test_local_delivery_failure_rolls_back_initialization_and_recovery(tmp_path, failure):
    service = Registry(tmp_path / "server")
    probe = Registry(service.folder)
    attempted = []

    def failed(token):
        assert isinstance(token, str) and len(token) == 43
        attempted.append(token)
        raise failure

    status = 507 if isinstance(failure, TeamError) else 503
    with denied(status):
        service.create("Team", "owner", deliver=failed)
    assert len(attempted) == 1 and not probe.initialized()
    issued = []
    initial = service.create("Team", "owner", deliver=issued.append)
    assert issued == [initial["token"]]
    before = probe.call(initial["token"], "snapshot")
    with denied(status):
        service.recover_admin("owner", deliver=failed)
    assert len(attempted) == 2 and probe.call(initial["token"], "snapshot") == before
    for rejected in attempted:
        with denied(401):
            probe.call(rejected, "snapshot")

    def accepted(token):
        # A separate connection still sees the original identity up to handoff.
        assert probe.call(initial["token"], "snapshot") == before
        issued.append(token)

    new = service.recover_admin("owner", deliver=accepted)
    assert issued == [initial["token"], new["token"]]
    with denied(401):
        probe.call(initial["token"], "snapshot")
    assert len(probe.call(new["token"], "snapshot")["audit"]) == 2


def test_local_recovery_never_overwrites_credentials_or_impersonates_the_target(tmp_path, capsys):
    from skill_manager.team.server import main

    root = tmp_path / "service"
    original = root / "first.key"
    new = root / "new.key"
    args = ["--data-dir", str(root), "--admin", "Owner"]
    assert main(["init", "--name", "temporary", *args, "--token-file", str(original)]) == 0
    token = original.read_text(encoding="ascii").strip()
    assert len(token) == 43
    service = Registry(root)
    initial = service.call(token, "snapshot")
    assert main(["recover-admin", *args, "--token-file", str(original)]) == 1
    assert original.read_text(encoding="ascii").strip() == token
    assert main(["recover-admin", *args, "--token-file", str(service.db)]) == 1
    assert (
        main(
            ["recover-admin", "--data-dir", str(root), "--admin", "owner", "--token-file", str(new)]
        )
        == 1
    )
    assert not new.exists()
    assert service.call(token, "snapshot") == initial
    assert main(["recover-admin", *args, "--token-file", str(new)]) == 0
    rotated = new.read_text(encoding="ascii").strip()
    assert len(rotated) == 43 and rotated != token
    with denied(401):
        service.call(token, "snapshot")
    snapshot = service.call(rotated, "snapshot")
    record = snapshot["audit"][0]
    assert record["action"] == "recover_admin" and record["actor"] == "服务器本机"
    assert record["subject"] == f"成员 #{initial['me']['id']}"
    assert snapshot["team"]["revision"] == initial["team"]["revision"] + 1
    visible = str(capsys.readouterr()) + json.dumps(snapshot, ensure_ascii=False)
    for secret in (token, rotated):
        assert secret not in visible
        assert secret.encode() not in service.db.read_bytes()
