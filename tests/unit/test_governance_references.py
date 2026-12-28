"""Reference findings must be precise enough to underwrite a file repair."""

from skill_manager.library.availability import Snapshot
from skill_manager.library.diagnostics import diagnose
from skill_manager.library.health import cases
from skill_manager.library.manager import Library
from skill_manager.library.validation import prepare, receipt, scan


def make_skill(path, body, name="demo"):
    path.mkdir(parents=True)
    doc = f"---\nname: {name}\ndescription: test skill\n---\n{body}"
    (path / "SKILL.md").write_text(doc, encoding="utf-8")
    return path


def test_valid_links_and_examples_are_not_reported_as_missing(tmp_path):
    body = r"""[guide](references/guide(v1).md)
[guide](references/guide%28v1%29.md 'title')
[guide](references/guide\(v1\).md "title")
[guide](<references/guide(v1).md> "title")
[example](https://example.com/references/absent.md)
<!-- [example](references/comment.md) -->
<!-- [example](references/hidden.md)
[example](references/also-hidden.md)
-->
~~~md
[example](references/sample.md)
~~~
`[example](references/inline.md)`
"""
    target = make_skill(tmp_path / ".agents/skills/demo", body)
    (target / "references").mkdir()
    (target / "references/guide(v1).md").write_text("ok")
    lib = Library(tmp_path / "store", tmp_path)
    assert not scan(lib, Snapshot({target: True}, ""), tmp_path).issues


def test_balanced_link_is_repaired_once_and_rechecked_against_the_whole_package(tmp_path):
    body = """<!-- [skip](references/ignored.md) --> [read](<references/guide (v2).md> 'v2')
[read](./references/guide%20%28v2%29.md#part)
[read](references/guide%20(v2).md "title")
"""
    target = make_skill(tmp_path / ".agents/skills/demo", body)
    src = make_skill(tmp_path / ".codex/skills/demo", body)
    relative = "references/guide (v2).md"
    (src / "references").mkdir()
    (src / relative).write_text("new text")
    (src / "references/ignored.md").write_text("ignored")
    lib = Library(tmp_path / "store", tmp_path)
    snap = Snapshot({target: True, src: False}, "")
    report = scan(lib, snap, tmp_path)
    (issue,) = [i for i in report.issues if i.rule == "missing"]
    assert issue.missing == relative and "第 5 行" in issue.evidence
    (item,) = [c for c in cases(report) if c.batchable]
    request = (report.units[issue.ids[0]], item.candidates[0], relative)
    plan = prepare(lib, snap, tmp_path, "repair_many", [request])
    assert not (target / relative).exists()
    actual = plan.apply(lib, snap, tmp_path)
    assert (target / relative).read_text() == "new text"
    assert not (target / "references/ignored.md").exists()
    assert receipt(plan, actual)["verification"][0]["result"] == "已修复"
    (target / "changed.txt").write_text("external edit")
    assert receipt(plan, actual)["verification"][0]["result"] == "未核实"


def test_missing_parent_is_a_file_and_dynamic_paths_do_not_enter_batch(tmp_path):
    body = """[bad](references/foo.md)
[unsafe](%2e%2e/secret.txt)
[invalid](assets/x%00.md)
"""
    src = make_skill(tmp_path / ".codex/skills/demo", body)
    target = make_skill(tmp_path / ".agents/skills/demo", body)
    (src / "references").mkdir()
    (src / "references/foo.md").write_text("guide")
    (target / "references").write_text("already a file")
    lib = Library(tmp_path / "store", tmp_path)
    report = scan(lib, Snapshot({target: True, src: False}, ""), tmp_path)
    assert not any(c.batchable for c in cases(report))
    assert any(i.rule == "path" and "references/foo.md" in i.evidence for i in report.issues)
    assert not any(i.rule == "missing" for i in report.issues)


def test_cycle_ignore_signature_and_evidence_do_not_depend_on_catalog_order(tmp_path):
    a = make_skill(tmp_path / ".agents/skills/a", "$second", "first")
    b = make_skill(tmp_path / ".codex/skills/b", "$first", "second")
    lib = Library(tmp_path / "store", tmp_path)
    initial = scan(lib, Snapshot({a: True, b: True}, ""), tmp_path)
    reordered = diagnose(dict(reversed(list(initial.units.items()))))
    (one,) = [i for i in initial.issues if i.rule == "cycle"]
    (two,) = [i for i in reordered.issues if i.rule == "cycle"]
    assert one.signature == two.signature and one.evidence == two.evidence
