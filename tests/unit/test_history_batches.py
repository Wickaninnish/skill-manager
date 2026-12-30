"""Only unchanged, deferred sessions may use an earlier pair of project scans."""

import json
from threading import Event

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.codex_history import collect
from skill_manager.library.experience import IMPROVE, PASSED, READ, Proposal
from skill_manager.library.learning import Learning, location, sources
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, digest
from skill_manager.library.validation import prepare


class Sessions:
    def __init__(self, project, folder, count):
        self.threads = [
            dict(id=f"s{i}", cwd=str(project), updatedAt=1300 - i, source="cli")
            for i in range(count)
        ]
        self.turns = {}
        for t in self.threads:
            self.turns[t["id"]] = [
                dict(
                    id=t["id"] + "-turn",
                    status="completed",
                    startedAt=1100,
                    completedAt=1150,
                    itemsView="full",
                    items=[self.read(folder)],
                )
            ]

    @staticmethod
    def read(folder):
        return dict(
            type="commandExecution",
            command=f'Get-Content "{folder / "SKILL.md"}"',
            status="completed",
            exitCode=0,
        )

    def call(self, method, params):
        if method == "thread/list":
            return {"data": self.threads}
        assert method == "thread/turns/list"
        return {"data": self.turns[params["threadId"]]}


@pytest.fixture
def prepared(tmp_path):
    folder = tmp_path / "project" / ".agents" / "skills" / "demo"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: demo\ndescription: check\nversion: '1'\n---\nVerify.\n", encoding="utf8"
    )
    lib = Library(tmp_path / "store")
    lib.register("Codex", folder.parent)
    db = Learning(lib.folder, tmp_path / "project")
    return db, folder, sources(lib.inventory(), lib.roots)


def scan(db, client, known, now, automatic=False, cancel=None):
    store = Learning(db.path.parent, db.project)
    collect(client, store, known, store.settings(), cancel or Event(), now=now, automatic=automatic)
    return {t.thread: t for t in store.tasks()}


@pytest.mark.parametrize("automatic,limit", [(False, 10), (True, 3)])
@pytest.mark.parametrize("batches", [1, 2, 4])
def test_same_observation_covers_only_deferred_sessions(prepared, automatic, limit, batches):
    db, folder, known = prepared
    db.enable(automatic)
    db.ingest([], {}, known, db.settings(), "", 1000)
    count = limit if batches == 1 else (batches - 1) * limit + 1
    client = Sessions(db.project, folder, count)
    path = location(folder)
    for i in range(batches):
        tasks = scan(db, client, known, 1500 + i * 10, automatic)
        assert len(tasks) == len(db.cursors()) == min((i + 1) * limit, count)
        assert db.settings()["checked"] == 1500 + i * 10
        assert {t.uses[path].digest for t in tasks.values()} == {known[path][2]}
        if i == 0:
            db.rate(tasks["s0"].key, PASSED)
            db.annotate(tasks["s0"].key, "验收已记录")
    first = scan(db, client, known, 1800, automatic)["s0"]
    assert first.feedback == PASSED and first.note == "验收已记录"
    # An unrelated historical session appearing after the queue drained is not covered.
    client = Sessions(db.project, folder, count + 1)
    late = scan(db, client, known, 1900, automatic)[f"s{count}"]
    assert not late.uses[path].digest


