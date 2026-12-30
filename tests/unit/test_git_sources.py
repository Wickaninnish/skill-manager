"""Check the Git process boundary without a network, repository or user settings."""

import os
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from skill_manager.library import sources
from skill_manager.library.packages import LibraryError

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Git for Windows path limitations")


@pytest.mark.parametrize(
    "directory", ["普通 目录", "中文 空格" * 20, "s" * 120], ids=["short", "unicode", "ascii"]
)
@pytest.mark.parametrize("fail", [False, True])
def test_git_uses_a_short_workspace_and_keeps_previews_in_the_library(
    hook_workspace, monkeypatch, directory, fail
):
    cache = hook_workspace / directory
    deep = directory != "普通 目录"
    temp = hook_workspace / "临时 目录"
    for path in (cache, temp):
        path.mkdir()
    monkeypatch.setattr(sources.tempfile, "tempdir", str(temp))
    monkeypatch.setattr(sources.shutil, "which", lambda _: "git.exe")
    monkeypatch.setenv("GIT_DIR", "outside")
    monkeypatch.setenv("SSH_ASKPASS", "outside")
    url = "https://example.invalid/project.git"
    calls = []

    def run(argv, *, cwd, env, stdin, **kwargs):
        assert argv[:3] == ["git.exe", "-c", "core.longpaths=true"]
        assert cwd.parent == (temp if deep else cache)
        assert len(str(cwd / "repo/.git").encode("utf8")) <= 220
        assert cwd.is_dir() and not kwargs.get("shell")
        assert stdin == subprocess.DEVNULL and env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_ALLOW_PROTOCOL"] == "https"
        assert env["GIT_CONFIG_GLOBAL"] == os.devnull and env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert "GIT_DIR" not in env and "SSH_ASKPASS" not in env
        calls.append(cwd)
        if "archive" in argv:
            assert argv[3:6] == ["-C", "repo", "archive"]
            archive = Path(argv[argv.index("-o") + 1])
            assert archive.parent == cwd
            if fail:
                archive.write_bytes(b"partial")
                return subprocess.CompletedProcess(argv, 1)
            with ZipFile(archive, "w") as z:
                z.writestr("skills/a/SKILL.md", "---\nname: a\n---\ntext")
        else:
            assert argv[3:] == ["clone", "--depth=1", "--no-checkout", "--", url, "repo"]
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(sources.subprocess, "run", run)
    if fail:
        with pytest.raises(LibraryError, match="Git 拉取失败"):
            sources.Catalog(url, cache)
    else:
        with sources.Catalog(url, cache) as catalog:
            (row,) = catalog.rows
            assert row.subdir == "skills/a" and row.path.parents[3].samefile(cache)
            assert not list(temp.iterdir())
    assert len(calls) == 2 and calls[0] == calls[1]
    assert not list(temp.iterdir()) and not list(cache.iterdir())


@pytest.mark.parametrize("redirect", [False, True])
def test_git_aborts_before_launch_if_the_short_workspace_is_unavailable(
    hook_workspace, monkeypatch, redirect
):
    cache = hook_workspace / ("中文 空格" * 25)
    temp = hook_workspace / ("临时" if redirect else "临时" * 50)
    for path in (cache, temp):
        path.mkdir()
    monkeypatch.setattr(sources.tempfile, "tempdir", str(temp))
    monkeypatch.setattr(sources.shutil, "which", lambda _: "git.exe")
    if redirect:
        linked = sources.linked
        monkeypatch.setattr(sources, "linked", lambda p: p == temp or linked(p))
    monkeypatch.setattr(
        sources.subprocess, "run", lambda *a, **kw: pytest.fail("Git must not be started")
    )
    with pytest.raises(LibraryError, match="重定向" if redirect else "过长"):
        sources.Catalog("https://example.invalid/project.git", cache)
    assert not list(temp.iterdir()) and not list(cache.iterdir())
