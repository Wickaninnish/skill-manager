"""EvolutionEngine 单元测试."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_manager.usage.classifier import FeedbackClassifier
from skill_manager.usage.engine import EvolutionEngine
from skill_manager.usage.tracker import UsageTracker


# ---- helpers ----


def _make_tracker_with_feedback(
    tmp_path: Path,
    skill_id: str,
    feedback_type: str = "correction",
    count: int = 1,
) -> UsageTracker:
    """创建 UsageTracker 并写入指定反馈."""
    tracker = UsageTracker(log_dir=tmp_path)
    for _ in range(count):
        tracker.record(skill_id, feedback_type=feedback_type)
    return tracker


# ---- tests ----


class TestEvolutionEngineIngest:
    """ingest 方法测试."""

    def test_ingest_correction_returns_false_below_threshold(
        self, tmp_path: Path
    ) -> None:
        """少于阈值不入队."""
        tracker = _make_tracker_with_feedback(tmp_path, "codex:test", count=1)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=3,
        )

        # 第一次 correction（之前无记录）
        triggered = engine.ingest("codex:test", "correction")
        assert triggered is False

    def test_ingest_three_corrections_triggers_enqueue(
        self, tmp_path: Path
    ) -> None:
        """3 次 correction 触发入队."""
        tracker = _make_tracker_with_feedback(tmp_path, "codex:test", count=0)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=3,
        )

        engine.ingest("codex:test", "correction")
        engine.ingest("codex:test", "correction")
        triggered = engine.ingest("codex:test", "correction")

        assert triggered is True
        queue = engine.get_queue()
        assert len(queue) == 1
        assert queue[0]["skill_id"] == "codex:test"
        assert queue[0]["correction_count"] == 3

    def test_ingest_non_correction_does_nothing(self, tmp_path: Path) -> None:
        """非 correction 类型不触发."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)

        for _ in range(5):
            result = engine.ingest("codex:test", "rephrase")
            assert result is False

        assert engine.get_queue() == []

    def test_ingest_make_aware_does_not_trigger(self, tmp_path: Path) -> None:
        """make_aware 不触发入队."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)

        for _ in range(5):
            engine.ingest("codex:test", "make_aware")

        assert engine.get_queue() == []

    def test_ingest_duplicate_no_double_enqueue(self, tmp_path: Path) -> None:
        """已入队的技能不会重复入队."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=2,
        )

        engine.ingest("codex:test", "correction")
        triggered = engine.ingest("codex:test", "correction")
        assert triggered is True

        # 再次 correction → 已入队，不重复
        triggered2 = engine.ingest("codex:test", "correction")
        assert triggered2 is False

        # 队列仍只有 1 条
        queue = engine.get_queue()
        assert len(queue) == 1


class TestEvolutionEngineTimeThreshold:
    """时间阈值测试 — 通过直接操作内存信号测试."""

    def test_days_threshold_triggers(self, tmp_path: Path) -> None:
        """距首次 correction >= 7 天触发（使用低阈值加速测试）."""
        import time
        from datetime import datetime, timezone

        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=10,  # 设高避免次数触发
            days_threshold=0,  # 立即触发
        )

        triggered = engine.ingest("codex:test", "correction")
        assert triggered is True  # days_threshold=0 立即触发

        queue = engine.get_queue()
        assert len(queue) == 1
        assert queue[0]["skill_id"] == "codex:test"


class TestEvolutionEngineCheckAndEnqueue:
    """check_and_enqueue 方法测试."""

    def test_check_enqueues_high_signal_skills(self, tmp_path: Path) -> None:
        """check_and_enqueue 从 classifier 扫描并入队."""
        tracker = UsageTracker(log_dir=tmp_path)
        for _ in range(4):
            tracker.record("codex:test", feedback_type="correction")
        tracker.record("codex:other", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=3,
        )

        added = engine.check_and_enqueue()
        assert added == 1  # 仅 codex:test 达到 3
        queue = engine.get_queue()
        assert len(queue) == 1
        assert queue[0]["skill_id"] == "codex:test"

    def test_check_no_new_when_below_threshold(self, tmp_path: Path) -> None:
        """未达阈值的技能不入队."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="correction")
        tracker.record("codex:test", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=3,
        )

        added = engine.check_and_enqueue()
        assert added == 0
        assert engine.get_queue() == []

    def test_check_enqueue_empty_registry(self, tmp_path: Path) -> None:
        """空反馈数据不崩溃."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)

        added = engine.check_and_enqueue()
        assert added == 0


class TestEvolutionEngineDequeue:
    """dequeue 方法测试."""

    def test_dequeue_marks_completed(self, tmp_path: Path) -> None:
        """dequeue 后 queue 中不再有该技能."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=tmp_path,
            signal_threshold=2,
        )

        engine.ingest("codex:test", "correction")
        engine.ingest("codex:test", "correction")

        # 确认入队
        assert len(engine.get_queue()) == 1

        # dequeue
        result = engine.dequeue("codex:test")
        assert result is True
        assert engine.get_queue() == []

    def test_dequeue_unknown_skill(self, tmp_path: Path) -> None:
        """dequeue 不存在的技能返回 False."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        engine = EvolutionEngine(classifier=classifier, queue_dir=tmp_path)

        assert engine.dequeue("nonexistent") is False


class TestEvolutionEnginePersistence:
    """队列持久化测试."""

    def test_queue_survives_reload(self, tmp_path: Path) -> None:
        """引擎重新创建后队列仍存在."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)

        queue_dir = tmp_path / "queue"
        engine1 = EvolutionEngine(
            classifier=classifier,
            queue_dir=queue_dir,
            signal_threshold=2,
        )
        engine1.ingest("codex:test", "correction")
        engine1.ingest("codex:test", "correction")

        assert len(engine1.get_queue()) == 1

        # 创建新引擎实例，读取相同的队列文件
        engine2 = EvolutionEngine(
            classifier=classifier,
            queue_dir=queue_dir,
        )
        queue2 = engine2.get_queue()
        assert len(queue2) == 1
        assert queue2[0]["skill_id"] == "codex:test"

    def test_queue_file_created_on_enqueue(self, tmp_path: Path) -> None:
        """入队时自动创建队列文件."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)

        queue_dir = tmp_path / "evolution"
        engine = EvolutionEngine(
            classifier=classifier,
            queue_dir=queue_dir,
            signal_threshold=1,
        )
        engine.ingest("codex:test", "correction")

        queue_file = queue_dir / "evolution_queue.jsonl"
        assert queue_file.exists()

    def test_completed_item_stays_dequeued_after_reload(self, tmp_path: Path) -> None:
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        queue_dir = tmp_path / "queue-completed"
        engine1 = EvolutionEngine(
            classifier=classifier, queue_dir=queue_dir, signal_threshold=1
        )
        engine1.ingest("codex:test", "correction")
        assert engine1.dequeue("codex:test") is True

        engine2 = EvolutionEngine(classifier=classifier, queue_dir=queue_dir)

        assert engine2.get_queue() == []


class TestSingleton:
    """单例测试."""

    def test_get_evolution_engine_returns_same_instance(self) -> None:
        from skill_manager.usage.engine import get_evolution_engine

        e1 = get_evolution_engine()
        e2 = get_evolution_engine()
        assert e1 is e2