@pytest.mark.parametrize(
    "change",
    [
        "no_prior_scan",
        "no_prior_version",
        "older",
        "missing_start",
        "spans_first_scan",
        "different_thread",
        "updated",
        "different_log",
        "missing_session",
        "partial_history",
        "different_client",
        "different_folder",
        "different_version",
        "changed_and_restored",
        "missing_and_restored",
        "multiple_copies",
        "interrupted",
        "clear",
    ],
)
def test_deferred_versions_fail_closed(prepared, change):
    db, folder, known = prepared
    client = Sessions(db.project, folder, 7)
    db.enable(True)
    path = location(folder)
    if change != "no_prior_scan":
        db.ingest([], {}, {} if change == "no_prior_version" else known, db.settings(), "", 1000)
    thread = client.threads[-1]
    turn = client.turns["s6"][0]
    if change == "different_log":
        thread["path"] = str(folder.parent / "missing")
    if change == "partial_history":
        thread["path"] = str(folder.parent / "unavailable.jsonl")
    scan(db, client, known, 1500, True)
    middle = final = known
    if change == "older":
        turn["startedAt"] = 999
    elif change == "missing_start":
        turn["startedAt"] = 0
    elif change == "spans_first_scan":
        turn["completedAt"] = 1501
    elif change == "different_thread":
        thread["id"] = "another"
        client.turns["another"] = [turn]
    elif change == "updated":
        thread["updatedAt"] += 1
    elif change == "different_log":
        del thread["path"]
    elif change == "missing_session":
        client.threads.remove(thread)
    elif change == "different_client":
        thread["source"] = "vscode"
    elif change == "different_folder":
        copy = folder.parent / "other"
        turn["items"] = [client.read(copy)]
        final = {location(copy): known[path]}
    elif change == "different_version":
        final = {path: ("demo", "2", known[path][2])}
    elif change == "changed_and_restored":
        middle = {path: ("demo", "1", "different")}
    elif change == "missing_and_restored":
        middle = {}
    elif change == "multiple_copies":
        copy = folder.parent / "other"
        turn["items"].append(client.read(copy))
        final = {**known, location(copy): known[path]}
    elif change == "interrupted":
        turn["status"] = "interrupted"
    elif change == "clear":
        db.clear()
        db.enable(True)
    scan(db, client, middle, 1600, True)
    if change == "missing_session":
        client.threads.append(thread)
    scan(db, client, final, 1700, True)
    tasks = scan(db, client, final, 1800, True)
    last = tasks[thread["id"]]
    assert any(e.kind == READ for e in last.evidence)
    assert not any(e.digest for e in last.evidence)


def test_cancel_or_other_project_cannot_consume_a_pending_observation(prepared):
    db, folder, known = prepared
    client = Sessions(db.project, folder, 11)
    db.ingest([], {}, known, db.settings(), "", 1000)
    scan(db, client, known, 1500)
    before = db.settings()
    cancel = Event()
    cancel.set()
    with pytest.raises(LibraryError, match="取消"):
        scan(db, client, known, 1550, cancel=cancel)
    assert db.settings() == before
    other = Learning(db.path.parent, folder.parent)
    other_client = Sessions(other.project, folder, 11)
    scan(other, other_client, known, 1500)
    unverified = scan(other, other_client, known, 1600)
    assert not any(e.digest for t in unverified.values() for e in t.evidence)
    assert (
        scan(db, client, known, 1600)["s10"].uses[location(folder)].digest
        == known[location(folder)][2]
    )


@pytest.mark.parametrize("when", ["before_first_batch", "between_batches", "unrelated"])
def test_library_edit_and_restore_breaks_only_the_written_source(prepared, when):
    db, folder, known = prepared
    lib = Library(db.path.parent)
    client = Sessions(db.project, folder, 11)
    db.ingest([], {}, known, db.settings(), "", 1000)
    if when != "before_first_batch":
        scan(db, client, known, 1500)
    target = folder
    if when == "unrelated":
        target = folder.parent / "other"
        target.mkdir()
        (target / "SKILL.md").write_text(
            "---\nname: other\ndescription: unrelated\n---\nVerify.\n", encoding="utf8"
        )
    old = digest(target)
    row = next(r for r in lib.inventory() if r.pkg.name == target.name)
    draft = Proposal(
        IMPROVE, "验证版本", "检查后再交付", "人工发起", [], target.name, location(target)
    )
    plan = prepare(lib, Snapshot(), db.project, "improve", draft, row, [])
    plan.apply(lib, Snapshot(), db.project)
    assert digest(target) != old
    lib.restore(lib.history()[0]["id"])
    assert digest(target) == old
    after = sources(lib.inventory(), lib.roots)
    assert after[location(folder)] == known[location(folder)]
    if when == "before_first_batch":
        scan(db, client, after, 1500)
    rows = scan(db, client, after, 1700)
    assert len(rows) == 11
    assert (
        sum(bool(t.uses[location(folder)].digest) for t in rows.values())
        == {
            "before_first_batch": 0,
            "between_batches": 10,
            "unrelated": 11,
        }[when]
    )


