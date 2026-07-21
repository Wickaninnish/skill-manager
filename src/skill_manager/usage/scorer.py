"""ScoringEngine — 技能评分引擎.

实现混合评分模型：
    total_score = α × freq_score + β × recency_score + γ × importance_score

其中：
- freq_score: 基于使用频率的对数计数器，log2(1 + count) × 10
- recency_score: 基于最近使用时间的指数衰减，100 × e^(-λ × days_since_last)
- importance_score: 用户手动标记 (0-10) × 10
"""

from __future__ import annotations

import logging
import math
import os
import threading
from datetime import datetime, timezone
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.usage.models import ScoreBreakdown
from skill_manager.usage.tracker import UsageTracker, get_usage_tracker

logger = logging.getLogger(__name__)

# 默认评分权重（可环境变量覆盖）
DEFAULT_ALPHA = 0.4  # 频率权重
DEFAULT_BETA = 0.4  # 时间衰减权重
DEFAULT_GAMMA = 0.2  # 重要性权重
DEFAULT_HALF_LIFE_DAYS = 30.0  # 时间衰减半衰期（天）
DEFAULT_IMPORTANCE = 5  # 默认手动重要性


class ScoringEngine:
    """技能评分引擎.

    基于 UsageTracker 的聚合数据 + CanonicalSkill 的 importance 元数据，
    计算混合评分。
    """

    def __init__(
        self,
        tracker: UsageTracker | None = None,
        alpha: float | None = None,
        beta: float | None = None,
        gamma: float | None = None,
        half_life_days: float | None = None,
    ) -> None:
        """初始化评分引擎.

        Args:
            tracker: UsageTracker 实例（默认使用全局单例）
            alpha: 频率权重（默认从 SKILL_SCORE_ALPHA 环境变量读取，回退 0.4）
            beta: 时间衰减权重（默认从 SKILL_SCORE_BETA 环境变量读取，回退 0.4）
            gamma: 重要性权重（默认从 SKILL_SCORE_GAMMA 环境变量读取，回退 0.2）
            half_life_days: 半衰期天数（默认从 SKILL_SCORE_HALF_LIFE 环境变量读取，回退 30）
        """
        self._tracker = tracker or get_usage_tracker()

        # 优先级：构造函数参数 > 环境变量 > 默认值
        self._alpha = self._resolve_param(alpha, "SKILL_SCORE_ALPHA", DEFAULT_ALPHA)
        self._beta = self._resolve_param(beta, "SKILL_SCORE_BETA", DEFAULT_BETA)
        self._gamma = self._resolve_param(gamma, "SKILL_SCORE_GAMMA", DEFAULT_GAMMA)
        self._half_life = self._resolve_param(
            half_life_days, "SKILL_SCORE_HALF_LIFE", DEFAULT_HALF_LIFE_DAYS
        )

        # λ = ln(2) / half_life，用于指数衰减
        self._lambda = math.log(2) / self._half_life

    # ---- 公开 API ----

    def compute_score(
        self,
        skill: CanonicalSkill,
    ) -> ScoreBreakdown:
        """计算单个技能的评分.

        Args:
            skill: CanonicalSkill 实例（用于读取 importance 元数据）

        Returns:
            ScoreBreakdown 评分明细
        """
        skill_id = skill.id
        agg = self._tracker.get_aggregate(skill_id)

        # 计算重要性分
        importance = self._read_importance(skill)
        importance_score = importance * 10.0  # 0-10 → 0-100

        if agg is None or agg.total_count == 0:
            # 无使用记录：仅重要性贡献
            total = self._gamma * importance_score
            return ScoreBreakdown(
                skill_id=skill_id,
                skill_name=skill.name,
                freq_score=0.0,
                recency_score=0.0,
                importance_score=importance_score,
                total_score=self._clamp(total),
                usage_count=0,
                last_used_days=None,
                importance=importance,
            )

        # 计算频率分
        freq_score = self._compute_freq_score(agg.total_count)

        # 计算时间衰减分
        now = datetime.now(timezone.utc).timestamp()
        days_since_last = (now - agg.last_used_at) / 86400.0

        dynamic_half_life = self._half_life
        if agg.intervals:
            intervals_sorted = sorted(agg.intervals)
            p90_idx = int(len(intervals_sorted) * 0.9)
            p90_days = intervals_sorted[p90_idx] / 86400.0
            dynamic_half_life = max(self._half_life, p90_days)

        recency_score = self._compute_recency_score(days_since_last, dynamic_half_life)

        # 加权综合
        total = (
            self._alpha * freq_score
            + self._beta * recency_score
            + self._gamma * importance_score
        )

        return ScoreBreakdown(
            skill_id=skill_id,
            skill_name=skill.name,
            freq_score=self._clamp(freq_score),
            recency_score=self._clamp(recency_score),
            importance_score=importance_score,
            total_score=self._clamp(total),
            usage_count=agg.total_count,
            last_used_days=round(days_since_last, 1),
            importance=importance,
        )

    def rank_all(
        self,
        skills: list[CanonicalSkill],
        limit: int | None = None,
    ) -> list[ScoreBreakdown]:
        """对技能列表批量评分并排名.

        Args:
            skills: CanonicalSkill 列表
            limit: 返回前 N 名（None 表示全部）

        Returns:
            按 total_score 降序排列的 ScoreBreakdown 列表
        """
        results = [self.compute_score(s) for s in skills]
        results.sort(key=lambda b: b.total_score, reverse=True)

        if limit is not None and limit > 0:
            results = results[:limit]

        return results

    # ---- 内部方法 ----

    @staticmethod
    def _compute_freq_score(count: int) -> float:
        """对数频率计数器.

        使用 log2(1 + count) × 10，避免高频技能差异过小，
        同时防止计数器溢出。

        Args:
            count: 使用次数

        Returns:
            频率分（0-100 范围）
        """
        if count <= 0:
            return 0.0
        # log2(1+N)×10: 1次→10, 3次≈20, 7次≈30, 15次≈40, 31次≈50,
        # 63次≈60, 127次≈70, 255次≈80, 511次≈90, 1023次≈100
        return math.log2(1 + count) * 10.0

    def _compute_recency_score(self, days_since_last: float, half_life: float) -> float:
        """指数时间衰减.

        score = 100 × e^(-λ × days)
        半衰期 30 天 → 30天前=50, 60天前=25, 90天前≈12.5

        Args:
            days_since_last: 距最近使用天数
            half_life: 自适应半衰期（天）

        Returns:
            时间衰减分（0-100 范围）
        """
        if days_since_last < 0:
            days_since_last = 0.0
        if half_life <= 0:
            return 0.0
        lambda_val = math.log(2) / half_life
        return 100.0 * math.exp(-lambda_val * days_since_last)

    @staticmethod
    def _read_importance(skill: CanonicalSkill) -> int:
        """从 CanonicalSkill.metadata 读取重要性.

        缺失或异常时回退到默认值 5。

        Args:
            skill: CanonicalSkill 实例

        Returns:
            importance 值（0-10）
        """
        raw = skill.metadata.get("importance", DEFAULT_IMPORTANCE)
        try:
            val = int(raw)  # type: ignore[arg-type]
        except (ValueError, TypeError):
            logger.warning(
                "Invalid importance value for %s: %s, using default %d",
                skill.id,
                raw,
                DEFAULT_IMPORTANCE,
            )
            return DEFAULT_IMPORTANCE

        # 钳制到 [0, 10]
        if val < 0 or val > 10:
            logger.warning(
                "Importance out of range for %s: %d, clamping to [0, 10]",
                skill.id,
                val,
            )
            val = max(0, min(10, val))

        return val

    @staticmethod
    def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
        """将值钳制到 [low, high] 范围."""
        return max(low, min(high, value))

    @staticmethod
    def _resolve_param(
        explicit: float | None,
        env_key: str,
        default: float,
    ) -> float:
        """解析配置参数：显式值 > 环境变量 > 默认值."""
        if explicit is not None:
            return explicit
        env_val = os.environ.get(env_key)
        if env_val is not None:
            try:
                return float(env_val)
            except ValueError:
                logger.warning(
                    "Invalid env %s=%s, using default %.2f",
                    env_key,
                    env_val,
                    default,
                )
        return default


# ============================================================
# 模块级单例
# ============================================================

_scoring_engine_instance: Optional[ScoringEngine] = None
_scorer_lock = threading.Lock()


def get_scoring_engine(
    tracker: UsageTracker | None = None,
) -> ScoringEngine:
    """获取全局 ScoringEngine 单例.

    Args:
        tracker: UsageTracker 实例（仅在首次创建时使用）

    Returns:
        全局唯一的 ScoringEngine 实例
    """
    global _scoring_engine_instance
    if _scoring_engine_instance is None:
        with _scorer_lock:
            if _scoring_engine_instance is None:
                _scoring_engine_instance = ScoringEngine(tracker=tracker)
    return _scoring_engine_instance
