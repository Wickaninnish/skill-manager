"""Phase two acceptance fixtures. No access to real Codex, installations or the network."""

import shutil
from pathlib import Path

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.diagnostics import compare, simulate
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, digest
from skill_manager.library.projects import Journal, overrides, verify
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import donors, prepare, receipt, scan


def skill(
    path,
    name="audit",
    content="run",
    version="1.0",
    requires="",
    description="review frontend design themes",
):
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: '{version}'\ndescription: {description}\n{requires}---\n{content}",
        encoding="utf8",
    )
    return path


@pytest.fixture
def fixture(tmp_path):
    first = tmp_path / ".agents/skills"
    second = tmp_path / ".codex/skills"
    for d in (first, second):
        d.mkdir(parents=True)
    return Library(tmp_path / "store", tmp_path), first, second


def report(lib, *active):
    return scan(lib, Snapshot({k: True for k in active}, ""), None)


def codes(r):
    return {i.rule for i in r.issues}


def test_repair_preview_verify_and_rollback(fixture):
    lib, a, b = fixture
    body = "Read [guide](references/command.md).\nAlso see references/command.md"
    target = skill(a / "audit", content=body)
    source = skill(b / "audit", content=body)
    ref = Path("references/command.md")
    (source / ref.parent).mkdir()
    (source / ref).write_text("important", encoding="utf8")
    r = report(lib, target, source)
    assert codes(r) == {"collision", "missing", "variants"}
    issue = next(i for i in r.issues if i.rule == "missing")
    (donor,) = donors(r, issue)
    assert donor.path == source
    snap = Snapshot({k: True for k in (target, source)}, "")
    plan = prepare(lib, snap, None, "repair", r.units[issue.ids[0]], donor, issue.missing)
    assert not (target / ref).exists() and not lib.history()
    assert codes(plan.predicted) == {"exact"}
    result = plan.apply(lib, snap, None)
    assert (target / ref).read_text() == "important"
    assert codes(result) == {"exact"}
    proof = receipt(plan, result)
    assert not any(proof["unexpected"].values())
    assert len(proof["delta"]["不再检出"]) == 3
    lib.restore(lib.history()[0]["id"])
    assert not (target / ref).exists() and (source / ref).is_file()


def test_repair_refuses_modified_or_external_files(fixture):
    lib, a, b = fixture
    body = "[x](references/x.md)\n[external](../outside.md)\n[win](D:/secret/example.md)"
    target = skill(a / "audit", content=body)
    src = skill(b / "audit", content=body)
    (src / "references").mkdir()
    f = src / "references/x.md"
    f.write_text("sample", encoding="utf8")
    r = report(lib, target, src)
    assert "external" in codes(r)
    issue = next(i for i in r.issues if i.rule == "missing")
    (donor,) = donors(r, issue)
    dest = r.units[issue.ids[0]]
    with pytest.raises(LibraryError):
        prepare(lib, Snapshot(), None, "repair", dest, donor, "../outside.md")
    f.write_text("changed", encoding="utf8")
    with pytest.raises(LibraryError):
        prepare(lib, Snapshot(), None, "repair", dest, donor, issue.missing)
    assert not lib.history()


def test_checks_are_static_and_distinguish_examples(fixture, monkeypatch):
    lib, a, b = fixture
    monkeypatch.delenv("NO_SUCH_TEST_KEY", raising=False)
    u = skill(
        a / "audit",
        content="~~~md\n[ref](references/example.md)\n~~~\nscripts/possible.py\n[need](scripts/needed.py)\n[remote](https://example.com/none)\n[optional](#anchor)",
        requires="requires:\n  bins: [missing-tool-999]\n  env: [NO_SUCH_TEST_KEY]\n  mcp: [jira]\n",
    )
    (u / "scripts").mkdir()
    (u / "scripts/run.py").write_text("raise RuntimeError('do not run')", encoding="utf8")
    (b / "incomplete/scripts").mkdir(parents=True)
    skill(b / "bad")
    (b / "bad/SKILL.md").write_text("---\nname: [bad\n---\n", encoding="utf8")
    r = report(lib, u)
    assert {"dependency", "scan", "possible", "missing", "package"} <= codes(r)
    assert len([i for i in r.issues if i.rule == "dependency"]) == 3
    assert [i.missing for i in r.issues if i.rule == "missing"] == ["scripts/needed.py"]
    assert "example.md" not in str(r.serialize())


