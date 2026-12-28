"""Real local transactions against disposable team downloads."""

import json
from dataclasses import replace

import pytest

from skill_manager.library import manager
from skill_manager.library.availability import Snapshot
from skill_manager.library.experience import CREATE, IMPROVE, Proposal
from skill_manager.library.learning import location
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, inspect
from skill_manager.library.sources import Candidate, Catalog
from skill_manager.library.validation import prepare
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.integration import installed, origin, prepare_install, shareable, source
from skill_manager.team.protocol import TeamError, decode_bundle, encode_bundle
from skill_manager.team.registry import Registry

TEAM = "ab" * 16
OTHER = "cd" * 16


def download(tmp_path, number=1, *, body=None, name="周度 Review"):
    folder = tmp_path / f"author-{number}"
    folder.mkdir(exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: weekly review\nversion: 0.1\n---\n"
        + (body or f"private instructions {number}"),
        encoding="utf8",
    )
    pkg = inspect(folder)
    release = dict(
        id=number,
        name=name,
        slug=pkg.slug,
        digest=pkg.digest,
        version=f"R{number}",
        description=pkg.description,
        package_version="0.1",
        state="published",
        passed=True,
        current=True,
    )
    return release, pack(folder, pkg.digest)


@pytest.fixture
def local(tmp_path):
    lib = Library(tmp_path / "warehouse")
    roots = []
    for name in ("first", "second"):
        path = tmp_path / name
        path.mkdir()
        roots.append(lib.register(name, path))
    return lib, roots


def preview(lib, data, roots, team_id=TEAM):
    return prepare_install(lib, Snapshot(), None, team_id, *data, roots)


def apply(lib, data, roots, team_id=TEAM):
    plan = preview(lib, data, roots, team_id)
    assert plan is not None
    plan.apply(lib, Snapshot(), None)
    return lib.history()[0]["id"]


def test_publish_attest_review_download_and_install_over_local_team_contract(tmp_path, local):
    lib, roots = local
    db = Registry(tmp_path / "team-data")
    initial = db.create("临时团队", "负责人")
    team_id = initial["team_id"]

    def connect(token):
        client = LocalClient(db.folder, token)
        assert client.call("snapshot")["team_id"] == team_id
        return client

    owner = connect(initial["token"])
    publisher = connect(owner.call("add_member", name="作者", role="publisher")["token"])
    reader = connect(owner.call("add_member", name="使用者", role="reader")["token"])
    cases = [
        {"kind": "file", "value": "SKILL.md"},
        {"kind": "manual", "value": "生成周报，预期包含行动清单"},
    ]
    owner.call(
        "suite", slug="weekly", cases=cases, revision=owner.call("snapshot")["team"]["revision"]
    )
    base = 0
    for number, name in enumerate(("Weekly", "weekly"), 1):
        record, raw = download(tmp_path, number, name=name)
        pending = publisher.call(
            "submit",
            bundle=encode_bundle(raw),
            digest=record["digest"],
            base=base,
            version=record["version"],
            notes="本周修订",
        )["release"]
        assert pending["waiting"] == 1 and pending["passed"] is False
        with pytest.raises(TeamError):
            reader.call("download", id=pending["id"], digest=pending["digest"])
        with pytest.raises(TeamError):
            preview(lib, (pending, raw), roots, team_id)
        done = owner.call(
            "attest",
            id=pending["id"],
            revision=pending["revision"],
            index=1,
            passed=True,
            comment="已核对行动清单",
        )["release"]
        release = owner.call(
            "review", id=done["id"], revision=done["revision"], approve=True, comment="可发布"
        )["release"]
        base = release["id"]
        contents = reader.call("download", id=base, digest=release["digest"])
        assert contents["release"] == release
        event = apply(lib, (release, decode_bundle(contents["bundle"])), roots, team_id)
        row = installed(lib, team_id, release)
        assert row.pkg.name == name and not row.needs_sync()
        assert row.team_release_id == base and row.team_version == record["version"]
        assert row.pkg.digest == release["digest"] == record["digest"]
    assert len(lib.inventory()) == 1
    assert initial["token"] not in json.dumps(lib.history())
    assert "author-" not in json.dumps(reader.call("snapshot"))
    lib.restore(event)
    assert installed(lib, team_id, release).team_version == "R1"


