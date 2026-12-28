"""Only the selected project and its current physical sources can supply evidence."""

from pathlib import Path

import pytest

from skill_manager.library.availability import Snapshot, unregistered
from skill_manager.library.diagnostics import compare
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.projects import Journal, verify
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare, receipt, scan


def listing(project, *paths):
    return {
        "data": [
            {
                "cwd": str(project),
                "skills": [
                    {"name": "sample", "path": str(p / "SKILL.md"), "enabled": True} for p in paths
                ],
            }
        ]
    }


def write_skill(folder, body="test"):
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: sample\ndescription: test\n---\n" + body, encoding="utf-8"
    )
    return folder


def test_host_aliases_are_one_location_and_ambiguous_lists_cannot_verify(tmp_path):
    path = write_skill(tmp_path / ".agents/skills/sample")
    alias = path.parent / "extra/../sample"
    data = listing(tmp_path / "somewhere/..", alias, path)
    snap = Snapshot.parse(data, tmp_path)
    assert snap.named("SAMPLE") == {path}
    assert snap.status(path) == "已启用"
    assert not verify(snap, snap, {}, {"sample": path})
    data["data"][0]["skills"][-1]["enabled"] = False
    with pytest.raises(ValueError):
        Snapshot.parse(data, tmp_path)
    data = listing(tmp_path, path)
    data["data"].extend(listing(tmp_path, alias)["data"])
    with pytest.raises(ValueError):
        Snapshot.parse(data, tmp_path)


def test_same_skill_list_from_another_project_cannot_satisfy_an_exclusive_rule(tmp_path):
    path = write_skill(tmp_path / ".agents/skills/sample")
    a, b = tmp_path / "a", tmp_path / "b"
    transient = write_skill(a / ".agents/skills/sample")
    first = Snapshot.parse(listing(a, path), a)
    second = Snapshot.parse(listing(b, path), b)
    assert verify(first, second, {}, {"sample": path})
    assert first.for_project(a) is first
    invalid = first.for_project(b)
    assert invalid.warning and not invalid.entries
    lib = Library(tmp_path / "store", tmp_path)
    outside = Snapshot.parse(listing(a, path, transient), a)
    assert not list(unregistered(lib.roots, lib.inventory(), outside, b))
    report = scan(lib, outside, b)
    assert report.warning and not any(u.active for u in report.units.values())
    assert all(u.path != transient for u in report.units.values())
    unselected = scan(lib, outside, None)
    assert unselected.project is None and unselected.warning
    assert {u.state for u in unselected.units.values()} == {"未核实"}


def test_preview_apply_and_history_stay_with_originating_project_and_library(tmp_path):
    path = write_skill(tmp_path / ".agents/skills/sample")
    a, b = tmp_path / "a", tmp_path / "b"
    first = Snapshot.parse(listing(a, path), a)
    second = Snapshot.parse(listing(b, path), b)
    lib = Library(tmp_path / "store", tmp_path)
    other = Library(tmp_path / "other", tmp_path)
    (row,) = lib.inventory()
    with pytest.raises(LibraryError):
        prepare(lib, first, b, "sync", [row], [])
    with pytest.raises(LibraryError):
        prepare(lib, first, None, "sync", [row], [])
    plan = prepare(lib, first, a, "sync", [row], [])
    for target, snap, project in [(lib, first, b), (lib, second, a), (other, first, a)]:
        with pytest.raises(LibraryError):
            plan.apply(target, snap, project)
    assert not lib.history() and not other.history()
    with pytest.raises(LibraryError):
        receipt(plan, scan(lib, second, b))
    with pytest.raises(LibraryError):
        receipt(plan, scan(lib, second, None))
    result = receipt(plan, plan.apply(lib, first, a))
    journal = Journal(lib.folder, b)
    with pytest.raises(LibraryError):
        journal.record(result)
    original = journal.record({"label": "B"})
    with pytest.raises(LibraryError):
        journal.finalize(original, result)
    assert journal.history()[0][1] == {"label": "B"}
    assert Journal(lib.folder, a).record(result)