def test_conflicts_use_enabled_sources_and_include_locations(fixture):
    lib, a, b = fixture
    p = skill(a / "one", "one", "Must use React\nlocalhost:3214\n$two")
    q = skill(b / "two", "two", "Never use React\nlocalhost:3214\n$one")
    r = report(lib, p, q)
    assert {"resource", "instruction", "cycle", "trigger"} <= codes(r)
    assert any("Must use React" in i.evidence and "Never use React" in i.evidence for i in r.issues)
    inactive = report(lib, p)
    assert not codes(inactive).intersection({"resource", "instruction", "cycle", "trigger"})
    assert "skill-dependency" in codes(inactive)
    assert not scan(lib, Snapshot(), None).issues
    assert [unit.path for _, unit, _ in simulate(inactive, "review frontend")] == [p]
    assert [unit.path for _, unit, _ in simulate(inactive, "帮我设计一个官网")] == [p]


def test_exact_variants_and_near_dedup(fixture):
    lib, a, b = fixture
    x = skill(a / "audit")
    y = skill(b / "audit")
    assert codes(report(lib, x, y)) == {"exact"}
    assert codes(report(lib, x)) == {"exact"}
    skill(y, version="2")
    assert codes(report(lib, x, y)) == {"variants", "collision"}
    long = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec romeo"
    skill(x, "one", long)
    skill(y, "two", long + " sierra")
    assert "near" in codes(report(lib, x, y))


def test_external_changes_and_ignore_invalidation(fixture, tmp_path):
    lib, a, b = fixture
    p = skill(a / "audit", content="[need](scripts/test.py)")
    r = report(lib, p)
    first = Journal(lib.folder, tmp_path / "one")
    second = Journal(lib.folder, tmp_path / "two")
    first.ignore(r.issues[0].signature, True)
    first.record(r.serialize())
    assert not second.ignored() and not second.history()
    skill(p, content="[need](scripts/test.py)\nmodified")
    now = report(lib, p)
    assert now.issues[0].signature not in first.ignored()
    diff = compare(first.history()[0][1], now.serialize())
    assert diff["内容变化"] == [str(p)] and not diff["新增问题"]
    shutil.rmtree(p)
    assert compare(now.serialize(), report(lib).serialize())["移除来源"] == [str(p)]


def test_install_preview_cancel_and_post_write(fixture, tmp_path):
    lib, a, b = fixture
    source = skill(tmp_path / "source", content="[gone](scripts/tool.py)")
    snap = Snapshot({}, "")
    rid = next(iter(lib.roots))
    with Catalog(source) as catalog:
        plan = prepare(lib, snap, None, "install", catalog.rows, [rid])
    assert codes(plan.predicted) == {"missing"}
    assert not lib.inventory() and not lib.history() and not list(a.iterdir())
    result = plan.apply(lib, snap, None)
    assert codes(result) == {"missing"}
    assert len(receipt(plan, result)["delta"]["新增问题"]) == 1
    assert len(lib.history()) == 1
    with pytest.raises(LibraryError):
        plan.apply(lib, snap, None)
    rollback = prepare(lib, snap, None, "restore", lib.history()[0]["id"])
    rollback.apply(lib, snap, None)
    assert not lib.inventory()


def test_managed_copies_are_not_duplicate(fixture, tmp_path):
    lib, a, b = fixture
    p = skill(a / "audit")
    lib.sync(lib.inventory(), list(lib.roots))
    assert not report(lib, p, b / "audit").issues
    skill(b / "audit", version="2")
    assert "package" in codes(report(lib, p, b / "audit"))


