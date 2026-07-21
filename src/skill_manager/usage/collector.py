"""FeedbackCollector — 反馈采集封装层.

薄封装层，连接 UsageTracker、FeedbackClassifier 和 EvolutionEngine，
提供统一的反馈采集入口。

设计原则：
- 不引入新的持久化格式，复用 UsageTracker.record()
- correction 类型自动触发 EvolutionEngine.ingest()
- 模块级单例模式
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from skill_manager.usage.models import FeedbackAggregate

logger = logging.getLogger(__name__)


class FeedbackCollector:
    """反馈采集封装层.

    封装 UsageTracker 记录 + 高信号反馈自动路由到 EvolutionEngine。
    """

    def __init__(
        self,
        tracker: Optional[object] = None,
        classifier: Optional[object] = None,
        engine: Optional[object] = None,
    ) -> None:
        """初始化采集器.

        Args:
            tracker: UsageTracker 实例（默认全局单例）
            classifier: FeedbackClassifier 实例（默认全局单例）
            engine: EvolutionEngine 实例（默认全局单例）
        """
        if tracker is None:
            from skill_manager.usage.tracker import get_usage_tracker

            tracker = get_usage_tracker()

        if classifier is None:
            from skill_manager.usage.classifier import get_feedback_classifier

            classifier = get_feedback_classifier()

        if engine is None:
            from skill_manager.usage.engine import get_evolution_engine

            engine = get_evolution_engine()

        self._tracker = tracker
        self._classifier = classifier
        self._engine = engine

    # ---- 属性 ----

    @property
    def tracker(self) -> object:
        """获取关联的 UsageTracker."""
        return self._tracker

    @property
    def classifier(self) -> object:
        """获取关联的 FeedbackClassifier."""
        return self._classifier

    @property
    def engine(self) -> object:
        """获取关联的 EvolutionEngine."""
        return self._engine

    # ---- 公开 API ----

    def collect(
        self,
        skill_id: str,
        feedback_type: str = "unknown",
        success: bool = True,
        context: dict | None = None,
    ) -> None:
        """记录一次技能使用事件并采集反馈.

        1. 调用 tracker.record() 写入 usage_log.jsonl
        2. 若 feedback_type == "correction"，触发 engine.ingest()

        Args:
            skill_id: 技能 ID
            feedback_type: 反馈类型（unknown/rephrase/make_aware/correction/clarification）
            success: 调用是否成功
            context: 可选的上下文数据（预留 Phase 4+ 使用）
        """
        # 记录到 usage_log
        self._tracker.record(
            skill_id=skill_id,
            success=success,
            feedback_type=feedback_type,
        )

        # 高信号反馈 → 进化引擎
        if feedback_type == "correction":
            triggered = self._engine.ingest(skill_id, feedback_type)
            if triggered:
                logger.info(
                    "Correction feedback triggered optimization queue for: %s",
                    skill_id,
                )

        # 使 classifier 缓存失效（数据已变化）
        self._classifier.invalidate()

    def get_feedback_summary(self, skill_id: str) -> FeedbackAggregate:
        """获取指定技能的反馈摘要.

        委托 FeedbackClassifier.classify()。

        Args:
            skill_id: 技能 ID

        Returns:
            FeedbackAggregate 实例
        """
        return self._classifier.classify(skill_id)

    def get_all_summaries(self) -> dict[str, FeedbackAggregate]:
        """获取所有技能的反馈摘要.

        委托 FeedbackClassifier.classify_all()。

        Returns:
            {skill_id: FeedbackAggregate} 字典
        """
        return self._classifier.classify_all()


# ============================================================
# 模块级单例
# ============================================================

_collector_instance: Optional[FeedbackCollector] = None
_collector_lock = threading.Lock()


def get_feedback_collector(
    tracker: Optional[object] = None,
    classifier: Optional[object] = None,
    engine: Optional[object] = None,
) -> FeedbackCollector:
    """获取全局 FeedbackCollector 单例.

    Args:
        tracker: UsageTracker 实例（仅在首次创建时使用）
        classifier: FeedbackClassifier 实例（仅在首次创建时使用）
        engine: EvolutionEngine 实例（仅在首次创建时使用）

    Returns:
        全局唯一的 FeedbackCollector 实例
    """
    global _collector_instance
    if _collector_instance is None:
        with _collector_lock:
            if _collector_instance is None:
                _collector_instance = FeedbackCollector(
                    tracker=tracker,
                    classifier=classifier,
                    engine=engine,
                )
    return _collector_instance
