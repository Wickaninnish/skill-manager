"""FeedbackClassifier 单元测试."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_manager.usage.models import FeedbackAggregate
from skill_manager.usage.classifier import FeedbackClassifier
from skill_manager.usage.tracker import UsageTracker


# ---- helpers ----


def _add_feedback_entry(
    log_path: Path,
    skill_id: str,
    feedback_type: str = "unknown",
    success: bool = True,
    timestamp: str = "2026-07-01T00:00:00",
) -> None:
    """向 JSONL 追加一条反馈记录."""
    entry = json.dumps({
        "skill_id": skill_id,
        "timestamp": timestamp,
        "success": success,
        "feedback_type": feedback_type,
    }) + "\n"
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry)


# ---- tests ----


class TestFeedbackClassifierBasic:
    """基础分类测试."""

    def test_classify_single_correction(self, tmp_path: Path) -> None:
        """单条 correction 反馈计数正确."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        result = classifier.classify("codex:test")

        assert result.skill_id == "codex:test"
        assert result.correction_count == 1
        assert result.make_aware_count == 0
        assert result.rephrase_count == 0
        assert result.clarification_count == 0
        assert result.unknown_count == 0
        assert result.total_feedback == 1
        assert result.last_correction_at > 0

    def test_classify_multiple_types(self, tmp_path: Path) -> None:
        """多种反馈类型各自正确计数."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="correction")
        tracker.record("codex:test", feedback_type="correction")
        tracker.record("codex:test", feedback_type="make_aware")
        tracker.record("codex:test", feedback_type="rephrase")
        tracker.record("codex:test", feedback_type="clarification")
        tracker.record("codex:test", feedback_type="unknown")
        tracker.record("codex:test", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        result = classifier.classify("codex:test")

        assert result.correction_count == 3
        assert result.make_aware_count == 1
        assert result.rephrase_count == 1
        assert result.clarification_count == 1
        assert result.unknown_count == 1
        assert result.total_feedback == 7

    def test_classify_empty_log(self, tmp_path: Path) -> None:
        """空日志返回零值 FeedbackAggregate."""
        tracker = UsageTracker(log_dir=tmp_path)

        classifier = FeedbackClassifier(tracker=tracker)
        result = classifier.classify("codex:noexist")

        assert result.skill_id == "codex:noexist"
        assert result.total_feedback == 0
        assert result.correction_count == 0

    def test_classify_unknown_skill(self, tmp_path: Path) -> None:
        """无记录的技能返回零值实例."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        result = classifier.classify("codex:noexist")

        assert result.skill_id == "codex:noexist"
        assert result.total_feedback == 0


class TestClassifyAll:
    """批量分类测试."""

    def test_classify_all_skills(self, tmp_path: Path) -> None:
        """多技能正确分组."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a", feedback_type="correction")
        tracker.record("codex:a", feedback_type="rephrase")
        tracker.record("codex:b", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        all_results = classifier.classify_all()

        assert "codex:a" in all_results
        assert "codex:b" in all_results
        assert all_results["codex:a"].total_feedback == 2
        assert all_results["codex:a"].correction_count == 1
        assert all_results["codex:b"].total_feedback == 1

    def test_classify_all_empty(self, tmp_path: Path) -> None:
        """空日志返回空字典."""
        tracker = UsageTracker(log_dir=tmp_path)
        classifier = FeedbackClassifier(tracker=tracker)
        assert classifier.classify_all() == {}


class TestHighSignalSkills:
    """高信号技能筛选测试."""

    def test_get_high_signal_default_threshold(self, tmp_path: Path) -> None:
        """默认 threshold=3."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:high", feedback_type="correction")
        tracker.record("codex:high", feedback_type="correction")
        tracker.record("codex:high", feedback_type="correction")
        tracker.record("codex:low", feedback_type="correction")
        tracker.record("codex:low", feedback_type="rephrase")

        classifier = FeedbackClassifier(tracker=tracker)
        high = classifier.get_high_signal_skills()

        assert len(high) == 1
        assert high[0].skill_id == "codex:high"

    def test_get_high_signal_custom_threshold(self, tmp_path: Path) -> None:
        """自定义 threshold."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a", feedback_type="correction")
        tracker.record("codex:a", feedback_type="correction")
        tracker.record("codex:b", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        high = classifier.get_high_signal_skills(threshold=2)

        assert len(high) == 1  # 仅 codex:a 达到 2
        assert high[0].skill_id == "codex:a"

    def test_get_high_signal_empty(self, tmp_path: Path) -> None:
        """无达标技能返回空列表."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a", feedback_type="rephrase")

        classifier = FeedbackClassifier(tracker=tracker)
        assert classifier.get_high_signal_skills() == []


