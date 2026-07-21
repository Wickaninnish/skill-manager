"""FeedbackCollector 单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.usage.classifier import FeedbackClassifier
from skill_manager.usage.collector import FeedbackCollector
from skill_manager.usage.engine import EvolutionEngine
from skill_manager.usage.tracker import UsageTracker


class TestFeedbackCollectorCollect:
    """collect 方法测试."""

    def test_collect_writes_to_tracker(self, tmp_path: Path) -> None:
        """collect 调用 tracker.record 写入日志."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        collector.collect("codex:test", feedback_type="rephrase", success=True)

        # 验证 tracker 记录
        agg = tracker.get_aggregate("codex:test")
        assert agg is not None
        assert agg.total_count == 1
        assert agg.success_count == 1

    def test_collect_correction_triggers_engine(self, tmp_path: Path) -> None:
        """correction 类型触发 engine.ingest."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=2,
        )
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        collector.collect("codex:test", feedback_type="correction")
        collector.collect("codex:test", feedback_type="correction")

        # engine 应入队
        queue = engine.get_queue()
        assert len(queue) == 1
        assert queue[0]["skill_id"] == "codex:test"

    def test_collect_non_correction_does_not_trigger(self, tmp_path: Path) -> None:
        """rephrase 不触发 engine."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        for _ in range(5):
            collector.collect("codex:test", feedback_type="rephrase")

        assert engine.get_queue() == []

    def test_collect_invalidates_classifier_cache(self, tmp_path: Path) -> None:
        """collect 后 classifier 缓存失效."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        # 预热缓存
        _ = classifier.classify_all()

        collector.collect("codex:test", feedback_type="correction")

        # 缓存应失效，重新扫描后能看到新记录
        result = classifier.classify("codex:test")
        assert result.correction_count == 1

    def test_collect_failure_recording(self, tmp_path: Path) -> None:
        """失败调用也正确记录."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        collector.collect("codex:test", feedback_type="correction", success=False)

        agg = tracker.get_aggregate("codex:test")
        assert agg is not None
        assert agg.total_count == 1
        assert agg.success_count == 0


class TestFeedbackCollectorSummary:
    """摘要查询测试."""

    def test_get_feedback_summary_delegates(self, tmp_path: Path) -> None:
        """get_feedback_summary 委托 classifier."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="correction")
        tracker.record("codex:test", feedback_type="rephrase")

        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        summary = collector.get_feedback_summary("codex:test")
        assert summary.correction_count == 1
        assert summary.rephrase_count == 1
        assert summary.total_feedback == 2

    def test_get_all_summaries(self, tmp_path: Path) -> None:
        """get_all_summaries 返回所有技能."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a", feedback_type="correction")
        tracker.record("codex:b", feedback_type="make_aware")

        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        all_summaries = collector.get_all_summaries()
        assert "codex:a" in all_summaries
        assert "codex:b" in all_summaries
        assert len(all_summaries) == 2


class TestFeedbackCollectorProperties:
    """属性访问测试."""

    def test_properties_return_injected_instances(self, tmp_path: Path) -> None:
        """tracker/classifier/engine 属性返回注入实例."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)
        collector = FeedbackCollector(
            tracker=tracker, classifier=classifier, engine=engine
        )

        assert collector.tracker is tracker
        assert collector.classifier is classifier
        assert collector.engine is engine


class TestSingleton:
    """单例测试."""

    def test_get_feedback_collector_returns_same_instance(self) -> None:
        from skill_manager.usage.collector import get_feedback_collector

        c1 = get_feedback_collector()
        c2 = get_feedback_collector()
        assert c1 is c2