def test_install_update_approved_rollback_and_local_undo(tmp_path, local, monkeypatch):
    lib, roots = local
    v1, v2 = download(tmp_path), download(tmp_path, 2)
    release = v1[0]
    first = tmp_path / "first" / release["slug"]
    second = tmp_path / "second" / release["slug"]
    plan = preview(lib, v1, roots[:1])
    assert not first.exists() and not lib.inventory() and not lib.history()
    assert release["digest"] in "\n".join(plan.details)
    plan.apply(lib, Snapshot(), None)
    install = lib.history()[0]["id"]
    row = installed(lib, TEAM, release)
    assert row.team_version == "R1" and row.team_release_id == 1 and row.pkg.version == "0.1"
    assert row.origin == origin(TEAM) and row.targets == {roots[0]: release["slug"]}
    assert row.folder == source(row, lib) and shareable(row)
    assert not second.exists()
    assert preview(lib, v1, roots[:1]) is None
    assert not installed(lib, OTHER, release)
    info = json.dumps(lib.state["items"][row.key], ensure_ascii=False)
    assert (
        str(tmp_path) not in info and "author-" not in info and "private instructions" not in info
    )
    monkeypatch.setattr(manager, "Catalog", lambda *args: pytest.fail("no team URL fetch"))
    assert lib.check([row]) == ({}, [])
    update = apply(lib, v2, roots[1:])
    assert inspect(first).digest == inspect(second).digest == v2[0]["digest"]
    assert installed(lib, TEAM, release).team_version == "R2"
    rollback = apply(lib, (dict(release, current=False), v1[1]), [])
    assert inspect(first).digest == inspect(second).digest == release["digest"]
    assert installed(lib, TEAM, release).team_version == "R1"
    lib.restore(rollback)
    assert inspect(first).digest == inspect(second).digest == v2[0]["digest"]
    assert installed(lib, TEAM, release).team_version == "R2"
    lib.restore(update)
    assert inspect(first).digest == release["digest"] and not second.exists()
    assert installed(lib, TEAM, release).team_version == "R1"
    lib.restore(install)
    assert not lib.inventory() and not first.exists()


def test_identical_bytes_new_label_only_updates_records_and_rejects_old_row(tmp_path, local):
    lib, roots = local
    first = download(tmp_path)
    second = download(tmp_path, 2, body="private instructions 1")
    apply(lib, first, [])
    row = installed(lib, TEAM, first[0])
    assert not row.targets and row.team_version == "R1"
    apply(lib, first, roots)
    row = installed(lib, TEAM, first[0])
    event = apply(lib, second, [])
    assert lib.history()[0]["files"] == []
    assert installed(lib, TEAM, first[0]).team_version == "R2"
    with pytest.raises(LibraryError):
        lib.uninstall([row], roots)
    lib.restore(event)
    assert installed(lib, TEAM, first[0]).team_version == "R1"


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", True),
        ("id", 0),
        ("team_id", OTHER),
        ("slug", "other"),
        ("digest", "f" * 64),
        ("name", "changed"),
        ("state", "retired"),
        ("state", "pending"),
        ("passed", False),
        ("version", ""),
        ("version", "a\nb"),
        ("description", "substitution"),
        ("package_version", "2"),
    ],
)
def test_reject_unapproved_or_mismatched_download(tmp_path, local, field, value):
    lib, roots = local
    release, raw = download(tmp_path)
    with pytest.raises(TeamError):
        preview(lib, (dict(release, **{field: value}), raw), roots)
    assert not lib.inventory() and not lib.history()