@pytest.mark.parametrize("changed", ["replacement", "enabled", "name", "warning", "release"])
def test_confirmation_requires_the_same_host_evidence_as_preview(tmp_path, changed):
    local = tmp_path / ".agents/skills/sample"
    local.parent.mkdir(parents=True)
    other = write_skill(tmp_path / ".codex/skills/sample", "other")
    src = write_skill(tmp_path / "sample", "first")
    lib = Library(tmp_path / "store", tmp_path)
    rid = next(k for k, v in lib.roots.items() if Path(v["path"]) == local.parent)
    with Catalog(src, tmp_path) as catalog:
        lib.install(catalog.rows, [rid])
    row = next(r for r in lib.inventory() if r.managed)
    (src / "SKILL.md").write_text(
        "---\nname: sample\ndescription: test\n---\nsecond", encoding="utf-8"
    )
    offers, errors = lib.check([row])
    assert not errors
    snap = Snapshot({local: True, other: False}, "", project=tmp_path)
    plan = prepare(lib, snap, tmp_path, "update", [(row, offers[row.key])])
    assert "collision" not in {i.rule for i in plan.predicted.issues}
    if changed == "replacement":
        snap = Snapshot({local: True, other: True}, "", project=tmp_path)
    elif changed == "enabled":
        snap.entries[other] = True
    elif changed == "name":
        snap.names[other] = "renamed"
    elif changed == "warning":
        snap.warning = "清单不完整"
    else:
        snap.releases.add(tmp_path / "updated")
    with pytest.raises(LibraryError, match="清单"):
        plan.apply(lib, snap, tmp_path)
    assert (local / "SKILL.md").read_text(encoding="utf-8").endswith("first")
    assert len(lib.history()) == 1
    unchanged = Snapshot({other: False, local: True}, "", project=tmp_path)
    result = receipt(plan, plan.apply(lib, unchanged, tmp_path))
    assert not any(result["unexpected"].values())


def test_install_without_header_name_uses_original_name_for_collision_preview(tmp_path):
    local = tmp_path / ".agents/skills/sample"
    local.parent.mkdir(parents=True)
    other = write_skill(tmp_path / ".codex/skills/sample", "other")
    src = tmp_path / "sample"
    src.mkdir()
    (src / "SKILL.md").write_text("---\ndescription: test\n---\nfirst", encoding="utf-8")
    lib = Library(tmp_path / "store", tmp_path)
    rid = next(k for k, v in lib.roots.items() if Path(v["path"]) == local.parent)
    snap = Snapshot.parse(listing(tmp_path, local, other), tmp_path)
    with Catalog(src, tmp_path) as catalog:
        plan = prepare(lib, snap, tmp_path, "install", catalog.rows, [rid])
    assert {u.name for u in plan.predicted.units.values()} == {"sample"}
    assert {"metadata", "collision", "variants"} <= {i.rule for i in plan.predicted.issues}
    result = receipt(plan, plan.apply(lib, snap, tmp_path))
    assert not any(result["unexpected"].values())


def test_listing_only_name_change_at_the_same_location_is_reported(tmp_path):
    lib = Library(tmp_path / "store", tmp_path)
    external = tmp_path / "outside"

    def capture(name):
        snap = Snapshot({external: True}, "", names={external: name}, project=tmp_path)
        return scan(lib, snap, tmp_path).serialize()

    before = capture("first")
    assert not any(compare(before, capture("first")).values())
    assert compare(before, capture("second"))["内容变化"] == [str(external)]


def test_ignoring_a_listing_collision_does_not_hide_new_names_at_old_locations(tmp_path):
    lib = Library(tmp_path / "store", tmp_path)
    a, b = tmp_path / "outside-a", tmp_path / "outside-b"

    def collision(name):
        snap = Snapshot({a: True, b: True}, "", names={a: name, b: name}, project=tmp_path)
        (issue,) = scan(lib, snap, tmp_path).issues
        assert issue.rule == "listed-duplicate"
        return issue

    journal = Journal(lib.folder, tmp_path)
    journal.ignore(collision("first").signature, True)
    assert collision("first").signature in journal.ignored()
    assert collision("second").signature not in journal.ignored()


