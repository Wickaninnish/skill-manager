"""Project opt-in, one candidate per idle pass, budgeted at process launch, no prompt log."""

import time
from datetime import date

from ..context_hook import live_path
from .experience import IMPROVE, REDO
from .packages import LibraryError
from .retrospective import SCHEMA, material, prepare, select_tasks, validate_result


def allowance(store):
    with store.db() as db:
        row = db.execute(
            """SELECT daily, COALESCE(b.count, 0) FROM review_settings r
                 JOIN settings USING(project) LEFT JOIN review_budget b
                 ON r.project=b.project AND b.day=?
               WHERE r.project=? AND automatic=1""",
            (date.today().isoformat(), store.scope),
        ).fetchone()
    return tuple(row) if row else (0, 0)


def configure(store, limit):
    if type(limit) is not int or not 0 <= limit <= 3:
        raise LibraryError("请选择每天 0 至 3 次")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if (
            limit
            and not db.execute(
                "SELECT 1 FROM settings WHERE project=? AND automatic=1", (store.scope,)
            ).fetchone()
        ):
            raise LibraryError("请先启用本项目的后台学习")
        db.execute("INSERT OR REPLACE INTO review_settings VALUES (?,?)", (store.scope, limit))
        db.execute("UPDATE settings SET generation=generation+1 WHERE project=?", (store.scope,))


def cached(store):
    with store.db() as db:
        return {
            row["proposal"]: (row["fingerprint"], row["result"])
            for row in db.execute(
                "SELECT proposal,fingerprint,result FROM reviews WHERE project=?", (store.scope,)
            )
        }


def matches(proposal, tasks, digest, cache):
    if proposal.key not in cache:
        return False
    try:
        return cache[proposal.key][0] == material(proposal, tasks, digest)[2]
    except LibraryError:
        return False


def _check(store, packet, generation, cancel):
    if (
        cancel.is_set()
        or not live_path(store.scope)
        or store.settings()["generation"] != generation
    ):
        raise LibraryError("已取消或复盘依据有变化，请刷新后再复盘")
    if packet != prepare(packet.proposal, store.tasks(), packet.digest):
        raise LibraryError("复盘依据有变化，请刷新后再复盘")


def _permission(db, store, packet, generation):
    key = (store.scope, packet.proposal.key)
    row = db.execute(
        """SELECT daily FROM review_settings JOIN settings USING(project)
           WHERE project=? AND automatic=1 AND generation=?""",
        (store.scope, generation),
    ).fetchone()
    if (
        not row
        or not row[0]
        or db.execute(
            "SELECT 1 FROM decisions WHERE project=? AND proposal=? AND state!='已撤回'", key
        ).fetchone()
    ):
        raise LibraryError("自动复盘已停用或建议已处理")
    return row[0]


def _reserve(store, packet, generation):
    day = date.today().isoformat()
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        limit = _permission(db, store, packet, generation)
        if db.execute(
            "SELECT 1 FROM reviews WHERE project=? AND proposal=? AND fingerprint=?",
            (store.scope, packet.proposal.key, packet.fingerprint),
        ).fetchone():
            raise LibraryError("已有相同复盘")
        if not db.execute(
            "INSERT OR IGNORE INTO review_attempts VALUES (?,?,?)",
            (store.scope, day, packet.fingerprint),
        ).rowcount:
            raise LibraryError("今天已尝试复盘这批任务")
        if not db.execute(
            """INSERT INTO review_budget VALUES (?,?,1)
               ON CONFLICT(project,day) DO UPDATE SET count=count+1 WHERE count<?""",
            (store.scope, day, limit),
        ).rowcount:
            raise LibraryError("今天的自动复盘次数已用完")
        db.execute("DELETE FROM review_budget WHERE project=? AND day<?", (store.scope, day))
        db.execute("DELETE FROM review_attempts WHERE project=? AND day<?", (store.scope, day))


def analyze(store, binary, packet, cancel, *, automatic=False, allow_busy=False):
    from .codex_review import run_review
    from .review_log import save

    if type(automatic) is not bool or type(allow_busy) is not bool or automatic and allow_busy:
        raise LibraryError("只有手动复盘可授权本次并行，自动复盘始终等待 Codex 空闲。")
    generation = store.settings()["generation"]

    def before_start():
        _check(store, packet, generation, cancel)
        if automatic:
            _reserve(store, packet, generation)

    options = {"allow_busy": True} if allow_busy else {}
    raw = run_review(
        binary, packet.prompt, cancel, schema=SCHEMA, before_start=before_start, **options
    )
    result = validate_result(packet, raw)
    _check(store, packet, generation, cancel)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if automatic:
            _permission(db, store, packet, generation)
        elif not db.execute(
            "SELECT 1 FROM settings WHERE project=? AND generation=?",
            (store.scope, generation),
        ).fetchone():
            raise LibraryError("复盘依据有变化，请刷新后再复盘")
        if cancel.is_set():
            raise LibraryError("复盘已取消")
        save(db, store, packet, result, "自动" if automatic else "手动")
        if cancel.is_set():
            raise LibraryError("复盘已取消")
    return result


def background_review(store, binary, cancel, pending, tasks, available, targets, on_start=None):
    limit, used = allowance(store)
    if used >= limit or cancel.is_set():
        return ""
    cache = cached(store)
    with store.db() as db:
        attempted = {
            r[0]
            for r in db.execute(
                "SELECT fingerprint FROM review_attempts WHERE project=? AND day=?",
                (store.scope, date.today().isoformat()),
            )
        }
    for p in pending:
        row = targets.get(p.path)
        if (
            p.kind != IMPROVE
            or p.path not in available
            or not row
            or row.team_release_id
            or row.origin.startswith("team://")
        ):
            continue
        digest = available[p.path][2]
        relevant = select_tasks(p, tasks, digest)
        issues = [t for t in relevant if t.problem and t.stamp >= time.time() - 30 * 86400]
        if (
            len({t.thread for t in issues}) < 2
            or not any(t.feedback == REDO for t in issues)
            or matches(p, tasks, digest, cache)
        ):
            continue
        try:
            packet = prepare(p, tasks, digest)
        except (OSError, ValueError):
            continue
        if packet.fingerprint in attempted:
            continue
        if on_start:
            on_start()
        analyze(store, binary, packet, cancel, automatic=True)
        return "新增 1 份 Codex 复盘，请在改进建议中审阅"
    return ""