def test_identity_and_content_are_pinned_to_team_release(tmp_path, local):
    lib, roots = local
    v1, v2 = download(tmp_path), download(tmp_path, 2)
    apply(lib, v1, roots[:1])
    for data in [(v1[0], v2[1]), (dict(v2[0], id=1), v2[1]), (dict(v2[0], version="R1"), v2[1])]:
        with pytest.raises(TeamError):
            preview(lib, data, roots)
    with pytest.raises(LibraryError, match="同名"):
        preview(lib, v2, roots[:1], OTHER)
    apply(lib, v2, roots[1:], OTHER)
    assert installed(lib, TEAM, v2[0]).pkg.digest == v1[0]["digest"]
    assert installed(lib, OTHER, v2[0]).pkg.digest == v2[0]["digest"]
    with pytest.raises(TeamError):
        preview(lib, v1, [], "https://invalid.local")
    row = installed(lib, TEAM, v1[0])
    forged = Candidate(origin(TEAM), row.pkg.slug, row.folder, row.pkg)
    with pytest.raises(LibraryError, match="团队目录"):
        lib.update([(row, forged)])
    with pytest.raises(LibraryError, match="团队目录"):
        lib.update([(row, forged)], local=roots[1])
    with pytest.raises(LibraryError, match="团队目录"):
        lib.install([forged], [])


def test_local_modifications_before_and_after_preview_survive_and_adoption_blocks_switch(
    tmp_path, local
):
    lib, roots = local
    v1, v2 = download(tmp_path), download(tmp_path, 2)
    apply(lib, v1, roots)
    before = installed(lib, TEAM, v1[0])
    plan = preview(lib, v2, [])
    doc = tmp_path / "second" / v1[0]["slug"] / "SKILL.md"
    doc.write_text(doc.read_text(encoding="utf8") + "\nlocal changes", encoding="utf8")
    with pytest.raises(LibraryError):
        plan.apply(lib, Snapshot(), None)
    assert "local changes" in doc.read_text(encoding="utf8")
    assert inspect(tmp_path / "first" / before.pkg.slug).digest == before.pkg.digest
    with pytest.raises(TeamError, match="本地修改"):
        source(before, lib)
    row = installed(lib, TEAM, v1[0])
    assert not shareable(row)
    with pytest.raises(TeamError, match="本地修改"):
        preview(lib, v2, [])
    lib.update([(row, lib.local_candidate(row, roots[1]))], local=roots[1])
    adopted = installed(lib, TEAM, v1[0])
    assert not adopted.needs_sync() and adopted.pkg.digest != before.pkg.digest
    with pytest.raises(TeamError, match="本地改进"):
        preview(lib, v2, [])
    assert "local changes" in doc.read_text(encoding="utf8")


@pytest.mark.parametrize("warehouse_only", [False, True])
def test_snapshot_tampering_and_external_conflicts_after_preview(tmp_path, local, warehouse_only):
    lib, roots = local
    v1, v2 = download(tmp_path), download(tmp_path, 2)
    target = [] if warehouse_only else roots
    apply(lib, v1, target)
    plan = preview(lib, v2, target)
    (lib.object(v2[0]["digest"]) / "SKILL.md").write_bytes(b"modified")
    with pytest.raises(LibraryError):
        plan.apply(lib, Snapshot(), None)
    row = installed(lib, TEAM, v1[0])
    assert not row.needs_sync() and row.pkg.digest == v1[0]["digest"]
    assert len(lib.history()) == 1
    (row.folder / "SKILL.md").write_bytes(b"modified")
    with pytest.raises(TeamError, match="变化"):
        source(row, lib)
    with pytest.raises(TeamError, match="快照"):
        preview(lib, v2, [])


def test_writable_local_source_only_and_collision(tmp_path, local):
    lib, roots = local
    data = download(tmp_path)
    folder = tmp_path / "first" / data[0]["slug"]
    folder.mkdir()
    doc = folder / "SKILL.md"
    doc.write_bytes((tmp_path / "author-1" / "SKILL.md").read_bytes())
    (row,) = lib.inventory()
    assert not row.managed and shareable(row) and source(row, lib) == folder
    with pytest.raises(LibraryError, match="同名"):
        preview(lib, data, roots)
    doc.write_bytes(doc.read_bytes() + b"\nnew")
    with pytest.raises(TeamError):
        source(row, lib)
    lib.configure(roots[0], active=True, readonly=True)
    (readonly,) = lib.inventory()
    assert not shareable(readonly)
    with pytest.raises(TeamError):
        source(readonly, lib)
    with pytest.raises(LibraryError):
        source(row, lib)


