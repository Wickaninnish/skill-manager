"""Only temporary package folders or in-memory, synthetic ZIPs."""

import hashlib
import io
import json
import stat
import struct
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from skill_manager.library.packages import inspect
from skill_manager.library.paths import io_path
from skill_manager.team import bundle
from skill_manager.team.bundle import (
    evaluate,
    manifest,
    open_bundle,
    pack,
    safe_text,
    validate_cases,
    verified_files,
)
from skill_manager.team.protocol import TeamError

DOC = b"---\nname: weekly\ndescription: weekly report\nversion: 1.3\n---\nReview weekly"


def archive(*entries, doc=DOC):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
        if doc is not None:
            z.writestr("SKILL.md", doc)
        for name, body in entries:
            z.writestr(name, body)
    return raw.getvalue()


def rejected(raw):
    with pytest.raises(TeamError) as reason:
        with open_bundle(raw):
            pytest.fail("unexpected successful extraction")
    return str(reason.value)


def test_deterministic_archive_retains_files_and_empty_directories_without_running_scripts(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "private-publisher-folder"
    (folder / "references" / "empty").mkdir(parents=True)
    (folder / "scripts").mkdir()
    doc = DOC + b"\n[Guide](references/guide.md)\n[external](https://example.org/read)\n"
    (folder / "SKILL.md").write_bytes(doc)
    (folder / "README.md").write_text(
        "Use a token and the API key. Bearer token authentication.\n"
        "Authorization: Bearer <YOUR_TOKEN>\nAPI_KEY=your-key-here\n"
        "TOKEN=$TOKEN\npassword: <your password>\n",
        encoding="utf8",
    )
    (folder / "references" / "guide.md").write_text("private reference", encoding="utf8")
    (folder / "references" / "tokens.md").write_text("API examples", encoding="utf8")
    (folder / "scripts" / "demo.py").write_text(
        "#!/usr/bin/env python3\nimport os\nfrom pathlib import Path\nPath('executed').touch()\n"
        "token = os.getenv('API_KEY')\ndef test(token: str):\n    return token == 'token'\n"
        "raise RuntimeError('not to be run')\n",
        encoding="utf8",
    )
    (folder / "图.png").write_bytes(b"\x89PNG\0\1\xff")
    pkg = inspect(folder)
    raw = pack(folder, pkg.digest)
    assert raw == pack(folder) and folder.name.encode() not in raw
    with open_bundle(raw) as (copy, obj):
        assert pkg == obj and (copy / "references" / "empty").is_dir()
        records = manifest(copy)
        assert [r["path"] for r in records] == sorted(
            p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
        )
        for record in records:
            data = (folder / record["path"]).read_bytes()
            assert record["size"] == len(data)
            assert record["sha256"] == hashlib.sha256(data).hexdigest()
        results = evaluate(
            copy,
            [
                {"kind": "contains", "value": "Review weekly"},
                {"kind": "excludes", "value": "private reference"},
                {"kind": "file", "value": "scripts/demo.py"},
                {"kind": "trigger", "value": "create a weekly report"},
                {"kind": "avoid", "value": "draw a spaceship"},
            ],
        )
        assert len(results) == 8 and all(r["passed"] is True for r in results)
        assert set(results[0]) == {"name", "passed", "detail"}
        assert not (copy / "executed").exists() and not (tmp_path / "executed").exists()
        assert pack(copy) == raw
    assert not copy.exists()
    (folder / "SKILL.md").write_bytes(doc + b"new")
    with pytest.raises(TeamError, match="变化"):
        pack(folder, pkg.digest)


def test_evaluation_fails_missing_or_unsafe_links_and_cases_without_echoing_inputs():
    body = (
        b"\n[bad](../outside.txt)\n[more](references/missing_private_name.txt)\n"
        b"<!-- [ignored](inner) -->\n~~~\n[ignored](inner)\n~~~\n"
    )
    with open_bundle(archive(doc=DOC + body)) as (folder, _):
        results = evaluate(
            folder,
            [
                {"kind": "contains", "value": "private expectation"},
                {"kind": "excludes", "value": "Review weekly"},
                {"kind": "file", "value": "missing.txt"},
                {"kind": "trigger", "value": "spaceship"},
                {"kind": "avoid", "value": "weekly"},
            ],
        )
        assert [r["passed"] for r in results] == [True, True, False] + [False] * 5
        assert "2" in results[2]["detail"]
        wire = json.dumps(results, ensure_ascii=False)
        for marker in ("private", "outside", "Review weekly", "spaceship", folder.name):
            assert marker not in wire
    with open_bundle(archive(doc=b"---\nname: valid\n---\n")) as (folder, _):
        assert [r["passed"] for r in evaluate(folder, [])] == [False, False, True]


def test_manual_cases_need_separate_evidence_at_the_exact_case_index():
    cases = [
        {"kind": "contains", "value": "Review weekly"},
        {"kind": "manual", "value": "生成周报，预期包含异常原因"},
        {"kind": "file", "value": "SKILL.md"},
        {"kind": "manual", "value": "核对财务总额和预期值"},
    ]
    with open_bundle(archive()) as (folder, _):
        scores = evaluate(folder, cases)
    assert [s["passed"] for s in scores] == [True] * 4 + [False, True, False]
    for i in (2, 4):
        score = scores[i + 2]
        assert score["name"] == f"用例 {i} · 人工验收" and "待人工验收" in score["detail"]
        assert cases[i - 1]["value"] not in score["detail"]


def test_review_bytes_stay_bound_to_verified_digest_and_support_chinese_paths():
    filename = "参考/周报/要点.md"
    with open_bundle(archive((filename, b"original"))) as (folder, pkg):
        verified = verified_files(folder, pkg.digest)
        assert all(
            result["passed"] for result in evaluate(folder, [{"kind": "file", "value": filename}])
        )
        (folder / filename).write_bytes(b"changed before review")
        assert verified == {"SKILL.md": DOC, filename: b"original"}
        with pytest.raises(TeamError, match="变化"):
            verified_files(folder, pkg.digest)


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.local",
        ".git/config",
        ".ssh/key",
        ".cache/key",
        "refs/.env",
        "credentials.json",
        "secrets.yaml",
        "id_rsa",
        "tokens.txt",
        "build/report",
        "node_modules/mod/test.js",
        "__pycache__/a",
        "backup.zip",
        "store.db",
        "demo.log",
        "private.pem",
        "payload.dll",
        "../outside",
        "/outside",
        "C:/outside",
        "NUL.txt",
        "PRN",
        "file.txt:ADS",
        "wrong. ",
        "docs//other",
        "docs/./other",
        "docs/../other",
        "docs/～1. ",
        "ABCD~1.TXT",
        "folder/SKILL.md",
        "skill.md",
        "sKiLl.MD/sub",
        "folder/．ｅｎｖ",
        "folder/ｔｏｋｅｎ＝privatevalue/note.md",
        "ｇｈｐ＿12345678901234567890/report.txt",
        "secret=privatedata.md",
        "~/personal.txt",
        "folder／other",
        "folder/\u202efile",
        "too/" * 16 + "deep",
        "a" * 241,
    ],
)
def test_invalid_zip_paths_are_rejected_before_use(name):
    rejected(archive((name, b"private input")))


