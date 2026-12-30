"""First post-adoption skill use is verifiable without a redundant history pass."""

from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest

from skill_manager.library import learning
from skill_manager.library.availability import Snapshot
from skill_manager.library.codex_history import collect as collect_history
from skill_manager.library.experience import (
    CREATE,
    IMPROVE,
    READ,
    REQUEST,
    Evidence,
    Proposal,
    Task,
)
from skill_manager.library.learning import Learning, location, sources
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, digest
from skill_manager.library.validation import prepare


def apply_change(tmp_path, monkeypatch, kind=IMPROVE, *, install=True, initial=True):
    monkeypatch.setattr(learning, "time", SimpleNamespace(time=lambda: 1000))
    project = tmp_path / "test"
    root = project / "skills"
    folder = root / "brief"
    root.mkdir(parents=True)
    if kind == IMPROVE:
        folder.mkdir()
        (folder / "SKILL.md").write_text(
            "---\nname: brief\nversion: '1.0'\ndescription: reports\n---\n# Brief",
            encoding="utf8",
        )
    lib = Library(tmp_path / "library")
    target = lib.register("Codex", root)
    store = Learning(lib.folder, project)
    if initial:
        store.ingest([], {}, sources(lib.inventory(), lib.roots), store.settings(), "before", 900)
    p = Proposal(
        kind,
        "编写简报时",
        "先核对实际验收时间",
        "人工发起",
        [],
        "brief",
        location(folder) if kind == IMPROVE else "",
    )
    row = lib.inventory()[0] if kind == IMPROVE else None
    plan = prepare(lib, Snapshot(), project, "improve", p, row, [target] if install else [])
    plan.apply(lib, Snapshot(), project)
    decision = store.decide(p, "已采用", lib.history()[0]["id"])
    return lib, store, folder, decision


def task(folder, number, start=1005, **kwargs):
    return Task(
        "thread",
        str(number),
        1010,
        "写简报",
        "completed",
        [Evidence("brief", location(folder), READ)],
        started=start,
        **kwargs,
    )


def collect(lib, store, tasks, now=1020):
    store.ingest(tasks, {}, sources(lib.inventory(), lib.roots), store.settings(), "after", now)
    return {t.turn: t.evidence[0] for t in store.tasks()}


@pytest.mark.parametrize("kind", [CREATE, IMPROVE])
@pytest.mark.parametrize("initial", [True, False])
def test_first_read_after_confirmed_change_is_bound_to_the_exact_source(
    tmp_path, monkeypatch, kind, initial
):
    lib, store, folder, decision = apply_change(tmp_path, monkeypatch, kind, initial=initial)
    before = store.settings()
    assert store.anchor_change(lib, decision) == 1
    assert all(store.settings()[k] == before[k] for k in ("checked", "versions", "message"))
    with store.db() as db:
        anchor = dict(db.execute("SELECT * FROM change_anchors").fetchone())
        assert location(folder) not in anchor.values() and digest(folder) not in anchor.values()
    # A scan begun before adoption must not consume or backdate the new evidence.
    with pytest.raises(LibraryError, match="已变化"):
        store.ingest([], {}, {}, before, "", 1010)
    rows = [
        task(folder, 1),
        task(folder, 2, 999),
        task(folder, 3, 1000),
        task(folder, 4, 0),
        replace(task(folder, 5), stamp=1030),
        replace(task(folder, 6), evidence=[Evidence("other", location(folder), READ)]),
        replace(task(folder, 7), evidence=[Evidence("brief", location(folder), REQUEST)]),
        replace(task(folder, 8), status="interrupted"),
        task(folder, 9, incomplete=True),
        task(folder.parent / "unrelated", 10),
        replace(
            task(folder, 11), evidence=[Evidence("brief", location(folder), READ, "old", "older")]
        ),
    ]
    # Reopening the desktop should keep the one-use anchor.
    store = Learning(lib.folder, store.project)
    uses = collect(lib, store, rows)
    assert (uses["1"].version, uses["1"].digest) == ("1.0", digest(folder))
    assert all(not uses[str(i)].digest for i in range(2, 11))
    assert uses["11"].digest == "older"
    with store.db() as db:
        assert not db.execute("SELECT * FROM change_anchors").fetchall()
    normal = replace(task(folder, 12, 1025), stamp=1030)
    uses = collect(lib, store, [normal, task(folder, 11), task(folder, 13)], 1040)
    assert uses["12"].digest == digest(folder)
    assert uses["11"].digest == "older" and not uses["13"].digest


