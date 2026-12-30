"""One release skill crosses all four stages. Everything lives in a temporary directory."""

import hashlib
import json
import time
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from skill_manager.library import codex_review, learning, retrospective, review_log, review_queue
from skill_manager.library.availability import Snapshot
from skill_manager.library.experience import (
    IMPROVE,
    PASSED,
    READ,
    REDO,
    UNKNOWN,
    Evidence,
    Task,
    compare,
    proposals,
)
from skill_manager.library.learning import Learning, location, sources
from skill_manager.library.manager import Library
from skill_manager.library.packages import digest
from skill_manager.library.projects import Journal, verify
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare, receipt, scan
from skill_manager.team.bundle import pack
from skill_manager.team.client import LocalClient
from skill_manager.team.integration import installed, prepare_install, source
from skill_manager.team.protocol import TeamError, decode_bundle, encode_bundle
from skill_manager.team.registry import Registry

TITLE = "交付 Windows 便携包"
BEFORE = "运行测试，构建 Windows 便携包。"
AFTER = BEFORE + "解压到新目录，启动程序并核对版本号。版本不符时暂停交付。"
PRIVATE = "仅供项目验收记录"


def _seed(folder, body):
    (folder / "scripts").mkdir(parents=True)
    (folder / "references").mkdir()
    (folder / "scripts/check.py").write_bytes(
        b"def same_version(expected, actual):\n    return expected == actual\n"
    )
    (folder / "references/check.md").write_text("记录版本与实际输出。", encoding="utf8")
    content = "---\nname: release\ndescription: 交付版本验收\nversion: '1.0'\n---\n"
    content += "# 交付\n\n" + body + "\n\n[核对清单](references/check.md)\n"
    (folder / "SKILL.md").write_text(content, encoding="utf8")


def _files(folder):
    return {
        f.relative_to(folder).as_posix(): f.read_bytes() for f in folder.rglob("*") if f.is_file()
    }


def _list(project, personal, custom, rules):
    return Snapshot({personal: True, custom: True, **rules}, "", project=project)


def _read(store, known, custom, end, stage):
    work = [
        Task(
            f"{stage}-{i}",
            f"turn-{stage}-{i}",
            end - i * 5,
            TITLE,
            "completed",
            [Evidence("release", location(custom), READ)],
            started=end - i * 5 - 2,
        )
        for i in range(4)
    ]
    store.ingest(work, {}, known, store.settings(), "", end + 1)


def _simulate_check():
    return [version == "2.2.0" for version in ("2.1.0", "2.2.0")]


def _review(store, advice, original):
    packet = retrospective.prepare(advice, store.tasks(), original)
    assert len(packet.ids) == 4 and packet.blocks[8] == BEFORE
    assert PRIVATE in packet.prompt and str(store.project) not in packet.prompt

    def response(*args, before_start, **kwargs):
        before_start()
        return json.dumps(
            dict(
                decision="revise",
                reason="两次返工缺少启动核对",
                evidence=[1, 2, 3, 4],
                paragraph=8,
                advice=AFTER,
                checks=["版本不同时暂停交付", "匹配时记录核验结果"],
            )
        )

    with patch.object(codex_review, "run_review", response):
        result = review_queue.analyze(store, "offline-fixture", packet, Event())
    proposed = retrospective.suggested(packet, result)
    return replace(proposed, review_advice=result["advice"]), packet, result


def _publish(owner, reviewer, reader, folder, code, base, version, check):
    pending = owner.call(
        "submit",
        bundle=encode_bundle(pack(folder, code)),
        digest=code,
        base=base,
        version=version,
        notes="核对 Windows 交付步骤",
    )["release"]
    assert pending["waiting"] == 1 and pending["failed"] == 1 and not pending["passed"]
    key = dict(id=pending["id"], revision=pending["revision"])
    with pytest.raises(TeamError) as err:
        reader.call("download", id=pending["id"], digest=code)
    assert err.value.status in (403, 404)
    with pytest.raises(TeamError) as err:
        reviewer.call("review", **key, approve=True, comment="尚未实测")
    assert err.value.status == 409
    with pytest.raises(TeamError) as err:
        owner.call("attest", **key, index=2, passed=True, comment="提交人自验")
    assert err.value.status == 403
    with pytest.raises(TeamError) as err:
        owner.call("review", **key, approve=True, comment="提交人自审")
    assert err.value.status == 403
    data = reviewer.call("inspect", id=pending["id"], digest=code)
    assert decode_bundle(data["bundle"]) == pack(folder, code)
    assert check() == [False, True]
    done = reviewer.call("attest", **key, index=2, passed=True, comment="错版暂停，匹配可用")[
        "release"
    ]
    assert done["passed"] and done["checks"] == 6 and not done["waiting"]
    release = reviewer.call(
        "review", id=done["id"], revision=done["revision"], approve=True, comment="已核对包和版本"
    )["release"]
    assert release["digest"] == code and release["current"] and release["version"] == version
    return release