@pytest.mark.parametrize(
    "first,second",
    [
        ("Docs/a", "docs/b"),
        ("A", "a"),
        ("a", "a/sub"),
        ("a/", "A"),
        ("é/a", "e\u0301/b"),
        ("Straße/a", "strasse/b"),
        ("doc/abc", "doc/ＡＢＣ"),
    ],
)
def test_file_and_implicit_parent_directory_aliases(first, second):
    rejected(archive((first, b""), (second, b"")))


@pytest.mark.parametrize(
    "value",
    [
        "password='not-a-placeholder'",
        "api_key: abcdef123",
        "token: str = 'private-value'",
        "Authorization: Bearer S1nTheTic-Value",
        "AWS_SECRET_ACCESS_KEY=not-a-real-key",
        "sk-12345678901234567",
        "ghp_12345678901234567",
        "-----BEGIN RSA PRIVATE KEY-----",
        "https://user:password@example.com",
        "A1z" * 14 + "X",
        r"C:\Users\Someone\private",
        "file:///data/report",
        "来源/home/me/private",
        r"\\private-share\team\data",
        "/tmp/hidden.txt",
    ],
)
def test_sensitive_metadata_and_content_rejected_without_echo(value, tmp_path):
    with pytest.raises(TeamError) as reason:
        safe_text(value, 512)
    assert value not in str(reason.value)
    message = rejected(archive(("references/guide.txt", value.encode())))
    assert value not in message and "凭据" in message
    (tmp_path / "SKILL.md").write_bytes(DOC)
    (tmp_path / "README.md").write_bytes(value.encode())
    with pytest.raises(TeamError) as reason:
        pack(tmp_path)
    assert value not in str(reason.value) and str(tmp_path) not in str(reason.value)


