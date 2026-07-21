"""FeedbackClassifier — 反馈分类器.

基于 UsageTracker 的 JSONL 日志，按反馈类型分桶统计，
提供 skill 级反馈分布查询和高信号技能筛选。

设计原则：
- 纯规则驱动（事后分析型），不修改 JSONL 内容
- 通过 UsageTracker 实例读取日志，不独立打开文件
- 内部缓存避免重复扫描
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Optional

from skill_manager.usage.models import FeedbackAggregate

logger = logging.getLogger(__name__)


class FeedbackClassifier:
    """反馈分类器.

    扫描 usage_log.jsonl，按 skill_id 分组统计各 feedback_type 的计数。
    feedback_type 值由调用方在 record-usage 时填入，
    Classifier 仅做聚合统计，不进行实时分类。
    """

    def __init__(self, tracker: Optional[object] = None) -> None:
        """初始化分类器.

        Args:
            tracker: UsageTracker 实例（默认使用全局单例）。
                     通过 tracker._log_path 读取 JSONL 文件。
        """
        if tracker is None:
            from skill_manager.usage.tracker import get_usage_tracker

            tracker = get_usage_tracker()

        self._tracker = tracker
        self._lock = threading.Lock()
        self._cache: dict[str, FeedbackAggregate] | None = None

    # ---- 公开 API ----

    def classify(self, skill_id: str) -> FeedbackAggregate:
        """获取指定技能的反馈聚合.

        Args:
            skill_id: 技能 ID（如 "codex:vercel-deploy"）

        Returns:
            FeedbackAggregate（无记录时返回零值实例）
        """
        self._ensure_cache()
        assert self._cache is not None
        return self._cache.get(
            skill_id,
            FeedbackAggregate(skill_id=skill_id),
        )

    def classify_all(self) -> dict[str, FeedbackAggregate]:
        """获取所有技能的反馈聚合.

        Returns:
            {skill_id: FeedbackAggregate} 字典
        """
        self._ensure_cache()
        assert self._cache is not None
        return dict(self._cache)

    def get_high_signal_skills(self, threshold: int = 3) -> list[FeedbackAggregate]:
        """获取高信号技能列表（correction_count >= threshold）.

        Args:
            threshold: correction 次数阈值（默认 3）

        Returns:
            按 correction_count 降序排列的 FeedbackAggregate 列表
        """
        self._ensure_cache()
        assert self._cache is not None

        results = [
            agg
            for agg in self._cache.values()
            if agg.correction_count >= threshold
        ]
        results.sort(key=lambda a: a.correction_count, reverse=True)
        return results

    def invalidate(self) -> None:
        """清除缓存，下次 classify 时重新扫描 JSONL."""
        with self._lock:
            self._cache = None
            logger.info("FeedbackClassifier cache invalidated")

    # ---- 内部方法 ----

    def _ensure_cache(self) -> None:
        """确保缓存已构建（双重检查锁）."""
        if self._cache is not None:
            return
        with self._lock:
            if self._cache is not None:
                return
            self._cache = self._scan_feedback()

    def _scan_feedback(self) -> dict[str, FeedbackAggregate]:
        """扫描 JSONL 日志，构建 feedback 聚合字典.

        复用 UsageTracker 的容错策略：损坏行跳过 + warning。

        Returns:
            {skill_id: FeedbackAggregate} 字典
        """
        aggregates: dict[str, FeedbackAggregate] = {}
        log_path = self._tracker._log_path

        if not log_path.exists():
            logger.info("Usage log file not found: %s", log_path)
            return aggregates

        try:
            with open(log_path, "r", encoding="utf-8") as f:
                for line_num, line in enumerate(f, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue

                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        logger.warning(
                            "Skipping corrupted line %d in %s",
                            line_num,
                            log_path,
                        )
                        continue

                    skill_id = entry.get("skill_id", "")
                    if not skill_id:
                        continue

                    feedback_type = entry.get("feedback_type", "unknown")

                    # 确保合法值
                    if feedback_type not in (
                        "correction",
                        "make_aware",
                        "rephrase",
                        "clarification",
                        "unknown",
                    ):
                        feedback_type = "unknown"

                    if skill_id not in aggregates:
                        aggregates[skill_id] = FeedbackAggregate(skill_id=skill_id)

                    agg = aggregates[skill_id]
                    agg.total_feedback += 1

                    # 按类型递增
                    if feedback_type == "correction":
                        agg.correction_count += 1
                        # 更新最近 correction 时间
                        ts_str = entry.get("timestamp", "")
                        ts_epoch = self._parse_timestamp(ts_str)
                        if ts_epoch > agg.last_correction_at:
                            agg.last_correction_at = ts_epoch
                    elif feedback_type == "make_aware":
                        agg.make_aware_count += 1
                    elif feedback_type == "rephrase":
                        agg.rephrase_count += 1
                    elif feedback_type == "clarification":
                        agg.clarification_count += 1
                    else:
                        agg.unknown_count += 1

        except OSError as e:
            logger.error("Failed to read usage log for feedback scan: %s", e)

        logger.info(
            "Feedback scan complete: %d skills with feedback",
            len(aggregates),
        )
        return aggregates

    @staticmethod
    def _parse_timestamp(ts_str: str) -> float:
        """将 ISO 8601 时间戳字符串转换为 epoch.

        Args:
            ts_str: ISO 8601 格式时间戳

        Returns:
            epoch timestamp（解析失败返回 0.0）
        """
        try:
            from datetime import datetime

            return datetime.fromisoformat(ts_str).timestamp()
        except (ValueError, TypeError):
            return 0.0


# ============================================================
# 模块级单例
# ============================================================

_classifier_instance: Optional[FeedbackClassifier] = None
_classifier_lock = threading.Lock()


def get_feedback_classifier(tracker: Optional[object] = None) -> FeedbackClassifier:
    """获取全局 FeedbackClassifier 单例.

    Args:
        tracker: UsageTracker 实例（仅在首次创建时使用）

    Returns:
        全局唯一的 FeedbackClassifier 实例
    """
    global _classifier_instance
    if _classifier_instance is None:
        with _classifier_lock:
            if _classifier_instance is None:
                _classifier_instance = FeedbackClassifier(tracker=tracker)
    return _classifier_instance
