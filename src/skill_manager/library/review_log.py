"""Local review inbox. Rebuild evidence from this project before offering any edit."""

import json
import time
from dataclasses import dataclass

from .experience import IMPROVE, KINDS, ROUTE, Proposal, brief, proposals
from .packages import LibraryError
from .retrospective import prepare, safe, validate_result

ORIGINS = ("手动", "自动", "历史回放")
STATES = ("未验证", "通过", "未通过")
STALE = "任务、验收或技能版本已变化，请重新复盘。"


def save(db, store, packet, result, origin):
    """Caller owns the transaction and has checked cancellation and project generation."""
    if origin not in ORIGINS:
        raise LibraryError("复盘来源未知")
    p = packet.proposal
    key = (store.scope, p.key, packet.fingerprint)
    raw = json.dumps(result, ensure_ascii=False)
    validate_result(packet, raw)
    # Only hashed task keys. Never retain the submitted prompt or a copy of the skill.
    context = dict(
        kind=p.kind,
        trigger=p.trigger,
        path=p.path,
        name=p.name,
        workflow=p.workflow,
        ids=packet.ids,
        digest=packet.digest,
        manual=p.reason == "人工发起",
        source_key=p.source_key,
    )
    db.execute("INSERT OR REPLACE INTO reviews VALUES (?,?,?,?,?)", (*key, raw, int(time.time())))
    db.execute(
        "INSERT OR REPLACE INTO review_sources VALUES (?,?,?,?,?)",
        (*key, origin, json.dumps(context, ensure_ascii=False)),
    )
    db.execute(
        """DELETE FROM reviews WHERE project=? AND proposal NOT IN
           (SELECT proposal FROM reviews WHERE project=? ORDER BY at DESC,rowid DESC LIMIT 50)""",
        (store.scope, store.scope),
    )
    db.execute(
        """DELETE FROM review_sources WHERE project=? AND proposal NOT IN
           (SELECT proposal FROM reviews WHERE project=?)""",
        (store.scope, store.scope),
    )


@dataclass
class Review:
    proposal: Proposal
    at: int
    origin: str
    fingerprint: str
    digest: str
    raw: str
    ids: list[str]

    @property
    def key(self):
        return self.proposal.key

    def open(self, tasks, available):
        p = self.proposal
        if p.kind in (IMPROVE, ROUTE):
            # Never resolve a filesystem location supplied solely by a database record.
            source = available.get(p.path)
            if not source or source[0] != p.name or source[2] != self.digest:
                raise LibraryError("原技能已更换或不在当前清单中，无法核实版本。")
        packet = prepare(p, tasks, self.digest)
        if packet.fingerprint != self.fingerprint or self.ids and packet.ids != self.ids:
            raise LibraryError(STALE)
        return packet, validate_result(packet, self.raw)


def _restore(row, candidates, available):
    key = row["proposal"]
    current = candidates.get(key)
    if row["context"] is None:
        # 2.1.0 persisted only automatic proposals. The live material must still match.
        if current is None or current.kind != IMPROVE or current.path not in available:
            return None
        p, ids, digest, origin = current, [], available[current.path][2], "自动"
    else:
        data = json.loads(row["context"])
        ids, digest, origin = data["ids"], data["digest"], row["origin"]
        p = Proposal(
            data["kind"],
            data["trigger"],
            "",
            "人工发起" if data.get("manual") is True else "已保存的复盘",
            ids,
            data["name"],
            data["path"],
            data["workflow"],
            source_key=data.get("source_key", ""),
        )
        if (
            origin not in ORIGINS
            or not isinstance(ids, list)
            or not 1 <= len(ids) <= 8
            or len(set(ids)) != len(ids)
            or not all(isinstance(k, str) and len(k) == 24 for k in ids)
            or p.kind not in KINDS
            or not isinstance(digest, str)
            or not all(
                isinstance(s, str) for s in (p.path, p.name, p.trigger, p.workflow, p.source_key)
            )
            or not safe(p.name)
            or not safe(p.trigger)
            or p.key != key
            or bool(p.path) != (p.kind in (IMPROVE, ROUTE))
        ):
            return None
        # Re-run selection for a live recommendation so newer evidence can invalidate it.
        if current and not data.get("manual"):
            p = current
    return Review(p, row["at"], origin, row["fingerprint"], digest, row["result"], ids)


def recent(store, proposals, available):
    candidates = {p.key: p for p in proposals}
    with store.db() as db:
        rows = db.execute(
            """SELECT r.*,s.origin,s.context FROM reviews r
               LEFT JOIN review_sources s USING(project,proposal,fingerprint)
               WHERE project=? ORDER BY r.at DESC,r.rowid DESC LIMIT 50""",
            (store.scope,),
        ).fetchall()
    result = []
    for row in rows:
        try:
            item = _restore(row, candidates, available)
            if item:
                result.append(item)
        except (TypeError, KeyError, AttributeError, ValueError, RecursionError):
            continue
    return result


def verify(store, packet, result):
    """Check again after the user has seen the final preview, including manual reviews."""
    with store.db() as db:
        row = db.execute(
            "SELECT result FROM reviews WHERE project=? AND proposal=? AND fingerprint=?",
            (store.scope, packet.proposal.key, packet.fingerprint),
        ).fetchone()
    if not row or validate_result(packet, row[0]) != result:
        raise LibraryError("复盘已清除或已更新，请重新审阅。")
    tasks = store.tasks()
    p = packet.proposal
    if prepare(p, tasks, packet.digest) != packet:
        raise LibraryError(STALE)
    if p.reason not in ("人工发起", "人工提炼"):
        # A new rated example may have joined an existing cluster in another window.
        candidates = proposals(tasks, {p.path: (p.name, "", packet.digest)} if p.path else {})
        current = next((c for c in candidates if c.key == p.key), None)
        if current and prepare(current, tasks, packet.digest).fingerprint != packet.fingerprint:
            raise LibraryError(STALE)


def results_for(store, record):
    with store.db() as db:
        row = db.execute(
            "SELECT results FROM acceptance WHERE project=? AND decision=?",
            (store.scope, record["id"]),
        ).fetchone()
    return json.loads(row[0]) if row else [[STATES[0], ""] for _ in record.get("review_checks", [])]


def record_results(store, record, results, previous):
    """A case is a user's manual check, never a rating for a task or a model prediction."""
    if not results or len(results) != len(record.get("review_checks", [])):
        raise LibraryError("验收用例已变化，请刷新后重试。")
    for state, note in results:
        if state not in STATES or len(note) > 128 or brief(note) != note or not safe(note):
            raise LibraryError("请检查验收结果，移除备注中的敏感内容或路径，限一行 128 字。")
    key = (store.scope, record["id"])
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        live = db.execute(
            "SELECT body FROM decisions WHERE project=? AND id=? AND state='已采用'", key
        ).fetchone()
        if not live or json.loads(live[0]).get("review_checks") != record["review_checks"]:
            raise LibraryError("该改进已撤回或发生变化，请刷新。")
        row = db.execute(
            "SELECT results FROM acceptance WHERE project=? AND decision=?", key
        ).fetchone()
        current = json.loads(row[0]) if row else [[STATES[0], ""] for _ in results]
        if current != previous:
            raise LibraryError("验收记录已更新，请重新核对。")
        db.execute(
            "INSERT OR REPLACE INTO acceptance VALUES (?,?,?)",
            (*key, json.dumps(results, ensure_ascii=False)),
        )