@pytest.mark.parametrize(
    "header",
    [
        "",
        "description: no-name",
        "name: []",
        "name: 1",
        "name: CON",
        "name: invalid/path",
        "name: weekly\nname: duplicate",
        "name: weekly\nallowed: {item: one, item: two}",
        "name: &alias weekly\ndescription: *alias",
        "name: weekly\n<<: {version: one}",
        "name: weekly\nfield: !!python/object/apply:os.system ['echo hidden']",
        "name: weekly\nnested: " + "[" * 24 + "0" + "]" * 24,
        "name: weekly\nnested: [" + "0," * 1024 + "]",
        "name: weekly\ndescription: " + "a" * 1025,
        "name: weekly\nnotes: " + "a" * 16384,
        r"name: weekly" + "\n" + r'description: "\x43:/test/private"',
        "name: weekly\nversion: " + "a" * 81,
        "name: weekly\nbad: [broken",
    ],
)
def test_unsafe_or_ambiguous_yaml_is_bounded_and_never_echoed(header):
    message = rejected(archive(doc=f"---\n{header}\n---\nprivate body".encode()))
    assert "private" not in message and "weekly" not in message and "broken" not in message


@pytest.mark.parametrize(
    "attributes",
    [
        stat.S_IFLNK << 16,
        stat.S_IFIFO << 16,
        stat.S_IFDIR << 16,
        stat.FILE_ATTRIBUTE_REPARSE_POINT,
    ],
)
def test_reject_link_and_special_members(attributes):
    entry = zipfile.ZipInfo("references/guide.txt")
    entry.external_attr = attributes
    rejected(archive((entry, b"../private")))


def test_zip_length_bounds_crc_and_hidden_content():
    raw = archive(doc=DOC + b"\nundeclared extra instructions")
    for invalid in (
        b"",
        b"incomplete",
        raw[1:],
        raw + b"hidden",
        b"hidden" + raw,
        archive(doc=None),
    ):
        rejected(invalid)
    for offset in (6, 8, 14, 18, 22, 26, 28, 31):
        bad = bytearray(raw)
        bad[offset] ^= 1
        rejected(bytes(bad))
    # A reader that trusts a shorter advertised size may silently return a valid prefix.
    headers = bytearray(raw)
    index = headers.index(b"PK\x01\x02")
    for offset in (14, index + 16):
        struct.pack_into("<L", headers, offset, zlib.crc32(DOC))
        struct.pack_into("<L", headers, offset + 8, len(DOC))
    rejected(bytes(headers))
    too_large = archive(("data.bin", b"\0" * (bundle.MAX_EXPANDED + 1)))
    rejected(too_large)
    rejected(archive(*[(f"{i}.md", b"") for i in range(bundle.MAX_ENTRIES)]))


def test_local_hidden_files_hardlinks_and_size_early_rejection(tmp_path, monkeypatch):
    doc = tmp_path / "SKILL.md"
    doc.write_bytes(DOC)
    hidden = tmp_path / ".env"
    hidden.write_bytes(b"placeholder")
    with pytest.raises(TeamError):
        pack(tmp_path)
    hidden.unlink()
    original = Path.lstat

    def linked(self):
        info = original(self)
        if io_path(self) != io_path(doc):
            return info
        # A portable equivalent of the OS reporting a multiply-linked file.
        return SimpleNamespace(st_mode=info.st_mode, st_nlink=2, st_file_attributes=0)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", linked)
        with pytest.raises(TeamError, match="硬链接"):
            pack(tmp_path)
    monkeypatch.setattr(bundle, "MAX_EXPANDED", len(DOC) - 1)
    with pytest.raises(TeamError):
        pack(tmp_path)


def test_real_hardlink_outside_source_is_never_published(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    doc = folder / "SKILL.md"
    doc.write_bytes(DOC)
    alias = tmp_path / "outside.md"
    try:
        alias.hardlink_to(doc)
    except OSError:
        pytest.skip("test filesystem does not support hardlinks")
    assert doc.stat().st_nlink >= 2
    with pytest.raises(TeamError, match="硬链接"):
        pack(folder)
    assert alias.read_bytes() == DOC


@pytest.mark.parametrize(
    "cases",
    [
        None,
        {},
        [None],
        ["text"],
        [{}],
        [{"kind": [], "value": "hello"}],
        [{"kind": "execute", "value": "x"}],
        [{"kind": "contains", "value": False}],
        [{"kind": "file", "value": "../helper"}],
        [{"kind": "file", "value": "docs//test"}],
        [{"kind": "file", "value": "SKILL.md", "expected": True}],
        [{"kind": "contains", "value": "  "}],
        [{"kind": "contains", "value": "x" * 301}],
        [{"kind": "contains", "value": "test"}] * 2,
        [{"kind": "contains", "value": str(i)} for i in range(51)],
    ],
)
def test_invalid_cases_do_not_reach_evaluation(cases):
    with pytest.raises(TeamError):
        validate_cases(cases)