def test_local_skill_improvement_approved_as_exact_new_release_and_undo(tmp_path, local):
    lib, roots = local
    initial = download(tmp_path, name="weekly")
    apply(lib, initial, roots)
    row = installed(lib, TEAM, initial[0])
    target = tmp_path / "first" / "weekly"
    proposal = Proposal(
        IMPROVE, "生成验收周报", "核对周报中的本周实际值", "", [], "weekly", location(target)
    )
    plan = prepare(lib, Snapshot(), None, "improve", proposal, row, [])
    plan.apply(lib, Snapshot(), None)
    edit_id = lib.history()[0]["id"]
    revised = installed(lib, TEAM, initial[0])
    assert revised.team_version == "R1" and revised.pkg.digest != row.pkg.digest
    assert inspect(target) == inspect(tmp_path / "second" / "weekly") == revised.pkg
    assert lib.state["items"][row.key]["upstream_digest"] == row.pkg.digest
    raw = pack(source(revised, lib), revised.pkg.digest)
    approved = dict(initial[0], id=2, version="R2", digest=revised.pkg.digest)
    with pytest.raises(TeamError, match="本地改进"):
        preview(lib, (dict(initial[0], digest=revised.pkg.digest), raw), roots)
    with pytest.raises(TeamError, match="本地改进"):
        preview(lib, download(tmp_path, 3, name="weekly"), roots)
    accepted_id = apply(lib, (approved, raw), roots)
    assert lib.history()[0]["files"] == []
    accepted = installed(lib, TEAM, approved)
    assert accepted.team_version == "R2" and accepted.pkg == revised.pkg
    assert lib.state["items"][row.key]["upstream_digest"] == revised.pkg.digest
    lib.restore(accepted_id)
    assert lib.state["items"][row.key]["upstream_digest"] == row.pkg.digest
    assert installed(lib, TEAM, initial[0]).pkg == revised.pkg
    lib.restore(edit_id)
    assert installed(lib, TEAM, initial[0]).pkg == row.pkg
    assert inspect(target) == inspect(tmp_path / "second" / "weekly") == row.pkg


def test_personal_creation_and_identical_team_bytes_never_take_over_each_other(tmp_path, local):
    lib, roots = local
    proposal = Proposal(CREATE, "汇总周报", "核对本周实际数据", "", [], "weekly")
    plan = prepare(lib, Snapshot(), None, "improve", proposal, None, roots[:1])
    plan.apply(lib, Snapshot(), None)
    (personal,) = lib.inventory()
    lib.label([personal.key], tags=["个人"], favorite=True)
    pkg = personal.pkg
    info = dict(
        id=1,
        state="published",
        passed=True,
        current=True,
        version="R1",
        digest=pkg.digest,
        slug=pkg.slug,
        name=pkg.name,
        description=pkg.description,
        package_version=pkg.version,
    )
    data = info, pack(source(personal, lib), pkg.digest)
    with pytest.raises(LibraryError, match="同名"):
        preview(lib, data, roots[:1])
    apply(lib, data, roots[1:])
    team_row = installed(lib, TEAM, info)
    assert not team_row.favorite and not team_row.tags
    assert team_row.key != personal.key and team_row.pkg == pkg
    with pytest.raises(LibraryError, match="同名"):
        preview(lib, data, roots[1:], OTHER)
    with pytest.raises(LibraryError, match="同名"):
        lib.sync([personal], roots[1:])
    with pytest.raises(LibraryError, match="同名"):
        lib.sync([team_row], roots[:1])
    lib.uninstall([personal], [], remove=True)
    removed = lib.history()[0]["id"]
    assert installed(lib, TEAM, info).targets == team_row.targets
    attachment = apply(lib, data, roots[:1])
    with pytest.raises(LibraryError, match="后续变更"):
        lib.restore(removed)
    lib.restore(attachment)
    lib.restore(removed)
    restored = next(row for row in lib.inventory() if row.key == personal.key)
    assert restored.favorite and restored.tags == ("个人",)
    assert not restored.team_version and restored.origin == ""
    lib.uninstall([team_row], [], remove=True)
    assert installed(lib, TEAM, info) is None
    assert inspect(tmp_path / "first" / "weekly") == pkg
    lib.restore(lib.history()[0]["id"])
    assert installed(lib, TEAM, info).team_version == "R1"
    assert inspect(tmp_path / "second" / "weekly") == pkg


