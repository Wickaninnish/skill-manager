"""Storage and transaction names can be much longer than an installed skill."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest

from skill_manager.library.availability import Snapshot, clean_path
from skill_manager.library.manager import Library
from skill_manager.library.packages import inspect
from skill_manager.library.paths import io_path
from skill_manager.library.projects import Journal
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare
from skill_manager.team.bundle import pack
from skill_manager.team.integration import prepare_install


@pytest.fixture
def workspace(tmp_path):
    # Clean up through the Windows extended namespace even when an assertion
    # fails with a deep intermediate object still in the temporary directory.
    base = str(tmp_path.resolve())
    if os.name == "nt" and not base.startswith("\\\\?\\"):
        base = "\\\\?\\UNC\\" + base[2:] if base.startswith("\\\\") else "\\\\?\\" + base
    with TemporaryDirectory(dir=base) as tmp:
        yield clean_path(tmp)


def padded(base: Path, char: str, length: int) -> Path:
    # POSIX counts UTF-8 bytes per component. Also leave room for SQLite
    # journals in builds with a 512-byte absolute database filename limit.
    def segment(size):
        if os.name == "posix" and char == "库":
            return (char * min(6, size)).ljust(size, "d")
        return char * size

    while length - len(str(base)) > 80:
        base = base / segment(60)
    return base / segment(max(1, length - len(str(base)) - 1))


def install(lib, rid, author, number):
    (author / "SKILL.md").write_text(
        f"---\nname: brief\ndescription: review\n---\nRevision {number}\n", encoding="utf8"
    )
    pkg = inspect(author)
    release = dict(
        id=number,
        name=pkg.name,
        slug=pkg.slug,
        digest=pkg.digest,
        version=f"v{number}",
        state="published",
        passed=True,
        current=True,
    )
    plan = prepare_install(lib, Snapshot(), None, "ab" * 16, release, pack(author), [rid])
    assert plan and not any(u.problem for u in plan.predicted.units.values())
    if (author / "scripts").is_dir():
        assert "新增可执行内容  scripts/" in "\n".join(plan.details)
    plan.apply(lib, Snapshot(), None)
    return pkg


@pytest.mark.parametrize("repo_size,platform_size", [(178, 80), (210, 80), (80, 224)])
def test_team_preview_update_reopen_and_undo_across_path_boundary(
    workspace, repo_size, platform_size
):
    repo = padded(workspace, "库", repo_size)
    target = padded(workspace, "平", platform_size)
    io_path(target).mkdir(parents=True)
    author = workspace / "src"
    author.mkdir()
    lib = Library(repo)
    rid = lib.register("平台", target)
    first = install(lib, rid, author, 1)
    second = install(lib, rid, author, 2)
    assert inspect(target / "brief") == second
    lib = Library(repo)
    assert inspect(lib.object(first.digest)).digest == first.digest
    assert len(lib.history()) == 2 and not lib._recovery_blocks()
    undo = prepare(lib, Snapshot(), None, "restore", lib.history()[0]["id"])
    undo.apply(lib, Snapshot(), None)
    assert inspect(target / "brief") == first
    assert not Library(repo)._recovery_blocks()
    assert [p.name for p in io_path(target).iterdir()] == ["brief"]
    assert not any(p.name.startswith(".stage-") for p in lib.objects.iterdir())
    assert lib.roots[rid]["path"] == str(target)


@pytest.mark.parametrize("repo_size,platform_size", [(241, 70), (82, 258), (311, 280)])
def test_governance_and_team_when_the_folder_itself_is_long(workspace, repo_size, platform_size):
    repo = padded(workspace, "库", repo_size)
    target = padded(workspace, "平", platform_size)
    io_path(target).mkdir(parents=True)
    author = workspace / "a"
    author.mkdir()
    lib = Library(repo)
    journal = Journal(repo, author)
    journal.ignore("saved", True)
    assert "saved" in Journal(repo, author).ignored()
    rid = lib.register("平台", target)
    first = install(lib, rid, author, 1)
    second = install(lib, rid, author, 2)
    assert inspect(target / "brief") == second
    lib = Library(repo)
    assert lib.inventory()[0].status[rid] == "已同步"
    assert not lib.errors
    prepare(lib, Snapshot(), None, "restore", lib.history()[0]["id"]).apply(lib, Snapshot(), None)
    assert inspect(target / "brief") == first
    assert not Library(repo)._recovery_blocks()


def test_deep_script_is_included_in_preview_and_restored_snapshot(workspace):
    author = workspace / "a"
    (author / "scripts").mkdir(parents=True)
    rel = Path("scripts") / ("x" * 34 + ".py")
    (author / rel).write_text("print(42)", encoding="utf8")
    target = workspace / "t"
    target.mkdir()
    lib = Library(padded(workspace, "库", 174))
    rid = lib.register("平台", target)
    pkg = install(lib, rid, author, 1)
    assert inspect(lib.object(pkg.digest)).digest == pkg.digest
    assert (target / "brief" / rel).read_text(encoding="utf8") == "print(42)"
    assert len(lib.history()) == 1 and not lib._recovery_blocks()


@pytest.mark.parametrize("mode", ["folder", "file", "zip", "tree"])
def test_long_local_source_refresh_and_restore_uses_original_location(workspace, mode):
    root = padded(workspace, "文", 276)
    src = root / "包"
    io_path(src).mkdir(parents=True)
    doc = src / "SKILL.md"
    archive = root / "测试.zip"
    origin = {"folder": src, "file": doc, "zip": archive, "tree": root}[mode]
    lib = Library(workspace / "repo")
    target = workspace / "t"
    target.mkdir()
    rid = lib.register("平台", target)
    for version in (1, 2):
        value = f"---\nname: brief\ndescription: check\nversion: '{version}'\n---\nTest"
        io_path(doc).write_text(value, encoding="utf8")
        if mode == "zip":
            with ZipFile(io_path(archive), "w") as bundle:
                bundle.writestr("SKILL.md", value)
        if version == 1:
            with Catalog(origin, lib.folder) as catalog:
                assert clean_path(catalog.origin) == (src if mode == "file" else origin)
                lib.install(catalog.rows, [rid])
        else:
            (row,) = lib.inventory()
            offers, errors = lib.check([row])
            assert not errors and row.key in offers
            lib.update([(row, offers[row.key])])
        assert inspect(target / "brief").version == str(version)
    lib.restore(lib.last_event_id)
    assert inspect(target / "brief").version == "1"
