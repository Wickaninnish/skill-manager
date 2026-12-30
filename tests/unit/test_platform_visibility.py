"""A registered directory may be visible to more than one native client."""

from pathlib import Path

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare, scan


def skill(folder, body, *, name="audit"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: audit task\n---\n{body}", encoding="utf8"
    )
    return folder


@pytest.mark.parametrize(
    "user_root,project_root,hosts",
    [
        (".config/opencode/skills", ".opencode/skills", ["OpenCode"]),
        (".agents/skills", ".claude/skills", ["OpenCode"]),
        (".claude/skills", ".claude/skills", ["Claude Code", "OpenCode"]),
        (".agents/skills", ".qoder/skills", ["Qoder"]),
        (".agents/skills", ".agents/skills", ["OpenCode", "Qoder"]),
    ],
)
def test_warn_before_writing_a_competing_version_and_clear_on_undo(
    tmp_path, user_root, project_root, hosts
):
    home, project = tmp_path / "home", tmp_path / "project"
    original = skill(home / user_root / "audit", "personal")
    target = project / project_root
    target.mkdir(parents=True)
    source = skill(tmp_path / "input", "project")
    lib = Library(tmp_path / "store", home)
    lib.discover(home, project)
    rid = lib.register("target", target)
    with Catalog(source) as catalog:
        plan = prepare(lib, Snapshot(), project, "install", catalog.rows, [rid])
    conflicts = [i for i in plan.predicted.issues if i.rule == "client-ambiguity"]
    assert len(conflicts) == 1
    (issue,) = conflicts
    assert issue.level == "警告"
    assert all(host in issue.title for host in hosts)
    assert "同时启用" not in issue.title and "Codex" not in issue.title
    assert issue.title in "\n".join(plan.details)
    assert str(original) in "\n".join(plan.details)
    assert not list(target.iterdir()) and not lib.history()
    report = plan.apply(lib, Snapshot(), project)
    assert {i.signature for i in report.issues if i.rule == issue.rule} == {issue.signature}
    assert all(not u.active for u in report.units.values())
    undo = prepare(lib, Snapshot(), project, "restore", lib.last_event_id)
    restored = undo.apply(lib, Snapshot(), project)
    assert not any(i.rule == issue.rule for i in restored.issues)
    assert (original / "SKILL.md").read_text(encoding="utf8").endswith("personal")


@pytest.mark.parametrize(
    "other,root,name,text",
    [
        ("B", ".opencode", "audit", "different project"),
        ("A", ".qoder", "audit", "different client"),
        ("A", ".claude", "another", "different name"),
        ("A", ".agents", "audit", "original"),
    ],
)
def test_no_client_warning_for_isolated_or_identical_copies(tmp_path, other, root, name, text):
    home = tmp_path / "home"
    skill(tmp_path / "A/.opencode/skills/audit", "original")
    skill(tmp_path / other / root / "skills" / name, text, name=name)
    lib = Library(tmp_path / "library", home)
    for path in ("A", "B"):
        lib.discover(home, tmp_path / path)
    report = scan(lib, Snapshot(), tmp_path / "A")
    assert len(report.units) == 2
    assert not any(i.rule == "client-ambiguity" for i in report.issues)


def test_qoder_zip_alias_has_an_actionable_location_without_renaming(tmp_path):
    project = tmp_path / "A"
    folder = skill(project / ".qoder/skills/gemini-skill-xyz", "do not rename")
    lib = Library(tmp_path / "library")
    lib.discover(tmp_path / "home", project)
    result = scan(lib, Snapshot(), project)
    (issue,) = [i for i in result.issues if i.rule == "client-alias"]
    assert "audit" in issue.evidence and folder.name in issue.evidence
    assert "Location" in issue.advice and "Qoder" in issue.title
    (unit,) = result.units.values()
    assert unit.path == Path(folder) and unit.name == "audit"
    assert not unit.active and not lib.history()