def test_overlapping_batches_keep_separate_time_bounds(prepared):
    db, folder, known = prepared
    db.enable(True)
    db.ingest([], {}, known, db.settings(), "", 1000)
    client = Sessions(db.project, folder, 11)
    full = client.threads
    client.threads = full[:7]
    scan(db, client, known, 1500, True)
    client.threads = full
    for thread in full[7:]:
        thread["updatedAt"] = 1540
        client.turns[thread["id"]][0].update(startedAt=1505, completedAt=1530)
    # A newly listed session outside the later window may not borrow the older window.
    client.turns["s10"][0].update(startedAt=1120, completedAt=1130)
    for now in (1700, 1800, 1900):
        rows = scan(db, client, known, now, True)
    assert len(rows) == 11
    assert {tid for tid, t in rows.items() if not t.uses[location(folder)].digest} == {"s10"}


def test_legacy_settings_and_stale_generations_do_not_expand_coverage(prepared):
    db, folder, known = prepared
    client = Sessions(db.project, folder, 11)
    with db.db() as sql:
        sql.execute(
            "UPDATE settings SET checked=?,versions=? WHERE project=?",
            (1000, json.dumps(known), db.scope),
        )
    rows = scan(db, client, known, 1500)
    assert len(rows) == 10 and all(t.uses[location(folder)].digest for t in rows.values())
    with db.db() as sql:
        body = sql.execute(
            "SELECT windows FROM scan_state WHERE project=?", (db.scope,)
        ).fetchone()[0]
        assert location(folder) not in body and known[location(folder)][2] not in body
        assert "s10" not in body and "demo" not in body
        # Simulate a write by a build that does not know about deferred scans.
        sql.execute("UPDATE settings SET generation=generation+1 WHERE project=?", (db.scope,))
    assert not scan(db, client, known, 1700)["s10"].uses[location(folder)].digest
    db.clear()
    with db.db() as sql:
        assert not sql.execute("SELECT 1 FROM scan_state WHERE project=?", (db.scope,)).fetchone()


def test_cannot_feed_another_projects_catalog_at_the_same_generation(prepared):
    db, folder, known = prepared
    other = Learning(db.path.parent, folder.parent)
    other.ingest([], {}, known, other.settings(), "", 1000)
    db.ingest([], {}, {}, db.settings(), "", 1000)
    with pytest.raises(LibraryError, match="已变化"):
        collect(Sessions(db.project, folder, 11), db, known, other.settings(), Event(), now=1500)
    assert not db.tasks() and db.settings()["checked"] == 1000


def test_older_client_cannot_recreate_a_missing_before_observation(prepared):
    db, folder, known = prepared
    client = Sessions(db.project, folder, 11)
    db.ingest([], {}, known, db.settings(), "", 1000)
    assert len(scan(db, client, known, 1500)) == 10
    # A 2.2.0 store has already advanced checked and saved the first ten
    # cursors, without recording what the next batch contains.
    with db.db() as sql:
        sql.execute("DROP TABLE scan_state")
    rows = scan(db, client, known, 1600)
    assert len(rows) == 11 and not rows["s10"].uses[location(folder)].digest
    assert sum(bool(t.uses[location(folder)].digest) for t in rows.values()) == 10