def test_offline_install_into_an_empty_platform_has_no_artificial_state_change(tmp_path):
    src = write_skill(tmp_path / "sample")
    root = tmp_path / "ordinary"
    root.mkdir()
    lib = Library(tmp_path / "store")
    rid = lib.register("platform", root)
    snap = Snapshot()
    with Catalog(src, tmp_path) as catalog:
        plan = prepare(lib, snap, None, "install", catalog.rows, [rid])
    assert {u.state for u in plan.predicted.units.values()} == {"未核实"}
    result = receipt(plan, plan.apply(lib, snap, None))
    assert result["delta"]["新增来源"] == [str(root / "sample")]
    assert not any(result["unexpected"].values())


@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("active", [False, True])
def test_removal_and_restore_preserve_fresh_host_changes_only(tmp_path, managed, active):
    src = write_skill(tmp_path / ".agents/skills/sample")
    lib = Library(tmp_path / "store", tmp_path)
    if managed:
        lib.sync(lib.inventory(), [])
    snap = Snapshot({src: active}, "", project=tmp_path)
    plan = prepare(lib, snap, tmp_path, "uninstall", lib.inventory(), list(lib.roots))
    result = receipt(plan, plan.apply(lib, snap, tmp_path))
    assert snap.entries == {src: active}
    assert not any(result["unexpected"].values())
    assert result["delta"]["移除来源"] == [str(src)]
    # A genuine readback that still lists the missing copy must remain visible.
    fresh = Snapshot({src: True}, "", names={src: "sample"}, project=tmp_path)
    observed = receipt(plan, scan(lib, fresh, tmp_path))
    assert observed["unexpected"]["新增来源"] == [str(src)]
    undo = prepare(lib, snap, tmp_path, "restore", lib.history()[0]["id"])
    restored = receipt(undo, undo.apply(lib, snap, tmp_path))
    assert not any(restored["unexpected"].values())
    changed = Snapshot({src: not active}, "", project=tmp_path)
    verified = receipt(undo, scan(lib, changed, tmp_path))
    assert len(verified["unexpected"]["状态变化"]) == 1
    assert str(src) in verified["unexpected"]["状态变化"][0]


def test_disabled_installation_root_still_reports_a_host_enabled_duplicate(tmp_path):
    src = write_skill(tmp_path / ".agents/skills/sample")
    other = tmp_path / ".codex/skills/sample"
    other.parent.mkdir(parents=True)
    lib = Library(tmp_path / "store", tmp_path)
    rid = next(k for k, v in lib.roots.items() if Path(v["path"]) == other.parent)
    lib.sync(lib.inventory(), [rid])
    snap = Snapshot.parse(listing(tmp_path, src, other), tmp_path)
    lib.configure(rid, active=False, readonly=False)
    checked = scan(lib, snap, tmp_path)
    assert {i.rule for i in checked.issues} == {"listed-duplicate"}
    hidden = next(u for u in checked.units.values() if u.path == other)
    assert hidden.active and hidden.listing and not hidden.body and not hidden.digest


@pytest.mark.parametrize("listed", [False, True])
def test_detach_and_undo_missing_copy_preview_matches_actual_registration(tmp_path, listed):
    src = write_skill(tmp_path / ".agents/skills/sample")
    lib = Library(tmp_path / "store", tmp_path)
    lib.sync(lib.inventory(), [])
    src.rename(tmp_path / "parked")
    (row,) = lib.inventory()
    snap = Snapshot.parse(listing(tmp_path, src) if listed else listing(tmp_path), tmp_path)
    plan = prepare(lib, snap, tmp_path, "uninstall", [row], list(lib.roots))
    assert any("仅变更缺失目标登记" in item for item in plan.details)
    result = receipt(plan, plan.apply(lib, snap, tmp_path))
    assert not any(result["unexpected"].values())
    assert not src.exists()
    undo = prepare(lib, snap, tmp_path, "restore", lib.history()[0]["id"])
    assert {i.rule for i in undo.predicted.issues} == {"package"}
    reverted = receipt(undo, undo.apply(lib, snap, tmp_path))
    assert not any(reverted["unexpected"].values())
    assert lib.inventory()[0].status == row.status
    assert not src.exists()
