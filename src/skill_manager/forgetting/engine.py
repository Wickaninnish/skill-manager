"""ForgettingEngine — 评分驱动的渐进式遗忘引擎.

基于 Phase 2 ScoringEngine 的混合评分，
决策技能压缩层级并执行渐进压缩。
所有操作通过 JSONL 审计日志追踪。

设计原则：
- 模块级单例 + 线程安全
- 压缩替代删除（MVSR 覆盖，完整版归档）
- 冷却期通过日志扫描判断
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.forgetting.compressor import ProgressiveSummarizer
from skill_manager.forgetting.models import (
    CompressionLayer,
    ForgettingDecision,
    ForgettingRecord,
    ForgettingReport,
)

logger = logging.getLogger(__name__)

DEFAULT_LOG_DIR = "data/forgetting"
DEFAULT_LOG_FILE = "forgetting_log.jsonl"

# 默认阈值（可环境变量覆盖）
DEFAULT_COMPACT_SCORE = 40
DEFAULT_COMPACT_DAYS = 30
DEFAULT_SUMMARY_SCORE = 25
DEFAULT_SUMMARY_DAYS = 60
DEFAULT_MVSR_SCORE = 10
DEFAULT_MVSR_DAYS = 90
DEFAULT_COOLDOWN_DAYS = 30

# P2: 保护阈值环境变量
_PROTECT_IMPORTANCE = int(os.environ.get("SKILL_FORGET_PROTECT_IMPORTANCE", "10"))

_LAYER_META_KEY = "_sm_forget_layer"


class ForgettingEngine:
    """遗忘引擎.

    使用方式:
        engine = ForgettingEngine()
        report = engine.analyze_all()        # 扫描候选
        records = engine.execute(decisions)  # 执行压缩
        restored = engine.restore("id")      # 恢复
    """

    def __init__(
        self,
        scorer: Optional[object] = None,
        tracker: Optional[object] = None,
        registry: Optional[object] = None,
        versioner: Optional[object] = None,
        log_dir: str | Path | None = None,
    ) -> None:
        """初始化遗忘引擎.

        Args:
            scorer: ScoringEngine 实例
            tracker: UsageTracker 实例
            registry: SkillRegistry 实例
            versioner: VersionManager 实例
            log_dir: 日志目录
        """
        if scorer is None:
            from skill_manager.usage.scorer import get_scoring_engine
            scorer = get_scoring_engine()
        if tracker is None:
            from skill_manager.usage.tracker import get_usage_tracker
            tracker = get_usage_tracker()
        if registry is None:
            from skill_manager.skill.registry import get_skill_registry
            registry = get_skill_registry()
        if versioner is None:
            from skill_manager.merge_optimize.versioner import get_version_manager
            versioner = get_version_manager()

        self._scorer = scorer
        self._tracker = tracker
        self._registry = registry
        self._versioner = versioner
        self._summarizer = ProgressiveSummarizer()
        self._lock = threading.Lock()

        if log_dir is None:
            log_dir = os.environ.get("SKILL_FORGET_LOG_DIR", DEFAULT_LOG_DIR)
        self._log_dir = Path(log_dir)
        self._log_path = self._log_dir / DEFAULT_LOG_FILE
        self._log_dir.mkdir(parents=True, exist_ok=True)

        # 可配置阈值
        self._compact_score = self._resolve_param(
            "SKILL_FORGET_COMPACT_SCORE", DEFAULT_COMPACT_SCORE
        )
        self._compact_days = self._resolve_param(
            "SKILL_FORGET_COMPACT_DAYS", DEFAULT_COMPACT_DAYS
        )
        self._summary_score = self._resolve_param(
            "SKILL_FORGET_SUMMARY_SCORE", DEFAULT_SUMMARY_SCORE
        )
        self._summary_days = self._resolve_param(
            "SKILL_FORGET_SUMMARY_DAYS", DEFAULT_SUMMARY_DAYS
        )
        self._mvsr_score = self._resolve_param(
            "SKILL_FORGET_MVSR_SCORE", DEFAULT_MVSR_SCORE
        )
        self._mvsr_days = self._resolve_param(
            "SKILL_FORGET_MVSR_DAYS", DEFAULT_MVSR_DAYS
        )
        self._cooldown_days = self._resolve_param(
            "SKILL_FORGET_COOLDOWN_DAYS", DEFAULT_COOLDOWN_DAYS
        )

        self._cooldown_cache: dict[str, float] | None = None

    # ---- 公开 API ----

    def analyze_all(self) -> ForgettingReport:
        """扫描所有技能，生成遗忘决策报告.

        Returns:
            ForgettingReport
        """
        skills = self._registry.list_all()
        if not skills:
            return ForgettingReport(total_skills=0)

        candidates: list[ForgettingDecision] = []
        skipped_protected = 0

        for skill in skills:
            decision = self.analyze_skill(skill.id)
            if decision is None:
                continue
            if decision.importance >= _PROTECT_IMPORTANCE:
                skipped_protected += 1
                continue
            if decision.should_compress:
                candidates.append(decision)

        return ForgettingReport(
            total_skills=len(skills),
            candidates=candidates,
            skipped_protected=skipped_protected,
        )

    def analyze_skill(self, skill_id: str) -> ForgettingDecision | None:
        """分析单个技能的遗忘决策.

        Args:
            skill_id: 技能 ID

        Returns:
            ForgettingDecision，技能不存在时返回 None
        """
        skill = self._registry.get_by_id(skill_id)
        if skill is None:
            return None

        # 评分
        breakdown = self._scorer.compute_score(skill)

        # 永不过滤
        if breakdown.importance >= _PROTECT_IMPORTANCE:
            return ForgettingDecision(
                skill_id=skill_id,
                skill_name=skill.name,
                current_score=breakdown.total_score,
                usage_count=breakdown.usage_count,
                days_since_last=breakdown.last_used_days,
                importance=breakdown.importance,
                current_layer=CompressionLayer.FULL,
                recommended_layer=CompressionLayer.FULL,
                should_compress=False,
                reason=f"importance={breakdown.importance} >= {_PROTECT_IMPORTANCE}，永不过滤",
                cooldown_active=False,
            )

        # 当前层级
        current_layer = self._read_current_layer(skill)

        # 冷却期检查
        cooldown = self._is_in_cooldown(skill_id)

        # 决策
        rec_layer, reason = self._decide_layer(
            breakdown.total_score,
            breakdown.last_used_days,
            current_layer,
        )

        should = rec_layer != current_layer and not cooldown

        return ForgettingDecision(
            skill_id=skill_id,
            skill_name=skill.name,
            current_score=breakdown.total_score,
            usage_count=breakdown.usage_count,
            days_since_last=breakdown.last_used_days,
            importance=breakdown.importance,
            current_layer=current_layer,
            recommended_layer=rec_layer,
            should_compress=should,
            reason=reason if should else (
                "冷却期内" if cooldown else "无需压缩"
            ),
            cooldown_active=cooldown,
        )

    def execute(
        self,
        decisions: list[ForgettingDecision],
        dry_run: bool = False,
    ) -> list[ForgettingRecord]:
        """执行遗忘决策.

        Args:
            decisions: 决策列表
            dry_run: 仅预览不执行

        Returns:
            审计记录列表
        """
        records: list[ForgettingRecord] = []

        for dec in decisions:
            if not dec.should_compress:
                continue

            if dec.cooldown_active:
                logger.info("Skipping %s: cooldown active", dec.skill_id)
                continue

            skill = self._registry.get_by_id(dec.skill_id)
            if skill is None:
                continue

            if dry_run:
                records.append(self._make_record(
                    dec, backup_version=0
                ))
                continue

            with self._lock:
                # 归档
                reason = f"pre-compress-to-{dec.recommended_layer.value}"
                backup_ver = self._versioner.archive(skill, reason=reason)

                # 压缩
                compressed = self._summarizer.compress(
                    skill, dec.recommended_layer, backup_version=backup_ver
                )

                # 注册
                self._registry.add_skill(compressed)

                # 审计日志
                record = self._make_record(dec, backup_version=backup_ver)
                self._append_log(record)
                records.append(record)

                logger.info(
                    "Compressed %s: %s → %s (v%d)",
                    dec.skill_id,
                    dec.current_layer.value,
                    dec.recommended_layer.value,
                    backup_ver,
                )

        return records

    def restore(
        self, skill_id: str, to_layer: CompressionLayer = CompressionLayer.FULL
    ) -> CanonicalSkill | None:
        """从版本历史恢复技能到指定层级.

        Args:
            skill_id: 技能 ID
            to_layer: 目标层级，默认为完整版(FULL)

        Returns:
            恢复后的 CanonicalSkill
        """
        skill = self._registry.get_by_id(skill_id)
        if skill is None:
            logger.warning("Restore failed: skill not found: %s", skill_id)
            return None

        # 尝试从 metadata 获取原始 instructions
        original = skill.metadata.get("_sm_forget_original_instructions")
        if not original or not isinstance(original, str):
            logger.warning("No original instructions backup for: %s", skill_id)
            return None

        # 恢复到 FULL 状态
        restored = skill.model_copy(deep=True)
        restored.instructions = original
        restored.metadata["_sm_forget_layer"] = "full"

        if to_layer != CompressionLayer.FULL:
            # 重新进行目标层级的压缩（此时 restored 是 FULL 版）
            restored = self._summarizer.compress(restored, to_layer, backup_version=0)

        self._registry.add_skill(restored)

        # 审计日志
        now = datetime.now(timezone.utc).isoformat()
        record: ForgettingRecord = {
            "skill_id": skill_id,
            "timestamp": now,
            "action": "restore",
            "from_layer": self._read_current_layer(skill).value,
            "to_layer": to_layer.value,
            "score_before": 0,
            "backup_version": 0,
            "reason": f"手动恢复至 {to_layer.value}",
        }
        self._append_log(record)

        logger.info("Restored skill to %s: %s", to_layer.value, skill_id)
        return restored

    def get_log(
        self,
        skill_id: str | None = None,
        limit: int = 50,
    ) -> list[ForgettingRecord]:
        """查询审计日志.

        Args:
            skill_id: 过滤技能 ID（None=全部）
            limit: 最多返回条数

        Returns:
            审计记录列表
        """
        records: list[ForgettingRecord] = []
        if not self._log_path.exists():
            return records

        try:
            with open(self._log_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue

                    if skill_id and entry.get("skill_id") != skill_id:
                        continue

                    records.append(ForgettingRecord(
                        skill_id=entry.get("skill_id", ""),
                        timestamp=entry.get("timestamp", ""),
                        action=entry.get("action", ""),
                        from_layer=entry.get("from_layer", ""),
                        to_layer=entry.get("to_layer", ""),
                        score_before=entry.get("score_before", 0.0),
                        backup_version=entry.get("backup_version", 0),
                        reason=entry.get("reason", ""),
                    ))
        except OSError as e:
            logger.error("Failed to read forgetting log: %s", e)

        return records[-limit:]

    # ---- 内部方法 ----

    def _decide_layer(
        self,
        score: float,
        days: float | None,
        current: CompressionLayer,
    ) -> tuple[CompressionLayer, str]:
        """根据评分和天数决策压缩层级."""
        if days is None:
            days = 0

        if score < self._mvsr_score and days >= self._mvsr_days:
            return CompressionLayer.MVSR, (
                f"score={score:.1f}<{self._mvsr_score}, "
                f"days={days:.0f}>={self._mvsr_days}"
            )
        elif score < self._summary_score and days >= self._summary_days:
            return CompressionLayer.SUMMARY, (
                f"score={score:.1f}<{self._summary_score}, "
                f"days={days:.0f}>={self._summary_days}"
            )
        elif score < self._compact_score and days >= self._compact_days:
            return CompressionLayer.COMPACT, (
                f"score={score:.1f}<{self._compact_score}, "
                f"days={days:.0f}>={self._compact_days}"
            )

        return CompressionLayer.FULL, "保持完整"

    def _load_cooldown_cache(self) -> None:
        """加载冷却期缓存."""
        self._cooldown_cache = {}
        if not self._log_path.exists():
            return
        try:
            with open(self._log_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue

                    skill_id = entry.get("skill_id")
                    if not skill_id:
                        continue

                    ts_str = entry.get("timestamp", "")
                    try:
                        ts = datetime.fromisoformat(ts_str).timestamp()
                        # 只记录该技能最后一次的操作时间
                        if skill_id not in self._cooldown_cache or ts > self._cooldown_cache[skill_id]:
                            self._cooldown_cache[skill_id] = ts
                    except (ValueError, TypeError):
                        continue
        except OSError as e:
            logger.error("Failed to load forgetting log for cache: %s", e)

    def _is_in_cooldown(self, skill_id: str) -> bool:
        """检查技能是否处于冷却期."""
        if self._cooldown_cache is None:
            with self._lock:
                if self._cooldown_cache is None:
                    self._load_cooldown_cache()

        assert self._cooldown_cache is not None
        last_ts = self._cooldown_cache.get(skill_id, 0.0)
        
        now = datetime.now(timezone.utc).timestamp()
        cooldown_seconds = self._cooldown_days * 86400

        return (now - last_ts) < cooldown_seconds

    def _make_record(
        self, dec: ForgettingDecision, backup_version: int
    ) -> ForgettingRecord:
        """构造审计记录."""
        return ForgettingRecord(
            skill_id=dec.skill_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
            action="compress",
            from_layer=dec.current_layer.value,
            to_layer=dec.recommended_layer.value,
            score_before=dec.current_score,
            backup_version=backup_version,
            reason=dec.reason,
        )

    def _append_log(self, record: ForgettingRecord) -> None:
        """追加审计日志."""
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
                
            # 更新缓存
            if self._cooldown_cache is not None:
                try:
                    ts = datetime.fromisoformat(record["timestamp"]).timestamp()
                    self._cooldown_cache[record["skill_id"]] = ts
                except (ValueError, TypeError, KeyError):
                    pass
                    
        except OSError as e:
            logger.error("Failed to write forgetting log: %s", e)

    @staticmethod
    def _read_current_layer(skill: CanonicalSkill) -> CompressionLayer:
        """从 metadata 读取当前压缩层级."""
        raw = skill.metadata.get(_LAYER_META_KEY, "full")
        try:
            return CompressionLayer(str(raw))
        except ValueError:
            return CompressionLayer.FULL

    @staticmethod
    def _resolve_param(env_key: str, default: float) -> float:
        """解析环境变量配置."""
        val = os.environ.get(env_key)
        if val is not None:
            try:
                return float(val)
            except ValueError:
                pass
        return default


# ============================================================
# 模块级单例
# ============================================================

_engine_instance: Optional[ForgettingEngine] = None
_engine_lock = threading.Lock()


def get_forgetting_engine(
    scorer: Optional[object] = None,
    tracker: Optional[object] = None,
    registry: Optional[object] = None,
    versioner: Optional[object] = None,
) -> ForgettingEngine:
    """获取全局 ForgettingEngine 单例."""
    global _engine_instance
    if _engine_instance is None:
        with _engine_lock:
            if _engine_instance is None:
                _engine_instance = ForgettingEngine(
                    scorer=scorer,
                    tracker=tracker,
                    registry=registry,
                    versioner=versioner,
                )
    return _engine_instance