def _install(reader, lib, rid, release, destination, expected_before, expected_after):
    downloaded = reader.call("download", id=release["id"], digest=release["digest"])
    plan = prepare_install(
        lib, Snapshot(), None, reader.team_id, release, decode_bundle(downloaded["bundle"]), [rid]
    )
    assert plan and release["digest"] in "\n".join(plan.details)
    assert _files(destination) == expected_before and destination.exists() == bool(expected_before)
    result = plan.apply(lib, Snapshot(), None)
    assert not any(receipt(plan, result)["unexpected"].values())
    current = installed(lib, reader.team_id, release)
    assert current.team_version == release["version"] and current.pkg.digest == release["digest"]
    assert _files(destination) == expected_after and digest(destination) == release["digest"]
    return lib.history()[0]["id"]


def journey(root, listing=_list, history=_read, check=_simulate_check, member_probe=None):
    """The optional probes let release QA repeat the same workflow with installed CLIs."""
    project = root / "Windows 项目"
    personal = root / "author" / ".codex" / "skills" / "release"
    custom = project / ".agents" / "skills" / "release"
    incoming = root / "Inbox" / "release"
    _seed(personal, "运行测试，生成通用构建产物。")
    _seed(incoming, BEFORE)
    custom.parent.mkdir(parents=True)
    generic = digest(personal)
    original = digest(incoming)
    old_files = _files(incoming)
    lib = Library(root / "author-data")
    lib.register("Codex", personal.parent)
    pid = lib.register("Windows", custom.parent)
    with Catalog(incoming, lib.folder) as catalog:
        install = prepare(lib, Snapshot(), project, "install", catalog.rows, [pid])
    assert not custom.exists() and not lib.history()
    install.apply(lib, Snapshot(), project)
    assert generic != original == digest(custom) and _files(custom) == old_files

    basic = listing(project, personal, custom, {})
    assert (
        basic.named("release") == {personal, custom}
        and basic.entries[personal]
        and basic.entries[custom]
    )
    assert any(i.rule == "collision" for i in scan(lib, basic, project).issues)
    rules = {personal: False, custom: True}
    exclusive = {"release": custom}
    profile = listing(project, personal, custom, rules)
    assert not verify(basic, profile, rules, exclusive)
    assert not any(i.rule == "collision" for i in scan(lib, profile, project).issues)
    journal = Journal(lib.folder, project)
    journal.save_rules(rules, {}, exclusive)
    assert Journal(lib.folder, project).plan() == (rules, exclusive)
    assert Journal(lib.folder, root).plan() == ({}, {})
    assert listing(project, personal, custom, {}).entries[personal]

    team = Registry(root / "demo-team")
    first = team.create("演练团队", "提交人")
    destination = root / "member" / ".claude" / "skills" / "release"
    destination.parent.mkdir(parents=True)
    guest = Library(root / "member-data")
    rid = guest.register("Claude Code", destination.parent)
    with ExitStack() as stack:

        def connect(token):
            client = stack.enter_context(closing(LocalClient(team.folder, token)))
            assert client.call("snapshot")["team_id"] == first["team_id"]
            return client

        owner = connect(first["token"])
        reviewer = connect(owner.call("add_member", name="验收人", role="reviewer")["token"])
        reader = connect(owner.call("add_member", name="使用人", role="reader")["token"])
        assert len({c.member_id for c in (owner, reviewer, reader)}) == 3
        reviewer.call(
            "suite",
            slug="release",
            revision=reviewer.call("snapshot")["team"]["revision"],
            cases=[
                dict(kind="file", value="scripts/check.py"),
                dict(kind="contains", value="Windows 便携包"),
                dict(kind="manual", value="独立核对产物版本，错版须暂停"),
            ],
        )
        row = next(r for r in lib.inventory() if pid in r.targets)
        old = _publish(owner, reviewer, reader, source(row, lib), original, 0, "R1", check)
        first_install = _install(reader, guest, rid, old, destination, {}, old_files)
        if member_probe:
            member_probe(destination, "R1")

        store = Learning(lib.folder, project)
        known = sources(lib.inventory(), lib.roots)
        at = int(time.time()) - 500
        store.ingest([], {}, known, store.settings(), "", at - 300)
        history(store, known, custom, at - 100, "pre")
        prior = store.tasks()
        assert len(prior) == 4
        for t, rating in zip(prior, [REDO, REDO, PASSED, PASSED], strict=True):
            assert set(t.uses) == {location(custom)} and t.uses[location(custom)].digest == original
            store.rate(t.key, rating)
            if rating == REDO:
                store.annotate(t.key, PRIVATE + "，解压后仍是旧版本")
        advice = next(p for p in proposals(store.tasks(), known) if p.kind == IMPROVE)
        assert advice.path == location(custom) and len(advice.tasks) == 4
        draft, packet, response = _review(store, advice, original)
        plan = prepare(lib, profile, project, "improve", draft, row, [])
        assert digest(custom) == original and AFTER in "\n".join(plan.details)
        review_log.verify(store, packet, response)
        applied = plan.apply(lib, profile, project)
        assert not any(receipt(plan, applied)["unexpected"].values())
        event = lib.history()[0]
        with patch.object(learning, "time", SimpleNamespace(time=lambda: at)):
            decision = store.decide(draft, "已采用", event["id"])
            assert store.anchor_change(lib, decision) == 1
        new_files = {
            **old_files,
            "SKILL.md": old_files["SKILL.md"].replace(BEFORE.encode(), AFTER.encode()),
        }
        updated = digest(custom)
        assert updated != original and digest(personal) == generic and digest(incoming) == original
        assert _files(custom) == new_files and _files(destination) == old_files
        assert PRIVATE.encode() not in b"".join(new_files.values())
        history(store, sources(lib.inventory(), lib.roots), custom, at + 100, "post")
        assert len(store.tasks()) == 8
        for t, rating in zip(store.tasks()[:4], [PASSED, PASSED, REDO, UNKNOWN], strict=True):
            assert set(t.uses) == {location(custom)} and t.uses[location(custom)].digest == updated
            store.rate(t.key, rating)
        record = store.history()[0]
        assert check() == [False, True]
        cases = [["通过", "已识别旧版"], ["通过", "已识别目标版"]]
        review_log.record_results(store, record, cases, review_log.results_for(store, record))
        result = compare(store.tasks(), record, event=event)
        a, b, verdict = result.summary()
        assert (a["passed"], a["rated"], b["passed"], b["rated"], b["count"]) == (2, 4, 2, 3, 4)
        assert verdict == "通过占比上升" and not result.omitted
        renewed = next(r for r in lib.inventory() if pid in r.targets)
        assert _files(source(renewed, lib)) == new_files and renewed.pkg.version == "1.0"
        new = _publish(
            owner, reviewer, reader, source(renewed, lib), updated, old["id"], "R2", check
        )
        assert digest(destination) == original
        second_install = _install(reader, guest, rid, new, destination, old_files, new_files)
        if member_probe:
            member_probe(destination, "R2")
        assert PRIVATE.encode() not in team.db.read_bytes()

        old_now = owner.call("detail", id=old["id"])["release"]
        restored = owner.call(
            "promote",
            id=old_now["id"],
            revision=old_now["revision"],
            base=new["id"],
            comment="切回上一团队版本",
        )["release"]
        assert restored["current"] and restored["digest"] == original
        assert digest(destination) == digest(custom) == updated
        lib.restore(event["id"])
        assert store.refresh_history(lib.history())[0]["state"] == "已撤回"
        assert review_log.results_for(store, record) == cases
        assert digest(custom) == original and digest(destination) == updated
        assert digest(personal) == generic and _files(custom) == old_files
        assert Journal(lib.folder, project).plan() == (rules, exclusive)
        guest.restore(second_install)
        assert digest(destination) == original and _files(destination) == old_files
        if member_probe:
            member_probe(destination, "undo-R2")
        guest.restore(first_install)
        assert not destination.exists() and not guest.inventory()
        assert digest(custom) == original and digest(personal) == generic
        new_detail = reader.call("detail", id=new["id"])
        old_detail = reader.call("detail", id=old["id"])
        assert new_detail["release"]["digest"] == updated
        assert old_detail["release"]["current"]
        for detail in (new_detail, old_detail):
            (approval,) = [d for d in detail["decisions"] if d["action"] == "approve"]
            assert approval["actor"] == "验收人"
        audit = [r["action"] for r in owner.call("audit")["audit"]]
        assert (
            audit.count("attest") == 2
            and audit.count("review") == 2
            and audit.count("promote") == 1
        )
        if member_probe:
            member_probe(destination, "removed")
        return {
            "personal": generic,
            "R1": original,
            "R2": updated,
            "pre": a,
            "post": b,
            "trend": verdict,
            "audit": audit,
            "files": sorted(new_files),
            "per_file": {
                stage: {path: hashlib.sha256(raw).hexdigest() for path, raw in files.items()}
                for stage, files in (("R1", old_files), ("R2", new_files))
            },
        }


def test_windows_release_personal_to_project_to_improvement_to_team_and_back():
    with TemporaryDirectory(prefix="journey-") as folder:
        journey(Path(folder))
