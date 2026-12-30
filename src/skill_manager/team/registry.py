"""A single team's private registry. Public operations use an explicit allowlist."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import time
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from ..library.packages import LibraryError, component, linked
from ..library.paths import io_path
from . import bundle
from .protocol import ROLES, TOKEN, TeamError, decode_bundle, encode_bundle

# One service hosts a bounded catalogue. Paged history never needs to read ZIP blobs.
MAX_SKILLS = 256
MAX_MEMBERS = 512
MAX_SUITES_BYTES = 4 * 1024 * 1024
PAGE = 50
ALL = frozenset(ROLES)
ADMINS = {"admin"}
REVIEWERS = {"reviewer", "admin"}
PUBLISHERS = {"publisher", "admin"}
OPERATIONS = {
    "snapshot": (ALL, ""),
    "history": (ALL, "slug before"),
    "detail": (ALL, "id"),
    "inspect": (ALL, "id digest"),
    "download": (ALL, "id digest"),
    "audit": (ADMINS, "before"),
    "add_member": (ADMINS, "name role"),
    "member": (ADMINS, "id revision role active"),
    "rotate": (ADMINS, "id revision"),
    "submit": (PUBLISHERS, "bundle version notes digest base"),
    "suite": (REVIEWERS, "slug cases revision"),
    "evaluate": (REVIEWERS, "id revision"),
    "attest": (REVIEWERS, "id revision index passed comment"),
    "review": (REVIEWERS, "id revision approve comment"),
    "withdraw": (ALL, "id revision comment"),
    "retire": (ADMINS, "id revision comment"),
    "promote": (ADMINS, "id revision base comment"),
}
READ_ONLY = {"snapshot", "history", "detail", "audit"}
APPROVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS approved_evaluations(
    release_id INTEGER PRIMARY KEY REFERENCES releases(id),
    suite_rev INTEGER NOT NULL, evaluation INTEGER NOT NULL,
    cases TEXT NOT NULL, results TEXT NOT NULL)
"""
SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS team(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), id TEXT NOT NULL,
    name TEXT NOT NULL, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS members(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL, active INTEGER NOT NULL, revision INTEGER NOT NULL,
    token_hash BLOB UNIQUE);