def test_managed_readonly_copy_uses_its_own_files(fixture, tmp_path):
    lib, a, b = fixture
    rid = next(iter(lib.roots))
    with Catalog(skill(tmp_path / "source")) as catalog:
        lib.install(catalog.rows, [rid])
    p, q = a / "audit", skill(b / "audit")
    lib.configure(rid, active=True, readonly=True)
    assert codes(report(lib, p, q)) == {"exact"}
    skill(p, version="2.0")
    checked = report(lib, p, q)
    current = next(u for u in checked.units.values() if u.path == p)
    assert current.readonly and current.digest == digest(p) and current.version == "2.0"
    assert codes(checked) == {"package", "variants", "collision"}
    assert next(r for r in lib.inventory() if r.managed).pkg.version == "1.0"


def test_warehouse_only_snapshot_tampering_is_reported(fixture, tmp_path):
    lib, a, _ = fixture
    with Catalog(skill(tmp_path / "source")) as catalog:
        lib.install(catalog.rows, [])
    (row,) = lib.inventory()
    other = skill(a / "audit")
    assert codes(report(lib, other)) == {"exact"}
    skill(row.folder, version="2.0")
    checked = report(lib, other)
    stored = next(u for u in checked.units.values() if u.warehouse)
    assert stored.problem == "仓库快照与登记指纹不符"
    assert stored.digest == digest(row.folder) and stored.digest != row.pkg.digest
    assert "package" in codes(checked) and "exact" not in codes(checked)
    with pytest.raises(LibraryError):
        prepare(lib, Snapshot(), None, "sync", [row], [list(lib.roots)[1]])


@pytest.mark.parametrize("broken", ["missing", "malformed"])
def test_unverified_managed_copy_cannot_match_warehouse_digest(fixture, tmp_path, broken):
    lib, a, b = fixture
    with Catalog(skill(tmp_path / "source")) as catalog:
        lib.install(catalog.rows, [next(iter(lib.roots))])
    p, q = a / "audit", skill(b / "audit")
    if broken == "missing":
        p.rename(tmp_path / "parked")
    else:
        (p / "SKILL.md").write_bytes(b"---\nname: [\n---\n")
    checked = report(lib, q)
    unit = next(u for u in checked.units.values() if u.path == p)
    assert not unit.digest and not unit.version and not unit.summary()["digest"]
    assert "package" in codes(checked) and "exact" not in codes(checked)


def test_adopt_and_undo_local_version_predict_retained_copy(fixture, tmp_path):
    lib, a, b = fixture
    with Catalog(skill(tmp_path / "source")) as catalog:
        lib.install(catalog.rows, list(lib.roots))
    p, q = skill(a / "audit", version="2.0"), b / "audit"
    snap = Snapshot({p: True, q: True}, "")
    rid = next(iter(lib.roots))
    row = lib.inventory()[0]
    offer = lib.local_candidate(row, rid)
    plan = prepare(lib, snap, None, "update", [(row, offer)], local=rid)
    assert "package" in codes(plan.before) and not plan.predicted.issues
    actual = plan.apply(lib, snap, None)
    assert digest(p) == digest(q) == offer.package.digest
    assert not any(receipt(plan, actual)["unexpected"].values())
    undo = prepare(lib, snap, None, "restore", lib.history()[0]["id"])
    assert "package" in codes(undo.predicted)
    reverted = undo.apply(lib, snap, None)
    assert digest(p) == offer.package.digest and digest(q) == row.pkg.digest
    assert not any(receipt(undo, reverted)["unexpected"].values())


@pytest.mark.parametrize("action", ["sync", "update"])
def test_adoption_rejects_local_source_changed_after_preview(fixture, tmp_path, action):
    lib, a, b = fixture
    rid = next(iter(lib.roots))
    p, q = a / "audit", b / "audit"
    if action == "update":
        with Catalog(skill(tmp_path / "source")) as catalog:
            lib.install(catalog.rows, list(lib.roots))
    skill(p, version="2.0")
    row = lib.inventory()[0]
    if action == "update":
        offer = lib.local_candidate(row, rid)
        plan = prepare(lib, Snapshot(), None, "update", [(row, offer)], local=rid)
    else:
        plan = prepare(lib, Snapshot(), None, "sync", [row], list(lib.roots))
    history, state = lib.history(), lib.state
    skill(p, version="3.0")
    changed = digest(p)
    with pytest.raises(LibraryError, match="本地来源已变化"):
        plan.apply(lib, Snapshot(), None)
    lib.reload()
    assert lib.history() == history and lib.state == state and digest(p) == changed
    assert digest(q) == row.pkg.digest if action == "update" else not q.exists()