@pytest.mark.parametrize("mode", ["undo", "redo", "retired", "changed", "clear"])
def test_later_edits_and_revocation_break_version_continuity(tmp_path, monkeypatch, mode):
    lib, store, folder, decision = apply_change(tmp_path, monkeypatch)
    assert store.anchor_change(lib, decision) == 1
    if mode in ("undo", "redo"):
        lib.restore(lib.history()[0]["id"])
        if mode == "redo":
            lib.restore(lib.history()[0]["id"])
        # The learning view may not yet have refreshed after an external undo.
        assert store.history()[0]["state"] == "已采用"
    elif mode == "retired":
        store.retire(decision)
    elif mode == "changed":
        with (folder / "SKILL.md").open("a", encoding="utf8") as f:
            f.write("Other changes")
    else:
        store.clear()
        with store.db() as db:
            assert not db.execute("SELECT * FROM change_anchors").fetchall()
    assert not collect(lib, store, [task(folder, 1)])["1"].digest


def test_no_cross_project_or_unverified_readback(tmp_path, monkeypatch):
    lib, store, folder, decision = apply_change(tmp_path, monkeypatch)
    other = Learning(lib.folder, tmp_path)
    assert other.anchor_change(lib, decision) == 0
    assert store.anchor_change(Library(tmp_path / "other"), decision) == 0
    with (folder / "SKILL.md").open("a", encoding="utf8") as f:
        f.write("Local edit before readback")
    assert store.anchor_change(lib, decision) == 0
    assert not collect(lib, store, [task(folder, 1)])["1"].digest


def test_warehouse_creation_does_not_give_installed_version_evidence(tmp_path, monkeypatch):
    lib, store, folder, decision = apply_change(tmp_path, monkeypatch, CREATE, install=False)
    assert store.anchor_change(lib, decision) == 0
    assert not folder.exists()
    assert not collect(lib, store, [task(folder, 1)])["1"].digest


@pytest.mark.parametrize("mode", ["verified", "undo", "redo", "retired", "same_second", "weak"])
def test_deferred_adoption_requires_unbroken_approval(tmp_path, monkeypatch, mode):
    lib, store, folder, decision = apply_change(tmp_path, monkeypatch)
    store.enable(True)
    assert store.anchor_change(lib, decision) == 1

    class Sessions:
        def call(self, method, params):
            if method == "thread/list":
                return {
                    "data": [
                        dict(id=str(i), cwd=str(store.project), updatedAt=1020, source="cli")
                        for i in range(4)
                    ]
                }
            path = str(folder / "SKILL.md")
            item = dict(
                type="commandExecution", command=f'Get-Content "{path}"', status="completed"
            )
            if mode == "weak" and params["threadId"] == "3":
                item = dict(
                    type="userMessage", content=[dict(type="skill", path=path, name="brief")]
                )
            step = dict(
                id="turn" + params["threadId"],
                status="completed",
                startedAt=1000 if mode == "same_second" and params["threadId"] == "3" else 1005,
                completedAt=1010,
                itemsView="full",
                items=[item],
            )
            return {"data": [step]}

    def batch(now):
        fresh = Learning(lib.folder, store.project)
        known = sources(lib.inventory(), lib.roots)
        collect_history(
            Sessions(), fresh, known, fresh.settings(), Event(), now=now, automatic=True
        )
        return {t.thread: t.evidence[0].digest for t in fresh.tasks()}

    new = digest(folder)
    assert batch(1300) == {"0": new, "1": new, "2": new}
    if mode in ("undo", "redo"):
        lib.restore(lib.history()[0]["id"])
        if mode == "redo":
            lib.restore(lib.history()[0]["id"])
            assert digest(folder) == new
    elif mode == "retired":
        store.retire(decision)
    assert batch(1400) == {"0": new, "1": new, "2": new, "3": new if mode == "verified" else ""}
