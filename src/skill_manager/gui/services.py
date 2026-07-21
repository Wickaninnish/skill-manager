"""GUI 服务层 — 引擎 API 的薄封装.

设计原则：
- 不依赖 streamlit / pandas，返回纯 Python 结构（dict / list / 引擎模型对象），便于单元测试。
- 只调用现有引擎单例的公开方法，复用 CLI 已验证的调用方式。
- 所有写操作统一经过备份与事务发布层。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Optional

# ============================================================
# 引擎访问助手
# ============================================================


def get_registry() -> Any:
    """获取全局技能注册表单例."""
    from skill_manager.skill.registry import get_skill_registry

    return get_skill_registry()


def reload_registry() -> None:
    """从磁盘重新加载技能注册表."""
    get_registry().reload()


def _adapter_registry() -> Any:
    from skill_manager.adapters.registry import get_adapter_registry

    return get_adapter_registry()


def _persist(skill: Any) -> bool:
    """Persist one skill through the active platform publisher."""
    from skill_manager.skill.persistence import persist_skill

    return persist_skill(skill, _adapter_registry())


def _persist_ids(skill_ids: list[str], operation: str = "update") -> None:
    """Persist all affected skills as one backed-up transaction."""
    from skill_manager.skill.persistence import persist_skills

    registry = get_registry()
    skills: list[Any] = []
    for sid in skill_ids:
        if not sid:
            continue
        skill = registry.get_by_id(sid)
        if skill is not None:
            skills.append(skill)
    result = persist_skills(skills, _adapter_registry(), operation=operation)
    if not result.success:
        reload_registry()
        raise RuntimeError(result.error or "技能目录写入失败")
    reload_registry()


def _is_deprecated(skill: Any) -> bool:
    return bool(skill.metadata.get("_sm_deprecated", False))


# ============================================================
# 概览
# ============================================================


def overview_stats() -> dict[str, Any]:
    """技能库总览统计."""
    registry = get_registry()
    stats = registry.stats()
    from skill_manager.skill.managed_root import ManagedRootStore

    active = ManagedRootStore().get_active()
    return {
        "total": int(stats.get("total", 0)),
        "by_format": dict(stats.get("by_format", {})),
        "formats": list(registry.list_formats()),
        "mode": "single-platform",
        "managed_root": active.skills_path if active else "",
        "managed_platform": active.platform if active else "",
        "backup_root": active.backup_path if active else "",
    }


def daemon_health() -> dict[str, Any]:
    """守护进程健康状态（合并注册表与进化队列的实时信息）."""
    from skill_manager.scheduler import get_daemon_status

    status = dict(get_daemon_status())
    status.setdefault("is_running", False)

    # 实时补充进化队列大小（daemon 未运行时 status 中可能没有）
    try:
        from skill_manager.usage.engine import get_evolution_engine

        status["evolution_queue_size"] = len(get_evolution_engine().get_queue())
    except Exception:
        status.setdefault("evolution_queue_size", 0)

    status["registered_skills"] = get_registry().count()
    return status


def tail_log(path: str = "data/daemon.log", lines: int = 30) -> str:
    """读取日志文件末尾 N 行."""
    log_path = Path(path)
    if not log_path.exists():
        return "(日志文件不存在)"
    try:
        content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        return f"(读取日志失败: {e})"
    if not content:
        return "(日志为空)"
    return "\n".join(content[-lines:])


def trigger_similarity_scan() -> None:
    """写入触发文件，通知运行中的守护进程执行相似度扫描."""
    from skill_manager.scheduler import SkillDaemon

    SkillDaemon.signal_similarity_scan()


def trigger_optimize() -> None:
    """写入触发文件，通知运行中的守护进程执行一次优化."""
    from skill_manager.scheduler import SkillDaemon

    SkillDaemon.signal_optimize()


# ============================================================
# 评分与排名
# ============================================================


def ranking(limit: int = 20, format_filter: Optional[str] = None) -> list[dict[str, Any]]:
    """按评分排名返回技能列表."""
    from skill_manager.usage.scorer import get_scoring_engine

    registry = get_registry()
    engine = get_scoring_engine()

    skills = (
        registry.get_by_format(format_filter) if format_filter else registry.list_all()
    )
    rankings = engine.rank_all(skills, limit=limit)

    rows: list[dict[str, Any]] = []
    for i, b in enumerate(rankings, start=1):
        rows.append(
            {
                "#": i,
                "名称": b.skill_name or b.skill_id,
                "ID": b.skill_id,
                "格式": b.skill_id.split(":")[0] if ":" in b.skill_id else "-",
                "总分": round(b.total_score, 1),
                "频率分": round(b.freq_score, 1),
                "时间衰减": round(b.recency_score, 1),
                "使用次数": b.usage_count,
                "最近使用(天)": (
                    round(b.last_used_days, 1) if b.last_used_days is not None else None
                ),
                "重要性": b.importance,
            }
        )
    return rows


# ============================================================
# 技能库
# ============================================================


def list_skills(
    format_filter: Optional[str] = None,
    query: Optional[str] = None,
    include_deprecated: bool = False,
) -> list[dict[str, Any]]:
    """列出技能（含评分摘要），供表格展示."""
    from skill_manager.usage.scorer import get_scoring_engine

    registry = get_registry()
    engine = get_scoring_engine()

    if query:
        skills = registry.search(query)
        if format_filter:
            skills = [s for s in skills if s.source_format == format_filter]
    elif format_filter:
        skills = registry.get_by_format(format_filter)
    else:
        skills = registry.list_all()

    rows: list[dict[str, Any]] = []
    for skill in skills:
        deprecated = _is_deprecated(skill)
        if deprecated and not include_deprecated:
            continue
        breakdown = engine.compute_score(skill)
        triggers = ", ".join(skill.triggers[:3])
        if len(skill.triggers) > 3:
            triggers += f" (+{len(skill.triggers) - 3})"
        rows.append(
            {
                "ID": skill.id,
                "名称": skill.name,
                "格式": skill.source_format,
                "触发条件": triggers or "(无)",
                "总分": round(breakdown.total_score, 1),
                "使用次数": breakdown.usage_count,
                "重要性": breakdown.importance,
                "已废弃": deprecated,
            }
        )
    rows.sort(key=lambda r: r["总分"], reverse=True)
    return rows


def skill_ids(include_deprecated: bool = True) -> list[str]:
    """返回所有技能 ID（用于下拉选择）."""
    registry = get_registry()
    ids = []
    for s in registry.list_all():
        if not include_deprecated and _is_deprecated(s):
            continue
        ids.append(s.id)
    return sorted(ids)


def skill_detail(skill_id: str) -> Optional[dict[str, Any]]:
    """返回技能完整详情 + 评分明细."""
    from skill_manager.usage.scorer import get_scoring_engine

    registry = get_registry()
    skill = registry.get_by_id(skill_id)
    if skill is None:
        return None

    breakdown = get_scoring_engine().compute_score(skill)
    return {
        "id": skill.id,
        "name": skill.name,
        "source_format": skill.source_format,
        "description": skill.description,
        "triggers": list(skill.triggers),
        "instructions": skill.instructions,
        "examples": [{"input": e.input, "output": e.output} for e in skill.examples],
        "resources": list(skill.resources),
        "metadata": dict(skill.metadata),
        "deprecated": _is_deprecated(skill),
        "score": {
            "total_score": round(breakdown.total_score, 1),
            "freq_score": round(breakdown.freq_score, 1),
            "recency_score": round(breakdown.recency_score, 1),
            "importance_score": round(breakdown.importance_score, 1),
            "usage_count": breakdown.usage_count,
            "last_used_days": breakdown.last_used_days,
            "importance": breakdown.importance,
        },
    }


def set_importance(skill_id: str, value: int) -> dict[str, Any]:
    """设置技能重要性并持久化（0-10）."""
    if not 0 <= value <= 10:
        return {"ok": False, "message": "重要性必须在 0 到 10 之间"}

    registry = get_registry()
    skill = registry.get_by_id(skill_id)
    if skill is None:
        return {"ok": False, "message": f"未找到技能: {skill_id}"}

    skill.metadata["importance"] = value
    ok = _persist(skill)
    if not ok:
        reload_registry()
        return {"ok": False, "message": "重要性未保存，原目录保持不变"}
    return {
        "ok": True,
        "message": f"已将 {skill_id} 的重要性设置为 {value}",
    }


def record_feedback(
    skill_id: str, success: bool = True, feedback_type: str = "unknown"
) -> dict[str, Any]:
    """记录一次使用/反馈事件."""
    from skill_manager.usage.tracker import get_usage_tracker

    get_usage_tracker().record(skill_id, success=success, feedback_type=feedback_type)
    status = "成功" if success else "失败"
    return {"ok": True, "message": f"已记录 {skill_id} ({status}, {feedback_type})"}


def list_formats() -> list[str]:
    """列出所有支持的平台格式."""
    return _adapter_registry().list_formats()


def export_skill(skill_id: str, target_format: str) -> dict[str, Any]:
    """将技能导出为指定格式文本."""
    registry = get_registry()
    skill = registry.get_by_id(skill_id)
    if skill is None:
        return {"ok": False, "error": f"未找到技能: {skill_id}", "content": ""}
    try:
        content = _adapter_registry().serialize_skill(skill, target_format)
        return {"ok": True, "error": "", "content": content}
    except KeyError:
        return {
            "ok": False,
            "error": f"不支持的格式: {target_format}",
            "content": "",
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"导出失败: {e}", "content": ""}


# ============================================================
# 导入
# ============================================================

_EXT_BY_FORMAT = {"chatgpt": ".json", "cursor": ".mdc"}
_SOURCE_INDEX_PATH = Path("data/managed_sources.json")


def _load_source_index() -> dict[str, dict[str, str]]:
    try:
        value = json.loads(_SOURCE_INDEX_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_source_index(value: dict[str, dict[str, str]]) -> None:
    _SOURCE_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    _SOURCE_INDEX_PATH.write_text(
        json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def discover_standard_skills(
    home: str | Path | None = None,
    project: str | Path | None = None,
) -> list[dict[str, Any]]:
    """扫描当前用户和项目的标准技能位置，仅返回预览、不写盘。"""
    from skill_manager.skill.discovery import discover_standard

    return discover_standard(
        get_registry().list_all(), _load_source_index(), home=home, project=project
    )


def preview_directory(
    path: str,
    recursive: bool = True,
    platform: Optional[str] = None,
) -> list[dict[str, Any]]:
    """预览任意目录；platform 可明确 SKILL.md 属于哪个平台。"""
    from skill_manager.skill.discovery import classify_candidates, discover_path

    rows = discover_path(path, platform=platform, recursive=recursive)
    return classify_candidates(rows, get_registry().list_all(), _load_source_index())


def preview_uploaded(
    files: list[tuple[str, bytes]], platform: Optional[str] = None
) -> list[dict[str, Any]]:
    """预览浏览器上传的文件/目录内容，不写入管理目录。"""
    from skill_manager.skill.discovery import classify_candidates, content_fingerprint
    from skill_manager.skill.loader import SkillLoader

    rows: list[dict[str, Any]] = []
    for filename, content in files:
        suffix = Path(filename).suffix or _EXT_BY_FORMAT.get(platform or "", ".md")
        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", suffix=suffix, delete=False) as tmp:
                tmp.write(content)
                tmp_path = Path(tmp.name)
            skill = SkillLoader().load_file(tmp_path, format_name=platform)
            skill.source_path = filename
            rows.append({
                "path": filename, "platform": skill.source_format, "scope": "上传",
                "skill_id": skill.id, "name": skill.name, "status": "新增",
                "error": "", "fingerprint": content_fingerprint(skill),
                "_skill": skill, "_content": content,
            })
        except Exception as exc:  # noqa: BLE001
            rows.append({
                "path": filename, "platform": platform or "未知", "scope": "上传",
                "skill_id": "", "name": Path(filename).name, "status": "无效",
                "error": str(exc), "fingerprint": "", "_skill": None,
                "_content": content,
            })
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
    return classify_candidates(rows, get_registry().list_all(), _load_source_index())


def import_previewed(
    candidates: list[dict[str, Any]],
    conflict_choices: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """确认并批量纳管预览项；冲突默认跳过，replace 必须显式传入。"""
    conflict_choices = conflict_choices or {}
    counts = {"added": 0, "updated": 0, "skipped": 0, "conflicts": 0, "failed": 0}
    details: list[dict[str, str]] = []
    source_index = _load_source_index()

    # Local folders are adopted in place.  They are never copied into
    # data/skills in the default single-platform mode.
    local_rows = [
        row for row in candidates
        if row.get("managed_root") and row.get("_content") is None
    ]
    if local_rows:
        roots = {str(Path(row["managed_root"]).resolve()) for row in local_rows}
        platforms = {row.get("platform") for row in local_rows if row.get("platform")}
        invalid = [
            row for row in local_rows
            if row.get("_skill") is None or row.get("status") == "无效"
        ]
        local_versions: dict[str, set[str]] = {}
        for row in local_rows:
            if row.get("skill_id"):
                local_versions.setdefault(row["skill_id"], set()).add(
                    row.get("fingerprint", "")
                )
        duplicate_ids = {
            skill_id for skill_id, fingerprints in local_versions.items()
            if len(fingerprints) > 1
        }
        conflicts = [
            row for row in local_rows if row.get("skill_id") in duplicate_ids
        ]
        if len(roots) != 1 or len(platforms) != 1:
            return {
                "ok": False, **counts,
                "failed": len(local_rows),
                "details": [{
                    "path": "",
                    "result": "失败",
                    "error": "单平台模式一次只能接管一个 skills 目录",
                }],
            }
        if invalid or conflicts:
            return {
                "ok": False,
                **counts,
                "failed": len(invalid),
                "conflicts": len(conflicts),
                "details": [{
                    "path": row.get("path", ""),
                    "result": "冲突" if row in conflicts else "失败",
                    "error": row.get("error") or "目录内存在重复 ID，未接管",
                } for row in invalid + conflicts],
            }

        from skill_manager.skill.managed_root import ManagedRootStore

        root_path = next(iter(roots))
        platform = next(iter(platforms))
        try:
            managed = ManagedRootStore().register(root_path, platform)
        except (OSError, ValueError) as exc:
            return {
                "ok": False,
                **counts,
                "failed": len(local_rows),
                "details": [{
                    "path": root_path,
                    "result": "失败",
                    "error": str(exc),
                }],
            }
        for row in local_rows:
            skill = row["_skill"]
            source_index[skill.id] = {
                "path": row["path"],
                "fingerprint": row["fingerprint"],
            }
            if row.get("status") == "已管理":
                counts["skipped"] += 1
            else:
                counts["added"] += 1
            details.append({
                "path": row["path"],
                "result": "接管",
                "error": "",
            })
        _save_source_index(source_index)
        reload_registry()
        trigger_similarity_scan()
        return {
            "ok": True,
            **counts,
            "details": details,
            "mode": "single-platform",
            "managed_root": managed.skills_path,
            "backup_root": managed.backup_path,
        }

    from skill_manager.skill.managed_root import ManagedRootStore

    active_root = ManagedRootStore().get_active()
    if active_root is not None:
        accepted: list[tuple[dict[str, Any], Any, bool]] = []
        for row in candidates:
            status = row.get("status", "无效")
            skill = row.get("_skill")
            if status == "无效" or skill is None:
                counts["failed"] += 1
                details.append({
                    "path": row.get("path", ""),
                    "result": "失败",
                    "error": row.get("error", "无效技能"),
                })
                continue
            if status == "已管理":
                counts["skipped"] += 1
                details.append({
                    "path": row["path"], "result": "跳过", "error": "内容已管理"
                })
                continue
            if status == "冲突" and conflict_choices.get(row["path"]) != "replace":
                counts["conflicts"] += 1
                counts["skipped"] += 1
                details.append({
                    "path": row["path"], "result": "冲突", "error": "未授权覆盖"
                })
                continue
            accepted.append((
                row,
                skill,
                get_registry().get_by_id(skill.id) is not None,
            ))

        if accepted:
            from skill_manager.skill.persistence import persist_skills

            published = persist_skills(
                [item[1] for item in accepted],
                _adapter_registry(),
                operation="add-skills",
            )
            if not published.success:
                counts["failed"] += len(accepted)
                details.extend({
                    "path": row["path"],
                    "result": "失败",
                    "error": published.error or "写入平台目录失败",
                } for row, _, _ in accepted)
                reload_registry()
                return {"ok": False, **counts, "details": details}
            for row, skill, existed in accepted:
                source_index[skill.id] = {
                    "path": row["path"],
                    "fingerprint": row["fingerprint"],
                }
                counts["updated" if existed else "added"] += 1
                details.append({
                    "path": row["path"],
                    "result": "更新" if existed else "新增",
                    "error": "",
                })
        _save_source_index(source_index)
        reload_registry()
        if accepted:
            trigger_similarity_scan()
        return {"ok": counts["failed"] == 0, **counts, "details": details}

    for row in candidates:
        status = row.get("status", "无效")
        skill = row.get("_skill")
        if status == "无效" or skill is None:
            counts["failed"] += 1
            details.append({"path": row.get("path", ""), "result": "失败", "error": row.get("error", "无效技能")})
            continue
        if status == "已管理":
            counts["skipped"] += 1
            details.append({"path": row["path"], "result": "跳过", "error": "内容已管理"})
            continue
        if status == "冲突" and conflict_choices.get(row["path"]) != "replace":
            counts["conflicts"] += 1
            counts["skipped"] += 1
            details.append({"path": row["path"], "result": "冲突", "error": "未授权覆盖"})
            continue

        existed = get_registry().get_by_id(skill.id) is not None
        if not _persist(skill):
            counts["failed"] += 1
            details.append({"path": row["path"], "result": "失败", "error": "技能写入失败"})
            continue
        source_index[skill.id] = {"path": row["path"], "fingerprint": row["fingerprint"]}
        counts["updated" if existed else "added"] += 1
        details.append({"path": row["path"], "result": "更新" if existed else "新增", "error": ""})

    _save_source_index(source_index)
    reload_registry()  # batch reload once; no fabricated usage event
    if counts["added"] or counts["updated"]:
        trigger_similarity_scan()
    return {"ok": counts["failed"] == 0, **counts, "details": details}


def import_uploaded(
    filename: str, content: bytes, format_name: Optional[str] = None
) -> dict[str, Any]:
    """导入上传的技能文件内容."""
    from skill_manager.skill.loader import SkillLoader

    suffix = Path(filename).suffix or _EXT_BY_FORMAT.get(format_name or "", ".md")
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=suffix, delete=False
        ) as tmp:
            tmp.write(content)
            tmp_path = Path(tmp.name)

        skill = SkillLoader().load_file(tmp_path, format_name=format_name)
        if not _persist(skill):
            raise OSError("技能写入失败")
        reload_registry()
        trigger_similarity_scan()

        return {
            "ok": True,
            "skill_id": skill.id,
            "name": skill.name,
            "source_format": skill.source_format,
            "triggers": list(skill.triggers),
            "error": "",
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "skill_id": "", "name": "", "error": str(e)}
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def import_directory(
    path: str, recursive: bool = True, platform: Optional[str] = None
) -> dict[str, Any]:
    """批量导入目录下所有技能文件."""
    try:
        candidates = preview_directory(path, recursive=recursive, platform=platform)
        result = import_previewed(candidates)
        return {
            "ok": result["ok"],
            "count": result["added"] + result["updated"],
            "error": "" if result["ok"] else "部分技能导入失败",
            **result,
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "count": 0, "error": str(e)}


def clear_managed_skills() -> dict[str, Any]:
    """Stop managing the active root; retain every platform skill file."""
    from skill_manager.skill.managed_root import ManagedRootStore

    skills_dir = Path("data/skills")
    managed_ids = {skill.id for skill in get_registry().list_all()}
    deleted = 0
    failures: list[str] = []
    detached = 0
    root_store = ManagedRootStore()
    active_root = root_store.get_active()

    if active_root is not None:
        root_store.clear_active()
        detached = len(managed_ids)
    elif not root_store.is_configured() and skills_dir.exists():
        root = skills_dir.resolve()
        for path in skills_dir.iterdir():
            if path.name == ".gitkeep" or not path.is_file():
                continue
            try:
                path.resolve().relative_to(root)
                path.unlink()
                deleted += 1
            except (OSError, ValueError) as exc:
                failures.append(f"{path}: {exc}")

    reload_registry()
    remaining_ids = {skill.id for skill in get_registry().list_all()}
    removed_ids = managed_ids - remaining_ids

    cache_removed = 0
    similarity_dir = Path("data/similarity")
    if similarity_dir.exists():
        for cache_path in similarity_dir.glob("*.json"):
            try:
                value = json.loads(cache_path.read_text(encoding="utf-8"))
                if not isinstance(value, dict):
                    continue
                # Embeddings are keyed by skill ID. Pair/adjudication caches do
                # not retain IDs, so when the entire library is cleared their
                # complete contents are derived and safe to discard.
                if cache_path.name == "embeddings.json":
                    kept = {key: item for key, item in value.items() if key not in removed_ids}
                    cache_removed += len(value) - len(kept)
                elif not remaining_ids:
                    kept = {}
                    cache_removed += len(value)
                else:
                    # Opaque pair caches cannot be pruned safely when a
                    # partial deletion leaves some managed skills behind.
                    kept = value
                cache_path.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
            except (OSError, json.JSONDecodeError) as exc:
                failures.append(f"{cache_path}: {exc}")

    dequeued = 0
    try:
        from skill_manager.usage.engine import get_evolution_engine

        engine = get_evolution_engine()
        for skill_id in removed_ids:
            if engine.dequeue(skill_id):
                dequeued += 1
    except Exception as exc:  # noqa: BLE001
        failures.append(f"待优化队列: {exc}")

    try:
        if remaining_ids:
            source_index = _load_source_index()
            _save_source_index({key: value for key, value in source_index.items() if key in remaining_ids})
        else:
            _SOURCE_INDEX_PATH.unlink(missing_ok=True)
    except OSError as exc:
        failures.append(f"{_SOURCE_INDEX_PATH}: {exc}")
    return {
        "deleted": deleted,
        "detached": detached,
        "cache_cleared": cache_removed,
        "dequeued": dequeued,
        "failures": failures,
    }


# ============================================================
# 相似度与合并
# ============================================================


def run_similarity_scan(threshold: float = 0.5, top_n: int = 20) -> Any:
    """全量相似度扫描，返回 SimilarityReport 对象."""
    from skill_manager.similarity.detector import get_similarity_detector

    detector = get_similarity_detector()
    return detector.scan_all(threshold=threshold, top_n=top_n)


def pairs_to_rows(report: Any) -> list[dict[str, Any]]:
    """将相似对转为表格行."""
    overlap_labels = {
        "full": "完全重叠",
        "partial": "部分重叠",
        "complementary": "互补",
        "none": "无",
    }
    rows: list[dict[str, Any]] = []
    for i, p in enumerate(report.pairs, start=1):
        rows.append(
            {
                "#": i,
                "技能 A": p.skill_a_name or p.skill_a_id,
                "技能 B": p.skill_b_name or p.skill_b_id,
                "TF-IDF": round(p.tfidf_score, 2),
                "语义": round(p.semantic_score, 2) if p.semantic_score is not None else None,
                "最终分": round(p.final_score, 2),
                "重叠类型": overlap_labels.get(p.overlap_type, p.overlap_type),
            }
        )
    return rows


def suggestions_to_rows(report: Any) -> list[dict[str, Any]]:
    """将合并建议转为表格行."""
    strategy_labels = {
        "keep_high_performer": "保留高分",
        "specialize": "特殊化",
        "composite": "组合",
    }
    rows: list[dict[str, Any]] = []
    for i, s in enumerate(report.suggestions, start=1):
        rows.append(
            {
                "#": i,
                "策略": strategy_labels.get(s.strategy, s.strategy),
                "保留": s.keep_skill_id or "-",
                "废弃": s.deprecate_skill_id or "-",
                "建议": s.recommended_action,
            }
        )
    return rows


def execute_merge(suggestion: Any) -> dict[str, Any]:
    """执行单条合并建议，并持久化受影响技能."""
    from skill_manager.merge_optimize.merger import get_merge_engine

    result = get_merge_engine().execute(suggestion)

    if result.success:
        affected = [
            result.keep_skill_id,
            result.deprecate_skill_id,
            result.new_skill_id,
            suggestion.pair.skill_a_id,
            suggestion.pair.skill_b_id,
        ]
        try:
            _persist_ids([a for a in affected if a], operation=f"merge-{result.action}")
        except RuntimeError as exc:
            return {
                "ok": False,
                "action": "rollback",
                "message": f"合并未发布：{exc}",
                "new_skill_id": None,
            }

    return {
        "ok": result.success,
        "action": result.action,
        "message": result.message,
        "new_skill_id": result.new_skill_id,
    }


def compare_pair(skill_a: str, skill_b: str) -> dict[str, Any]:
    """比较两个技能的多维度相似度."""
    from skill_manager.similarity.detector import SimilarityDetector

    registry = get_registry()
    obj_a = registry.get_by_id(skill_a)
    obj_b = registry.get_by_id(skill_b)
    if obj_a is None or obj_b is None:
        return {"ok": False, "error": "技能未找到"}

    detector = SimilarityDetector(registry=registry, backend="native")
    report = detector.find_similar(skill_a, threshold=0.0, top_n=100)

    target = None
    for pair in report.pairs:
        if pair.skill_b_id == skill_b or pair.skill_a_id == skill_b:
            target = pair
            break

    if target is None:
        return {
            "ok": True,
            "found": False,
            "message": "两技能相似度极低（未通过粗筛，可能 < 0.3）",
        }

    return {
        "ok": True,
        "found": True,
        "tfidf": round(target.tfidf_score, 3),
        "semantic": (
            round(target.semantic_score, 3) if target.semantic_score is not None else None
        ),
        "behavioral": (
            round(target.behavioral_score, 3)
            if target.behavioral_score is not None
            else None
        ),
        "final": round(target.final_score, 3),
        "overlap_type": target.overlap_type,
    }


# ============================================================
# 优化
# ============================================================


def optimize_check_and_enqueue() -> int:
    """扫描反馈并将达标技能加入优化队列，返回新增数."""
    from skill_manager.usage.engine import get_evolution_engine

    return get_evolution_engine().check_and_enqueue()


def optimize_queue() -> list[dict[str, Any]]:
    """返回优化队列条目."""
    from skill_manager.usage.engine import get_evolution_engine

    queue = get_evolution_engine().get_queue()
    rows: list[dict[str, Any]] = []
    for item in queue:
        rows.append(
            {
                "技能 ID": item.get("skill_id", "-"),
                "correction 次数": item.get("correction_count", 0),
                "入队时间": (item.get("enqueued_at", "") or "")[:19],
            }
        )
    return rows


def preview_optimize(skill_id: str) -> dict[str, Any]:
    """预览优化效果（纯规则）."""
    from skill_manager.merge_optimize.optimizer import get_skill_optimizer

    preview = get_skill_optimizer().preview(skill_id)
    return {
        "skill_id": preview.skill_id,
        "dimension": preview.dimension,
        "original_text": preview.original_text,
        "optimized_text": preview.optimized_text,
        "diff_summary": preview.diff_summary,
    }


def run_optimize(
    skill_id: str, dimension: Optional[str] = None, use_llm: bool = False
) -> dict[str, Any]:
    """执行优化，成功后持久化技能."""
    from skill_manager.merge_optimize.optimizer import SkillOptimizer, get_skill_optimizer

    llm_note = ""
    if use_llm:
        from skill_manager.merge_optimize._dspy_backend import DspyBackend

        backend = DspyBackend()
        if backend.available:
            optimizer: Any = SkillOptimizer(dspy_backend=backend)
        else:
            llm_note = "（DSPy 不可用，已回退纯规则）"
            optimizer = get_skill_optimizer()
    else:
        optimizer = get_skill_optimizer()

    result = optimizer.optimize_specific(skill_id, dimension)

    if result.accepted:
        _persist_ids([result.skill_id], operation="optimize")

    return {
        "ok": result.accepted,
        "skill_id": result.skill_id,
        "dimension": result.dimension,
        "before_version": result.before_version,
        "after_version": result.after_version,
        "changes_summary": result.changes_summary,
        "message": result.message + llm_note,
    }


# ============================================================
# 遗忘
# ============================================================


def run_forget_analyze() -> dict[str, Any]:
    """扫描遗忘候选，返回行数据与统计."""
    from skill_manager.forgetting.engine import get_forgetting_engine

    report = get_forgetting_engine().analyze_all()
    rows: list[dict[str, Any]] = []
    for dec in report.candidates:
        rows.append(
            {
                "ID": dec.skill_id,
                "名称": dec.skill_name or dec.skill_id,
                "评分": round(dec.current_score, 1),
                "未用天数": (
                    round(dec.days_since_last, 0)
                    if dec.days_since_last is not None
                    else None
                ),
                "当前层": dec.current_layer.value,
                "建议层": dec.recommended_layer.value,
                "冷却中": dec.cooldown_active,
                "原因": dec.reason,
            }
        )
    return {
        "rows": rows,
        "total_skills": report.total_skills,
        "skipped_protected": report.skipped_protected,
    }


def forget_preview(skill_id: str, layer: str) -> dict[str, Any]:
    """预览指定技能压缩到目标层的效果."""
    from skill_manager.forgetting.compressor import ProgressiveSummarizer
    from skill_manager.forgetting.models import CompressionLayer

    registry = get_registry()
    skill = registry.get_by_id(skill_id)
    if skill is None:
        return {"ok": False, "error": f"未找到技能: {skill_id}", "text": ""}
    try:
        target = CompressionLayer(layer)
    except ValueError:
        return {"ok": False, "error": f"无效层级: {layer}", "text": ""}

    text = ProgressiveSummarizer().preview(skill, target)
    return {"ok": True, "error": "", "text": text}


def execute_forget(skill_id: str, target_layer: str) -> dict[str, Any]:
    """对单个技能执行压缩，并持久化."""
    from skill_manager.forgetting.engine import get_forgetting_engine
    from skill_manager.forgetting.models import CompressionLayer

    engine = get_forgetting_engine()
    dec = engine.analyze_skill(skill_id)
    if dec is None:
        return {"ok": False, "message": f"未找到技能: {skill_id}"}

    try:
        dec.recommended_layer = CompressionLayer(target_layer)
    except ValueError:
        return {"ok": False, "message": f"无效层级: {target_layer}"}
    dec.should_compress = True

    if dec.cooldown_active:
        return {"ok": False, "message": f"{skill_id} 处于冷却期，跳过"}

    records = engine.execute([dec])
    if not records:
        return {"ok": False, "message": "未执行任何压缩"}

    _persist_ids([skill_id], operation=f"forget-{target_layer}")
    r = records[0]
    return {
        "ok": True,
        "message": f"{skill_id}: {r.get('from_layer')} → {r.get('to_layer')} "
        f"(备份 v{r.get('backup_version')})",
    }


def restore_forget(skill_id: str, to_layer: str = "full") -> dict[str, Any]:
    """从版本历史恢复被压缩技能."""
    from skill_manager.forgetting.engine import get_forgetting_engine
    from skill_manager.forgetting.models import CompressionLayer

    try:
        layer = CompressionLayer(to_layer.lower())
    except ValueError:
        return {"ok": False, "message": f"无效层级: {to_layer}"}

    restored = get_forgetting_engine().restore(skill_id, to_layer=layer)
    if restored is None:
        return {"ok": False, "message": f"无法恢复 {skill_id}：未找到原始备份"}

    _persist_ids([skill_id], operation=f"forget-restore-{to_layer}")
    return {"ok": True, "message": f"已恢复 {skill_id} 到 {layer.value} 版"}


def forget_log(skill_id: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
    """查询遗忘审计日志."""
    from skill_manager.forgetting.engine import get_forgetting_engine

    records = get_forgetting_engine().get_log(skill_id=skill_id, limit=limit)
    action_labels = {"compress": "压缩", "restore": "恢复"}
    rows: list[dict[str, Any]] = []
    for r in records:
        rows.append(
            {
                "时间": (r.get("timestamp", "") or "")[:19],
                "技能": r.get("skill_id", ""),
                "操作": action_labels.get(r.get("action", ""), r.get("action", "")),
                "层级变化": f"{r.get('from_layer', '')} → {r.get('to_layer', '')}",
                "备份版本": r.get("backup_version", "-"),
            }
        )
    return rows


# ============================================================
# 反馈
# ============================================================


def feedback_summaries() -> list[dict[str, Any]]:
    """返回全量反馈分布摘要."""
    from skill_manager.usage.collector import get_feedback_collector

    summaries = get_feedback_collector().get_all_summaries()
    rows: list[dict[str, Any]] = []
    for sid, s in sorted(summaries.items(), key=lambda x: -x[1].correction_count):
        rows.append(
            {
                "技能 ID": sid,
                "correction": s.correction_count,
                "make_aware": s.make_aware_count,
                "rephrase": s.rephrase_count,
                "clarification": s.clarification_count,
                "总计": s.total_feedback,
            }
        )
    return rows