CREATE TABLE IF NOT EXISTS skills(
    slug TEXT PRIMARY KEY, name_key TEXT, current_id INTEGER NOT NULL DEFAULT 0,
    generation INTEGER NOT NULL DEFAULT 0, suite_rev INTEGER NOT NULL DEFAULT 0,
    cases TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS artifacts(
    digest TEXT PRIMARY KEY, data BLOB NOT NULL, checksum BLOB NOT NULL, files TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS releases(
    id INTEGER PRIMARY KEY, slug TEXT NOT NULL REFERENCES skills(slug), name TEXT NOT NULL,
    version TEXT NOT NULL, label TEXT NOT NULL, description TEXT NOT NULL,
    package_version TEXT NOT NULL, digest TEXT NOT NULL REFERENCES artifacts(digest),
    author_id INTEGER NOT NULL REFERENCES members(id), created INTEGER NOT NULL,
    notes TEXT NOT NULL, reviewer_id INTEGER REFERENCES members(id), comment TEXT NOT NULL DEFAULT '',
    change_comment TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, base INTEGER NOT NULL,
    generation INTEGER NOT NULL, suite_rev INTEGER NOT NULL, evaluation INTEGER NOT NULL DEFAULT 1,
    cases TEXT NOT NULL, results TEXT NOT NULL, passed INTEGER NOT NULL,
    checks INTEGER NOT NULL, failed INTEGER NOT NULL, case_count INTEGER NOT NULL,
    waiting INTEGER NOT NULL DEFAULT 0,
    UNIQUE(slug,label));
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON releases(slug) WHERE state='pending';
CREATE INDEX IF NOT EXISTS by_skill ON releases(slug,id);
CREATE TABLE IF NOT EXISTS decisions(
    id INTEGER PRIMARY KEY, release_id INTEGER NOT NULL REFERENCES releases(id),
    at INTEGER NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, comment TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_release ON decisions(release_id,id);
CREATE TABLE IF NOT EXISTS attestations(
    id INTEGER PRIMARY KEY, release_id INTEGER NOT NULL REFERENCES releases(id),
    evaluation INTEGER NOT NULL, case_index INTEGER NOT NULL, task TEXT NOT NULL,
    at INTEGER NOT NULL, actor_id INTEGER NOT NULL REFERENCES members(id),
    passed INTEGER NOT NULL, comment TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_test ON attestations(release_id,evaluation,case_index,id);
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    subject TEXT NOT NULL, detail TEXT NOT NULL);
"""
    + APPROVAL_SCHEMA
    + ";"
)
# Metadata only. A release's generation and suite revision stay server-side.
VIEW = """
SELECT r.id,r.slug,r.name,r.version,r.description,r.package_version,r.digest,
       a.name AS author,r.author_id,r.created,r.notes,COALESCE(v.name,'') AS reviewer,
       r.comment,r.change_comment,r.state,r.revision,r.passed,r.checks,r.failed,r.case_count,r.waiting,
       r.id=s.current_id AS current
  FROM releases r JOIN members a ON a.id=r.author_id
  LEFT JOIN members v ON v.id=r.reviewer_id JOIN skills s ON s.slug=r.slug
"""
NO_ACCESS = "当前成员没有此操作权限"
STALE = "记录已变化，请刷新后重试"


def _integer(value, *, zero=False):
    if type(value) is not int or not (0 if zero else 1) <= value < 2**63:
        raise TeamError("编号或版本号无效")
    return value


def _text(value, limit, *, optional=False, line=False):
    value = bundle.safe_text(value, limit, required=not optional)
    if line and len(value.splitlines()) > 1:
        raise TeamError("名称或版本号应为单行文字")
    return value


def _slug(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[\w.-]{1,160}", value)
        or value.lower().strip(".-") != value
    ):
        raise TeamError("技能标识无效")
    _text(value, 160, line=True)
    try:
        return component(value)
    except LibraryError:
        raise TeamError("技能标识无效") from None


def _key(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _credential():
    plain = secrets.token_urlsafe(32)
    return plain, hashlib.sha256(plain.encode("ascii")).digest()


def _member(row):
    return dict(
        id=row["id"],
        name=row["name"],
        role=row["role"],
        active=bool(row["active"]),
        revision=row["revision"],
        has_token=row["token_hash"] is not None,
    )


def _release(row, *, brief=False):
    result = dict(row)
    result["current"] = bool(result["current"])
    result["passed"] = bool(result["passed"])
    if brief:
        for key in ("description", "notes", "comment", "change_comment"):
            if len(result[key]) > 320:
                result[key] = result[key][:319] + "…"
    return result


def _page(rows, key):
    return {key: rows[:PAGE], "next_before": rows[PAGE - 1]["id"] if len(rows) > PAGE else 0}


def _audit(db, before=0):
    records = db.execute(
        "SELECT * FROM events WHERE id<? ORDER BY id DESC LIMIT ?",
        (before or 2**63 - 1, PAGE + 1),
    )
    return _page([dict(r) for r in records], "audit")


def _log(db, actor, op, subject, detail, *, change=True):
    # Never persist RPC payloads, free-form comments, bundle contents or tokens here.
    db.execute(
        "INSERT INTO events(at,actor,action,subject,detail) VALUES (?,?,?,?,?)",
        (int(time.time()), actor["name"], op, subject, detail),
    )
    if change:
        db.execute("UPDATE team SET revision=revision+1")


def _visibility(actor):
    if actor["role"] in REVIEWERS:
        return "1", ()
    return "(r.state IN ('published','retired') OR r.author_id=?)", (actor["id"],)


def _visible_release(db, actor, ident):
    clause, args = _visibility(actor)
    row = db.execute(VIEW + f" WHERE r.id=? AND {clause}", (ident, *args)).fetchone()
    if row is None:
        raise TeamError("版本不存在或不可见", 404)
    return _release(row)


def _snapshot(db, team, actor):
    clause, args = _visibility(actor)
    # Filter before ranking: a hidden submission cannot push an approved item
    # out of the reader's history. Keep every active pointer and visible draft.
    rows = db.execute(
        f"""WITH archived AS (
            SELECT r.id, ROW_NUMBER() OVER(PARTITION BY r.slug ORDER BY r.id DESC) AS n,
                         ROW_NUMBER() OVER(ORDER BY r.id DESC) AS recent
            FROM releases r JOIN skills s ON s.slug=r.slug
            WHERE r.id!=s.current_id AND r.state!='pending' AND {clause})
        {VIEW} WHERE ((r.id=s.current_id OR r.state='pending') AND {clause})
          OR r.id IN (SELECT id FROM archived WHERE n<=2 OR recent<=100)
        ORDER BY r.id DESC""",
        (*args, *args),
    )
    releases = [_release(r, brief=True) for r in rows]
    visible_slugs = {r["slug"] for r in releases}
    result = dict(
        team=dict(team),
        me=_member(actor),
        releases=releases,
        members=[],
        audit=[],
        suites={
            slug: json.loads(cases)
            for slug, cases in db.execute("SELECT slug,cases FROM skills")
            if actor["role"] in REVIEWERS or slug in visible_slugs
        },
    )
    if actor["role"] == "admin":
        result["members"] = [
            _member(r) for r in db.execute("SELECT * FROM members ORDER BY id DESC")
        ]
        result["audit"] = _audit(db)["audit"]
    return result


def _history(db, actor, slug, before):
    clause, args = _visibility(actor)
    rows = db.execute(
        VIEW + f" WHERE r.slug=? AND r.id<? AND {clause} ORDER BY r.id DESC LIMIT ?",
        (slug, before or 2**63 - 1, *args, PAGE + 1),
    )
    return _page([_release(r, brief=True) for r in rows], "releases")


def _artifact(db, digest):
    row = db.execute("SELECT data,checksum FROM artifacts WHERE digest=?", (digest,)).fetchone()
    if not row or hashlib.sha256(row["data"]).digest() != row["checksum"]:
        raise TeamError("团队技能包损坏或缺失，无法继续", 409)
    return row["data"]


def _attestations(db, ident, evaluation=None):
    rows = db.execute(
        """SELECT a.case_index, a.passed, a.at, m.name, a.comment
           FROM attestations a JOIN members m ON a.actor_id=m.id
           WHERE a.id IN (
               SELECT MAX(t.id) FROM attestations t JOIN releases r ON r.id=t.release_id
               WHERE t.release_id=? AND t.evaluation=COALESCE(?,r.evaluation) GROUP BY t.case_index)
           ORDER BY a.case_index""",
        (ident, evaluation),
    )
    return [
        dict(index=i, passed=bool(passed), at=at, actor=name, comment=comment)
        for i, passed, at, name, comment in rows
    ]


def _save_approval(db, ident):
    # Add the side table lazily on old stores. A version already promoted by an
    # older server may have lost its original rules. Never relabel a later test.
    db.execute(APPROVAL_SCHEMA)
    db.execute(
        """INSERT INTO approved_evaluations(release_id,suite_rev,evaluation,cases,results)
           SELECT id,suite_rev,evaluation,cases,results FROM releases WHERE id=?
             AND NOT EXISTS (
               SELECT 1 FROM decisions WHERE release_id=? AND action='promote')
           ON CONFLICT(release_id) DO NOTHING""",
        (ident, ident),
    )


def _evidence(db, release, actor):
    """Return the approval and latest switch independently of the ten-decision view."""
    if release["state"] not in ("published", "retired"):
        return {}
    ident = release["id"]
    current = db.execute(
        "SELECT suite_rev,evaluation,cases,results FROM releases WHERE id=?", (ident,)
    ).fetchone()
    decisions = db.execute(
        """SELECT at,actor,action,comment FROM decisions
           WHERE release_id=? AND action='approve' LIMIT 2""",
        (ident,),
    ).fetchall()
    if len(decisions) != 1:
        raise TeamError("未找到唯一的批准记录，请核对团队数据", 409)
    promoted = db.execute(
        """SELECT at,actor,action,comment FROM decisions
           WHERE release_id=? AND action='promote' ORDER BY id DESC LIMIT 1""",
        (ident,),
    ).fetchone()
    latest = None
    if promoted:
        latest = dict(
            decision=dict(promoted),
            evaluation=current["evaluation"],
            suite_revision=current["suite_rev"],
        )
    original = None
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='approved_evaluations'"
    ).fetchone():
        original = db.execute(
            "SELECT * FROM approved_evaluations WHERE release_id=?", (ident,)
        ).fetchone()
    if not original and not promoted:
        # An untouched legacy version still holds its approval in releases.
        original = current
    approval = {"decision": dict(decisions[0]), "report": None}
    if original:
        approval["report"] = dict(
            evaluation=original["evaluation"],
            suite_revision=original["suite_rev"],
            cases=json.loads(original["cases"]),
            results=json.loads(original["results"]),
            attestations=_attestations(db, ident, original["evaluation"]),
        )
    elif actor["role"] in REVIEWERS:
        # Old stores can retain individual attempts after losing their suite.
        # Restrict unconfirmed attempts to reviewers and never count them as a pass.
        attempts = db.execute(
            """SELECT a.evaluation,a.case_index,a.task,a.passed,a.at,m.name,a.comment
               FROM attestations a JOIN members m ON a.actor_id=m.id
               WHERE a.release_id=? ORDER BY a.id DESC LIMIT ?""",
            (ident, bundle.MAX_CASES),
        ).fetchall()
        approval["legacy_attempts"] = [
            dict(evaluation=e, index=i, task=task, passed=bool(p), at=at, actor=name, comment=c)
            for e, i, task, p, at, name, c in attempts
        ]
    return {"approval": approval, "reevaluation": latest}


def _verified_indices(db, ident, skill):
    required = {i for i, case in enumerate(json.loads(skill["cases"])) if case["kind"] == "manual"}
    if required:
        revision = db.execute("SELECT suite_rev FROM releases WHERE id=?", (ident,)).fetchone()[0]
        accepted = {r["index"] for r in _attestations(db, ident) if r["passed"]}
        if revision != skill["suite_rev"] or not required.issubset(accepted):
            raise TeamError("缺少当前规则的人工验收记录，请重新提交新版本并验收", 409)
    return required


def _read_release(db, actor, op, data):
    release = _visible_release(db, actor, data["id"])
    if op == "detail":
        row = db.execute(
            """SELECT files,cases,results FROM releases r JOIN artifacts a ON a.digest=r.digest
               WHERE r.id=?""",
            (data["id"],),
        ).fetchone()
        count = db.execute(
            "SELECT COUNT(*) FROM decisions WHERE release_id=?", (data["id"],)
        ).fetchone()[0]
        # Exhaust the cursor before parsing stored JSON. A malformed record can
        # otherwise keep the database handle alive in a traceback on Windows.
        decisions = db.execute(
            "SELECT at,actor,action,comment FROM decisions WHERE release_id=? ORDER BY id DESC LIMIT 10",
            (data["id"],),
        ).fetchall()
        return {
            "release": release,
            **{k: json.loads(row[k]) for k in row.keys()},
            "decision_count": count,
            "decisions": [dict(d) for d in decisions],
            "attestations": _attestations(db, data["id"]),
            **_evidence(db, release, actor),
        }
    if release["state"] != "published" and (
        op == "download" or (actor["id"] != release["author_id"] and actor["role"] not in REVIEWERS)
    ):
        raise TeamError("此版本不可下载或预览", 403)
    if data["digest"] != release["digest"]:
        raise TeamError("技能包指纹已变化，请刷新后重试", 409)
    raw = _artifact(db, release["digest"])
    _log(
        db,
        actor,
        op,
        f"版本 #{release['id']}",
        "下载" if op == "download" else "预览",
        change=False,
    )
    return {"release": release, "bundle": encode_bundle(raw)}


def _member_row(db, ident):
    row = db.execute("SELECT * FROM members WHERE id=?", (ident,)).fetchone()
    if not row:
        raise TeamError("找不到成员", 404)
    return row


def _add_member(db, name, role):
    name = _text(name, 64, line=True)
    if db.execute("SELECT 1 FROM members WHERE name_key=?", (_key(name),)).fetchone():
        raise TeamError("成员名称已存在", 409)
    if db.execute("SELECT COUNT(*) FROM members").fetchone()[0] >= MAX_MEMBERS:
        raise TeamError(f"已达到 {MAX_MEMBERS} 名成员的上限", 409)
    token, hashed = _credential()
    ident = db.execute(
        "INSERT INTO members(name,name_key,role,active,revision,token_hash) VALUES (?,?,?,1,1,?)",
        (name, _key(name), role, hashed),
    ).lastrowid
    return {"token": token, "member": _member(_member_row(db, ident))}


def _rotate(db, member):
    if not member["active"]:
        raise TeamError("请先启用该成员，再补发令牌", 409)
    token, hashed = _credential()
    db.execute(
        "UPDATE members SET token_hash=?, revision=revision+1 WHERE id=?",
        (hashed, member["id"]),
    )
    return {"token": token, "member": _member(_member_row(db, member["id"]))}


def _membership(db, actor, op, data):
    if op == "add_member":
        result = _add_member(db, data["name"], data["role"])
        detail = "新增" + ROLES[data["role"]]
    else:
        row = _member_row(db, data["id"])
        if row["revision"] != data["revision"]:
            raise TeamError(STALE, 409)
        if op == "rotate":
            result = _rotate(db, row)
            detail = "已更换令牌，旧令牌失效"
        else:
            if actor["id"] == row["id"]:
                raise TeamError("不能修改自己的角色或启停状态", 403)
            # The actor is an active administrator distinct from this target.
            # Reactivation cannot resurrect a previously disabled credential.
            db.execute(
                """UPDATE members SET role=?,active=?,revision=revision+1,
                   token_hash=CASE WHEN ? THEN token_hash ELSE NULL END WHERE id=?""",
                (data["role"], data["active"], data["active"], row["id"]),
            )
            result = {"member": _member(_member_row(db, row["id"]))}
            detail = ROLES[data["role"]] + (" · 已启用" if data["active"] else " · 已停用")
    _log(db, actor, op, f"成员 #{result['member']['id']}", detail)
    return result


def _skill(db, slug):
    row = db.execute("SELECT * FROM skills WHERE slug=?", (slug,)).fetchone()
    if row:
        return dict(row)
    if db.execute("SELECT COUNT(*) FROM skills").fetchone()[0] >= MAX_SKILLS:
        raise TeamError(f"已达到 {MAX_SKILLS} 个团队技能的上限", 409)
    return dict(slug=slug, name_key=None, current_id=0, generation=0, suite_rev=0, cases="[]")


def _set_suite(db, team, actor, data):
    if data["revision"] != team["revision"]:
        raise TeamError(STALE, 409)
    slug = data["slug"]
    cases = bundle.validate_cases(data["cases"])
    encoded = _json(cases)
    existing = db.execute("SELECT name_key,cases FROM skills WHERE slug=?", (slug,)).fetchone()
    if not cases and (not existing or existing["name_key"] is None):
        if existing:
            db.execute("DELETE FROM skills WHERE slug=?", (slug,))
            _log(db, actor, "suite", slug, "移除尚未提交版本的预设规则")
        return {"cases": []}
    if existing and existing["cases"] == encoded:
        return {"cases": cases}
    if not existing:
        _skill(db, slug)
    used = db.execute(
        "SELECT COALESCE(SUM(length(CAST(cases AS BLOB))),0) FROM skills WHERE slug!=?",
        (slug,),
    ).fetchone()[0]
    if used + len(encoded.encode()) > MAX_SUITES_BYTES:
        raise TeamError("团队评测规则总量已达上限，请缩减后重试", 409)
    db.execute(
        """INSERT INTO skills(slug,cases,suite_rev) VALUES (?,?,1)
           ON CONFLICT(slug) DO UPDATE SET cases=excluded.cases,suite_rev=suite_rev+1""",
        (slug, encoded),
    )
    # Even changing back to a previous suite requires fresh server-side results.
    db.execute(
        """UPDATE releases SET revision=revision+1,evaluation=evaluation+1,passed=0,checks=0,failed=0,
           cases=?,case_count=?,waiting=0,results='[]' WHERE slug=? AND state='pending'""",
        (encoded, len(cases), slug),
    )
    _log(db, actor, "suite", slug, f"更新评测规则 · {len(cases)} 项")
    return {"cases": cases}


def _check_submit(db, pkg, data):
    skill = _skill(db, pkg.slug)
    if pkg.digest != data["digest"]:
        raise TeamError("上传内容与预览指纹不一致", 409)
    if skill["name_key"] and skill["name_key"] != _key(pkg.name):
        raise TeamError("技能标识与已登记的名称冲突", 409)
    if skill["current_id"] != data["base"]:
        raise TeamError("当前发布版本已变化，请重新预览", 409)
    if db.execute(
        "SELECT 1 FROM releases WHERE slug=? AND (state='pending' OR label=?)",
        (pkg.slug, _key(data["version"])),
    ).fetchone():
        raise TeamError("版本号已使用或已有待审批版本", 409)
    return skill


def _check_change(db, actor, op, data):
    visible = _visible_release(db, actor, data["id"])
    own = visible["author_id"] == actor["id"]
    if op in ("review", "attest") and own:
        raise TeamError("不能审批或验收自己提交的版本", 403)
    if op == "withdraw" and not own and actor["role"] != "admin":
        raise TeamError("仅提交者或管理员可以撤回", 403)
    state = "published" if op in ("retire", "promote") else "pending"
    if visible["revision"] != data["revision"] or visible["state"] != state:
        raise TeamError(STALE, 409)
    skill = _skill(db, visible["slug"])
    if op == "promote":
        if visible["current"] or skill["current_id"] != data["base"]:
            raise TeamError("当前版本已变化或已经是目标版本", 409)
    if op in ("evaluate", "attest") or (op == "review" and data["approve"]):
        row = db.execute("SELECT * FROM releases WHERE id=?", (data["id"],)).fetchone()
        if row["base"] != skill["current_id"] or row["generation"] != skill["generation"]:
            raise TeamError("提交依据的发布版本已变化，请撤回并重新提交", 409)
        if op == "attest" and (not row["checks"] or row["suite_rev"] != skill["suite_rev"]):
            raise TeamError("评测已过期，请先按当前规则重新评测", 409)
        if op == "review":
            if not row["passed"] or row["suite_rev"] != skill["suite_rev"]:
                raise TeamError("尚未通过最新规则的评测，请重新评测或驳回", 409)
            _verified_indices(db, visible["id"], skill)
            _artifact(db, visible["digest"])
    return visible, skill


class Scores(NamedTuple):
    cases: str
    results: str
    passed: bool
    checks: int
    failed: int
    case_count: int
    waiting: int

    def summary(self):
        return f"{self.failed - self.waiting} 项未通过 · {self.waiting} 项待人工验收"


def _scores(cases, results, verified=()):
    if len(results) != len(cases) + 3 or any(type(r.get("passed")) is not bool for r in results):
        raise TeamError("未取得完整的服务端评测结果", 409)
    failed = sum(not result["passed"] for result in results)
    waiting = sum(case["kind"] == "manual" and i not in verified for i, case in enumerate(cases))
    return Scores(
        _json(cases), _json(results), not failed, len(results), failed, len(cases), waiting
    )


def _manual_result(result, passed):
    result["passed"] = passed
    result["detail"] = "人工验收通过" if passed else "人工验收未通过"


def _attest(db, actor, data):
    _check_change(db, actor, "attest", data)
    ident, index, passed = data["id"], data["index"], data["passed"]
    row = db.execute(
        "SELECT cases, results, evaluation FROM releases WHERE id=?", (ident,)
    ).fetchone()
    cases, results = json.loads(row["cases"]), json.loads(row["results"])
    if index >= len(cases) or cases[index]["kind"] != "manual":
        raise TeamError("请选择当前版本的人工验收用例")
    if len(results) != len(cases) + 3:
        raise TeamError("评测结果不完整，请重新评测", 409)
    _manual_result(results[index + 3], passed)
    verified = {a["index"] for a in _attestations(db, ident)}
    verified.add(index)
    scores = _scores(cases, results, verified)
    db.execute(
        """INSERT INTO attestations(
            release_id,evaluation,case_index,task,at,actor_id,passed,comment)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            ident,
            row["evaluation"],
            index,
            cases[index]["value"],
            int(time.time()),
            actor["id"],
            passed,
            data["comment"],
        ),
    )
    db.execute(
        "UPDATE releases SET results=?,passed=?,failed=?,waiting=?,revision=revision+1 WHERE id=?",
        (scores.results, scores.passed, scores.failed, scores.waiting, ident),
    )
    detail = "人工验收通过" if passed else "人工验收未通过"
    _log(db, actor, "attest", f"版本 #{ident}", f"用例 {index + 1} · {detail}")
    return {"release": _visible_release(db, actor, ident)}


def _submit(db, actor, data, ready):
    raw, pkg, files, context, scores = ready
    skill = _check_submit(db, pkg, data)
    if context != skill:
        raise TeamError("评测期间发布版本或规则已发生变化，请再次提交", 409)
    db.execute(
        """INSERT INTO skills(slug,name_key) VALUES (?,?)
           ON CONFLICT(slug) DO UPDATE SET name_key=excluded.name_key""",
        (pkg.slug, _key(pkg.name)),
    )
    db.execute(
        "INSERT OR IGNORE INTO artifacts(digest,data,checksum,files) VALUES (?,?,?,?)",
        (pkg.digest, raw, hashlib.sha256(raw).digest(), files),
    )
    _artifact(db, pkg.digest)
    ident = db.execute(
        """INSERT INTO releases(
           slug,name,version,label,description,package_version,digest,author_id,created,notes,
           state,base,generation,suite_rev,cases,results,passed,checks,failed,case_count,waiting)
           VALUES (?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?,?,?,?)""",
        (
            pkg.slug,
            pkg.name,
            data["version"],
            _key(data["version"]),
            pkg.description,
            pkg.version,
            pkg.digest,
            actor["id"],
            int(time.time()),
            data["notes"],
            data["base"],
            skill["generation"],
            skill["suite_rev"],
            *scores,
        ),
    ).lastrowid
    _log(db, actor, "submit", f"版本 #{ident}", f"提交审批 · {scores.summary()}")
    return {"release": _visible_release(db, actor, ident)}


def _switch(db, skill, ident):
    previous = skill["current_id"]
    if previous and ident:
        db.execute("UPDATE releases SET revision=revision+1 WHERE id=?", (previous,))
    db.execute(
        "UPDATE skills SET current_id=?,generation=generation+1 WHERE slug=?",
        (ident, skill["slug"]),
    )


def _change(db, actor, op, data, ready):
    old, skill = _check_change(db, actor, op, data)
    ident = old["id"]
    if op in ("evaluate", "promote"):
        context, scores = ready
        if context != skill:
            raise TeamError("评测期间发布版本或规则已变化，请刷新后重试", 409)
        if op == "promote" and not scores.passed:
            raise TeamError("目标版本未通过最新规则的评测，无法切换", 409)
        if op == "promote":
            _save_approval(db, ident)
        db.execute(
            """UPDATE releases SET suite_rev=?,evaluation=evaluation+(? OR suite_rev!=?),
               cases=?,results=?,passed=?,checks=?,failed=?,case_count=?,waiting=?,revision=revision+1 WHERE id=?""",
            (skill["suite_rev"], op == "evaluate", skill["suite_rev"], *scores, ident),
        )
        if op == "promote":
            detail = "重新评测通过 · 设为当前版本"
            _switch(db, skill, ident)
        else:
            detail = f"重新评测 · {scores.summary()}"
    elif op == "review":
        if data["approve"]:
            state, detail = "published", "审批通过 · 设为当前版本"
            _save_approval(db, ident)
            _switch(db, skill, ident)
        else:
            state, detail = "rejected", "已驳回"
        db.execute(
            """UPDATE releases SET reviewer_id=?,comment=?,state=?,revision=revision+1
               WHERE id=?""",
            (actor["id"], data["comment"], state, ident),
        )
    elif op == "withdraw":
        detail = "已撤回"
        db.execute(
            "UPDATE releases SET state='withdrawn',comment=?,revision=revision+1 WHERE id=?",
            (data["comment"], ident),
        )
    elif op == "retire":
        detail = "已下架 · 停止下载"
        if old["current"]:
            _switch(db, skill, 0)
        db.execute("UPDATE releases SET state='retired',revision=revision+1 WHERE id=?", (ident,))
    if op in ("retire", "promote"):
        db.execute("UPDATE releases SET change_comment=? WHERE id=?", (data["comment"], ident))
    if op != "evaluate":
        action = ("approve" if data["approve"] else "reject") if op == "review" else op
        db.execute(
            "INSERT INTO decisions(release_id,at,actor,action,comment) VALUES (?,?,?,?,?)",
            (ident, int(time.time()), actor["name"], action, data["comment"]),
        )
    _log(db, actor, op, f"版本 #{ident}", detail)
    return {"release": _visible_release(db, actor, ident)}


def _validate(op, data):
    if op in ("history", "audit"):
        data.setdefault("before", 0)
    if data.keys() != set(OPERATIONS[op][1].split()):
        raise TeamError("请求参数不完整或含不支持的字段")
    for key in ("id", "revision", "base", "before"):
        if key in data:
            _integer(data[key], zero=key in ("before", "base"))
    if "index" in data:
        _integer(data["index"], zero=True)
    for key in ("approve", "active", "passed"):
        if key in data and type(data[key]) is not bool:
            raise TeamError("需要明确的启停或审批选择")
    if "slug" in data:
        _slug(data["slug"])
    if "role" in data and (not isinstance(data["role"], str) or data["role"] not in ROLES):
        raise TeamError("未知团队角色")
    if "digest" in data and (
        not isinstance(data["digest"], str) or not re.fullmatch(r"[0-9a-f]{64}", data["digest"])
    ):
        raise TeamError("技能包指纹无效")
    if "version" in data:
        data["version"] = _text(data["version"], 64, line=True)
        data["notes"] = _text(data["notes"], 1000)
    if "comment" in data:
        data["comment"] = _text(data["comment"], 1000, optional=op == "withdraw")


class Registry:
    def __init__(self, folder: Path):
        self.folder = io_path(Path(os.path.abspath(folder)))
        self.db = self.folder / "team.db"

    def _check_location(self):
        if any(linked(folder) for folder in (*reversed(self.folder.parents), self.folder)):
            raise TeamError("团队数据库目录不可重定向", 503)
        for suffix in ("", "-journal", "-wal", "-shm"):
            path = self.db.with_name(self.db.name + suffix)
            # SQLite removes its journal at commit. Take a single observation
            # so another writer finishing here cannot turn a read into a 503.
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise TeamError("团队数据库位置不可用", 503)

    @contextmanager
    def _connection(self, *, write=False, creating=False):
        try:
            self._check_location()
            if creating:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._check_location()
            if not creating and not self.db.is_file():
                raise TeamError("团队尚未初始化", 409)
            mode = "rwc" if creating else "rw" if write else "ro"
            # Path.as_uri treats the Windows extended prefix as URI authority.
            # Escape it as part of the filename while retaining SQLite's read-only mode.
            path = "file:" + quote(str(self.db), safe="") if os.name == "nt" else self.db.as_uri()
            uri = path + "?mode=" + mode
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except sqlite3.IntegrityError:
            raise TeamError("记录已存在或已变化，请重新检查", 409) from None
        except (OSError, sqlite3.Error):
            raise TeamError("团队数据库暂不可用，请稍后重试", 503) from None

    def initialized(self) -> bool:
        try:
            self._check_location()
            if not self.db.exists():
                return False
        except OSError:
            raise TeamError("无法检查团队数据库", 503) from None
        with self._connection() as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='team'"
            ).fetchone():
                return False
            return bool(db.execute("SELECT 1 FROM team").fetchone())

    def create(self, name, admin, *, deliver=None):
        """Create the owner only if the optional local handoff succeeds."""
        name = _text(name, 64, line=True)
        admin = _text(admin, 64, line=True)
        with self._connection(write=True, creating=True) as db:
            existing = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if existing:
                if any(row[0] == "team" for row in existing):
                    raise TeamError("团队已初始化，不能重复创建", 409)
                raise TeamError("此目录已有其他数据库，请选择独立的团队目录", 409)
            for query in SCHEMA.strip().split(";"):
                if query.strip():
                    db.execute(query)
            team_id = secrets.token_hex(16)
            db.execute("INSERT INTO team VALUES (1,?,?,0)", (team_id, name))
            account = _add_member(db, admin, "admin")
            _log(db, account["member"], "create", "团队", "创建团队与初始管理员")
            if deliver is not None:
                deliver(account["token"])
            return {"token": account["token"], "team_id": team_id}

    def recover_admin(self, name, *, deliver=None):
        """Machine-local recovery only. This method has no corresponding RPC."""
        with self._connection(write=True) as db:
            if _text(name, 64, line=True) != name:
                raise TeamError("请输入已启用管理员的完整姓名")
            member = db.execute(
                "SELECT * FROM members WHERE name=? AND active=1 AND role='admin'", (name,)
            ).fetchone()
            if not member:
                raise TeamError("未找到匹配的启用中管理员", 404)
            result = _rotate(db, member)
            _log(
                db,
                {"name": "服务器本机"},
                "recover_admin",
                f"成员 #{member['id']}",
                "本机恢复管理员令牌，旧令牌失效",
            )
            team_id = db.execute("SELECT id FROM team").fetchone()[0]
            if deliver is not None:
                deliver(result["token"])
            return {"team_id": team_id, **result}

    @contextmanager
    def _access(self, token, op, expected, *, write=False):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise TeamError("团队令牌无效或已停用", 401)
        hashed = hashlib.sha256(token.encode("ascii")).digest()
        with self._connection(write=write) as db:
            actor = db.execute(
                "SELECT * FROM members WHERE token_hash=? AND active=1", (hashed,)
            ).fetchone()
            if not actor:
                raise TeamError("团队令牌无效或已停用", 401)
            if actor["role"] not in OPERATIONS[op][0]:
                raise TeamError(NO_ACCESS, 403)
            team = db.execute("SELECT id,name,revision FROM team").fetchone()
            if expected is not None and team["id"] != expected:
                raise TeamError("服务端团队与当前连接不一致，请重新连接", 409)
            yield db, team, actor

    def call(self, token: str, op: str, **payload) -> dict:
        if not isinstance(op, str) or op not in OPERATIONS:
            raise TeamError("不支持的团队操作", 404)
        if "_team" in payload and not isinstance(payload["_team"], str):
            raise TeamError("团队标识无效")
        expected = payload.pop("_team", None)
        expensive = op in ("submit", "evaluate", "promote")
        ready = None
        if expensive:
            ready = self._prepare(token, op, expected, payload)
        with self._access(token, op, expected, write=op not in READ_ONLY) as (db, team, actor):
            if not expensive:
                _validate(op, payload)
            if op == "snapshot":
                result = _snapshot(db, team, actor)
            elif op == "history":
                result = _history(db, actor, payload["slug"], payload["before"])
            elif op == "audit":
                result = _audit(db, payload["before"])
            elif op in ("detail", "download", "inspect"):
                result = _read_release(db, actor, op, payload)
            elif op in ("add_member", "member", "rotate"):
                result = _membership(db, actor, op, payload)
            elif op == "suite":
                result = _set_suite(db, team, actor, payload)
            elif op == "submit":
                result = _submit(db, actor, payload, ready)
            elif op == "attest":
                result = _attest(db, actor, payload)
            else:
                result = _change(db, actor, op, payload, ready)
            return {"team_id": team["id"], **result}

    def _prepare(self, token, op, expected, data):
        # Do not hold a database write lock while validating a potentially large ZIP.
        # The commit transaction checks access, base, rules and revision again.
        verified = set()
        with self._access(token, op, expected) as (db, team, actor):
            _validate(op, data)
            if op != "submit":
                release, skill = _check_change(db, actor, op, data)
                if op == "promote":
                    verified = _verified_indices(db, release["id"], skill)
                raw = _artifact(db, release["digest"])
        if op == "submit":
            raw = decode_bundle(data["bundle"])
        with bundle.read_archive(raw) as archive:
            folder, pkg = archive.folder, archive.package
            if op == "submit":
                _slug(pkg.slug)
                with self._access(token, op, team["id"]) as (db, _, actor):
                    skill = _check_submit(db, pkg, data)
                files = _json(bundle.manifest(folder, executable=archive.executable))
                raw = archive.canonical()
            elif pkg.digest != release["digest"] or pkg.slug != release["slug"]:
                raise TeamError("存档内容与版本不一致", 409)
            cases = json.loads(skill["cases"])
            results = bundle.evaluate(folder, cases)
            for index, case in enumerate(cases):
                if case["kind"] == "manual" and index + 3 < len(results):
                    # Only rollback can reuse previously approved manual evidence.
                    # Any new submission or full evaluation starts unverified.
                    if op == "promote":
                        _manual_result(results[index + 3], True)
                    else:
                        results[index + 3]["passed"] = False
            scores = _scores(cases, results, verified)
            if op == "submit":
                return raw, pkg, files, skill, scores
            return skill, scores