def test_rule_scope_escaping_and_readback(tmp_path):
    import tomllib

    p = tmp_path / "工作 one"
    q = tmp_path / "工作 two"
    s = tmp_path / "skills" / "example"
    a = Journal(tmp_path, p)
    b = Journal(tmp_path, q)
    rules = {s: False}
    a.save_rules(rules, {})
    assert a.rules() == rules and b.rules() == {}
    assert b.projects() == [p]
    assert tomllib.loads(overrides(rules)[1]) == {
        "skills": {"config": [{"path": str(s / "SKILL.md"), "enabled": False}]}
    }
    with pytest.raises(LibraryError):
        a.save_rules({}, {})
    with pytest.raises(LibraryError):
        overrides({Path("relative"): True})
    before = Snapshot({s: True, q: False}, "")
    assert not verify(before, Snapshot({s: False, q: False}, ""), rules)
    assert verify(before, Snapshot({s: False, q: True}, ""), rules)
    assert verify(before, Snapshot({s: False}, ""), rules)
    assert verify(before, Snapshot(), rules)
    assert verify(before, before, rules)
    a.save_rules({}, rules)
    assert not a.rules() and len(a.history("rules")) == 2
    assert not (p / ".codex").exists() and not q.exists()


def test_reports_are_bounded_and_cannot_overwrite_another_scope(tmp_path):
    normal = Journal(tmp_path, tmp_path)
    profile = Journal(tmp_path, tmp_path, profile=True)
    report_id = normal.record({"label": "原始"})
    profile.finalize(report_id, {"label": "来自其他范围"})
    assert normal.history()[0][1] == {"label": "原始"}
    profile.record({"label": "独立"})
    for i in range(52):
        normal.record({"label": i})
    assert [body["label"] for _, body in normal.history(limit=100)] == list(reversed(range(2, 52)))
    assert profile.history()[0][1] == {"label": "独立"}


def test_exclusive_is_an_extra_requirement_even_if_inheritance_matches(tmp_path):
    a, b, c = [tmp_path / p for p in ("one", "two", "third")]
    names = {a: "weekly", b: "Weekly", c: "weekly"}
    before = Snapshot({a: True, b: True, c: True}, "", names=names)
    partial = Snapshot({a: True, b: False, c: True}, "", names=names)
    goal = {"weekly": a}
    assert not verify(before, partial, {b: False})
    assert verify(before, partial, {b: False}, goal)
    rules = {a: True, b: False, c: False}
    after = Snapshot(rules, "", names=names)
    assert not verify(before, after, rules, goal)
    assert verify(before, after, rules, {"weekly": b})
    assert verify(before, Snapshot(rules, "", names={a: "weekly", b: "weekly"}), rules, goal)
    assert verify(before, Snapshot(rules, "", names={**names, c: "renamed"}), rules, goal)
    assert verify(before, Snapshot(rules, "不完整", names=names), rules, goal)


def test_legacy_rules_and_goal_revisions_are_atomic(tmp_path):
    journal = Journal(tmp_path, tmp_path)
    rules = {tmp_path / "weekly": True}
    goal = {"weekly": tmp_path / "weekly"}
    journal.save_rules(rules, {})
    assert journal.plan() == (rules, {})
    journal.save_rules(rules, rules, goal, {})
    assert Journal(tmp_path, tmp_path).plan() == (rules, goal)
    assert journal.plan(1) == (rules, {})
    with pytest.raises(LibraryError):
        journal.save_rules({}, rules, {}, {})
    journal.save_rules(rules, rules, {}, goal)
    assert journal.plan(1) == (rules, goal)
    assert journal.plan() == (rules, {})