class TestMakeAwareSupport:
    """make_aware 反馈类型测试."""

    def test_make_aware_counted(self, tmp_path: Path) -> None:
        """make_aware 类型被正确计数."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="make_aware")
        tracker.record("codex:test", feedback_type="make_aware")

        classifier = FeedbackClassifier(tracker=tracker)
        result = classifier.classify("codex:test")

        assert result.make_aware_count == 2
        assert result.total_feedback == 2
        assert result.correction_count == 0

    def test_make_aware_not_high_signal(self, tmp_path: Path) -> None:
        """make_aware 不算高信号."""
        tracker = UsageTracker(log_dir=tmp_path)
        for _ in range(5):
            tracker.record("codex:test", feedback_type="make_aware")

        classifier = FeedbackClassifier(tracker=tracker)
        high = classifier.get_high_signal_skills(threshold=3)

        assert high == []  # make_aware 不计入 correction


class TestCache:
    """缓存机制测试."""

    def test_cache_hit(self, tmp_path: Path) -> None:
        """首次 classify 后缓存生效."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        r1 = classifier.classify("codex:test")
        assert r1.correction_count == 1

        # 外部追加一条（不经过 tracker.record，模拟外部写入）
        _add_feedback_entry(
            tracker._log_path, "codex:test", feedback_type="correction",
            timestamp="2026-07-10T00:00:00",
        )

        # 缓存未失效 → 仍是旧值
        r2 = classifier.classify("codex:test")
        assert r2.correction_count == 1

    def test_invalidate_refreshes_cache(self, tmp_path: Path) -> None:
        """invalidate 后重新扫描."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", feedback_type="correction")

        classifier = FeedbackClassifier(tracker=tracker)
        assert classifier.classify("codex:test").correction_count == 1

        # 外部追加
        _add_feedback_entry(
            tracker._log_path, "codex:test", feedback_type="correction",
            timestamp="2026-07-10T00:00:00",
        )
        tracker.reload()  # tracker 先感知
        classifier.invalidate()

        r3 = classifier.classify("codex:test")
        assert r3.correction_count == 2


class TestCorruptLines:
    """容错测试."""

    def test_corrupt_line_skipped(self, tmp_path: Path) -> None:
        """损坏行被跳过，正常行仍可统计."""
        log_dir = tmp_path
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "usage_log.jsonl"

        log_path.write_text(
            '{"skill_id": "codex:a", "timestamp": "2026-01-01T00:00:00",'
            '"success": true, "feedback_type": "correction"}\n'
            "this is not json\n"
            '{"skill_id": "codex:a", "timestamp": "2026-01-02T00:00:00",'
            '"success": true, "feedback_type": "rephrase"}\n',
            encoding="utf-8",
        )

        tracker = UsageTracker(log_dir=log_dir)
        classifier = FeedbackClassifier(tracker=tracker)
        result = classifier.classify("codex:a")

        assert result.total_feedback == 2
        assert result.correction_count == 1
        assert result.rephrase_count == 1


class TestSingleton:
    """单例测试."""

    def test_get_feedback_classifier_returns_same_instance(self) -> None:
        from skill_manager.usage.classifier import get_feedback_classifier

        c1 = get_feedback_classifier()
        c2 = get_feedback_classifier()
        assert c1 is c2