@pytest.mark.parametrize("version_change,add_target", [(True, False), (False, True), (True, True)])
def test_recheck_retained_team_targets_before_metadata_only_acceptance(
    tmp_path, local, version_change, add_target
):
    lib, roots = local
    data = download(tmp_path, name="weekly")
    apply(lib, data, roots[:1])
    release, raw = data
    next_release = dict(release, id=2, version="R2") if version_change else release
    plan = preview(lib, (next_release, raw), roots[1:] if add_target else [])
    doc = tmp_path / "first" / "weekly" / "SKILL.md"
    changed = doc.read_bytes() + b"\nlocal changes"
    doc.write_bytes(changed)
    with pytest.raises(LibraryError, match="本地来源"):
        plan.apply(lib, Snapshot(), None)
    assert doc.read_bytes() == changed
    assert not (tmp_path / "second" / "weekly").exists()
    assert installed(lib, TEAM, release).team_version == "R1"
    assert len(lib.history()) == 1


def test_publisher_rejects_stale_source_metadata_and_interrupted_transactions(tmp_path, local):
    lib, roots = local
    data = download(tmp_path)
    apply(lib, data, roots[:1])
    row = installed(lib, TEAM, data[0])
    for invalid in [
        replace(row, origin=origin(OTHER)),
        replace(row, pkg=replace(row.pkg, slug="other")),
    ]:
        with pytest.raises(TeamError):
            source(invalid, lib)
    (tmp_path / "first" / ".sm-old-unverified").mkdir()
    with pytest.raises(LibraryError, match="原件"):
        source(row, lib)


def test_mixed_personal_catalog_and_team_updates_keep_independent_histories(tmp_path, local):
    lib, roots = local
    first, second = download(tmp_path), download(tmp_path, 2)
    folder = tmp_path / "author-1"
    with Catalog(folder, lib.folder) as catalog:
        lib.install(catalog.rows, roots[:1])
    (personal,) = lib.inventory()
    lib.label([personal.key], tags=["文件夹"])
    apply(lib, first, roots[1:])
    team_row = installed(lib, TEAM, first[0])
    assert team_row.folder == personal.folder and team_row.key != personal.key
    lib.label([team_row.key], tags=["团队"])
    (folder / "SKILL.md").write_bytes(
        (folder / "SKILL.md").read_bytes() + b"\npersonal source update"
    )
    offers, errors = lib.check(lib.inventory())
    assert not errors and set(offers) == {personal.key}
    lib.update([(personal, offers[personal.key])])
    personal_change = lib.history()[0]["id"]
    with pytest.raises(LibraryError, match="刷新"):
        source(personal, lib)
    team_change = apply(lib, second, [])
    rows = {r.key: r for r in lib.inventory()}
    assert rows[personal.key].pkg == inspect(folder)
    assert rows[personal.key].tags == ("文件夹",) and not rows[personal.key].team_release_id
    assert rows[team_row.key].pkg.digest == second[0]["digest"] and rows[team_row.key].tags == (
        "团队",
    )
    lib.restore(personal_change)
    assert installed(lib, TEAM, second[0]).team_version == "R2"
    lib.restore(team_change)
    assert {r.pkg.digest for r in lib.inventory()} == {first[0]["digest"]}
