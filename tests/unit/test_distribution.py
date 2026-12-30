"""The release builder must catch stale binaries and local data before distribution."""

import re
import runpy
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture(scope="module")
def release():
    script = Path(__file__).resolve().parents[2] / "scripts" / "build_desktop.py"
    return SimpleNamespace(**runpy.run_path(str(script)))


def test_portable_manual_links_and_screenshot_survive_relocation(release, tmp_path):
    target = tmp_path / "技能 manager"
    target.mkdir()
    release.copy_manuals(target)
    guide = (target / "使用说明.md").read_text(encoding="utf8")
    team = (target / "团队部署.md").read_text(encoding="utf8")
    assert (target / "images/project.png").read_bytes() == (
        release.ROOT / "docs/images/project.png"
    ).read_bytes()
    for page in (guide, team):
        for ref in re.findall(r"\]\(([^)]+)\)", page):
            if ref.startswith(("https://", "#")):
                continue
            name, _, anchor = ref.partition("#")
            file = target / name
            assert file.resolve().is_relative_to(target.resolve()) and file.is_file(), ref
            if anchor:
                assert file.name == "团队部署.md" and "# " + anchor in team
    site = "https://wickaninnish.github.io/skill-manager/"
    for path in ("", "guides/codex-skills/", "en/"):
        assert f"]({site}{path})" in guide
    assert "](团队部署.md#脚本的执行权限)" in guide


@pytest.mark.parametrize(
    "private",
    [
        "learning.db",
        "LIBRARY.db-wal",
        ".env.local",
        "project/.codex/hooks.json",
        "team-service/team.db-journal",
        "operator.team-token",
        "server.key",
        "server.pem",
        "server.pfx",
        "sessions/turn.jsonl",
        ".sm-old-example/SKILL.md",
    ],
)
def test_release_excludes_private_runtime_data(release, tmp_path, private):
    file = tmp_path / "App" / private
    file.parent.mkdir(parents=True)
    file.write_bytes(b"private")
    with pytest.raises(RuntimeError, match="local data"):
        release.package_files(tmp_path / "App")


def test_release_checks_current_module_even_when_old_build_is_runnable(release, tmp_path):
    source = tmp_path / "app.py"
    source.write_text("flag = True")
    release.verify_module(source, compile(source.read_bytes(), "app.py", "exec"))
    for stale in (None, compile("flag = False", "app.py", "exec")):
        with pytest.raises(RuntimeError, match="does not match"):
            release.verify_module(source, stale)


def test_release_verifies_exact_files_and_contents(release, tmp_path):
    target = tmp_path / "App"
    target.mkdir()
    (target / "使用说明.md").write_bytes(b"new")
    files = release.package_files(target)
    assert list(files) == ["App/使用说明.md"]
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("App/使用说明.md", b"new")
    release.verify_zip(archive, files)
    (target / "使用说明.md").write_bytes(b"old")
    with pytest.raises(RuntimeError, match="content differs"):
        release.verify_zip(archive, files)
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr("App/traces.log", b"")
    with pytest.raises(RuntimeError, match="different files"):
        release.verify_zip(archive, files)
