"""Preserve the author's execution scope on ZIP import without executing any file."""

import os
import stat
from zipfile import ZipFile, ZipInfo

import pytest

from skill_manager.library.availability import Snapshot
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError, inspect
from skill_manager.library.paths import io_path
from skill_manager.library.sources import Catalog
from skill_manager.library.validation import prepare

SCRIPT = b"#!/bin/sh\nexit 0\n"


def archive(path, system, mode):
    with ZipFile(io_path(path), "w") as bundle:
        bundle.writestr("demo/", b"")
        bundle.writestr("demo/SKILL.md", b"---\nname: demo\ndescription: sample\n---\nRead.\n")
        entry = ZipInfo("demo/scripts/check.sh")
        entry.create_system = system
        entry.external_attr = mode << 16
        bundle.writestr(entry, SCRIPT)
        bundle.writestr("demo/scripts/ordinary.sh", SCRIPT)


@pytest.mark.parametrize(
    "system,mode",
    [
        (3, 0o100644),
        (3, 0o100700),
        (3, 0o100750),
        (3, 0o100755),
        (3, 0o100744),
        (3, 0o100641),
        (3, 0o750),  # Some ZIP producers omit the Unix file type.
        (0, 0o100755),  # DOS attributes do not document a POSIX execution grant.
    ],
)
def test_zip_keeps_only_declared_execute_bits_through_install_and_undo(tmp_path, system, mode):
    path = tmp_path / "demo.zip"
    archive(path, system, mode)
    target = tmp_path / "skills"
    io_path(target).mkdir()
    lib = Library(tmp_path / "library")
    rid = lib.register("Codex", target)

    def check(folder):
        script = io_path(folder / "scripts/check.sh")
        value = stat.S_IMODE(script.stat().st_mode)
        assert script.read_bytes() == SCRIPT
        if os.name == "posix":
            assert value & 0o111 == (mode & 0o111 if system == 3 else 0)
            if system == 3:
                assert not value & 0o066 & ~mode
            assert not io_path(folder / "scripts/ordinary.sh").stat().st_mode & 0o111
        else:
            assert not value & 0o111
        return inspect(folder).digest

    with Catalog(path, lib.folder) as catalog:
        (choice,) = catalog.rows
        original = check(choice.path)
        preview = prepare(lib, Snapshot(), None, "install", catalog.rows, [rid])
    preview.apply(lib, Snapshot(), None)
    (row,) = Library(lib.folder).inventory()
    assert row.pkg.digest == original == check(row.folder) == check(target / "demo")
    lib.restore(lib.history()[0]["id"])
    assert not io_path(target / "demo").exists()


@pytest.mark.parametrize("mode", [0o104755, 0o102755, 0o101755, 0o120777, 0o010755, 0o040755])
def test_zip_rejects_privileged_and_non_file_entries(tmp_path, mode):
    path = tmp_path / "demo.zip"
    archive(path, 3, mode)
    with pytest.raises(LibraryError):
        Catalog(path, tmp_path)
    assert not list(io_path(tmp_path).glob("sm-source-*"))
