"""UsageTracker 单元测试."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_manager.usage.tracker import UsageTracker
from skill_manager.usage.models import UsageAggregate


class TestUsageTrackerRecord:
    """记录与读取测试."""

    def test_record_creates_log_file(self, tmp_path: Path) -> None:
        """首次 record 应创建日志文件."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", success=True)

        log_path = tmp_path / "usage_log.jsonl"
        assert log_path.exists()

    def test_record_appends_json_line(self, tmp_path: Path) -> None:
        """追加的一行应是合法 JSON."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", success=True, feedback_type="correction")

        log_path = tmp_path / "usage_log.jsonl"
        lines = log_path.read_text(encoding="utf-8").strip().split("\n")
        assert len(lines) == 1

        entry = json.loads(lines[0])
        assert entry["skill_id"] == "codex:test"
        assert entry["success"] is True
        assert entry["feedback_type"] == "correction"
        assert "timestamp" in entry

    def test_record_failure(self, tmp_path: Path) -> None:
        """记录失败的调用."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:test", success=False)

        agg = tracker.get_aggregate("codex:test")
        assert agg is not None
        assert agg.total_count == 1
        assert agg.success_count == 0

    def test_multiple_records_same_skill(self, tmp_path: Path) -> None:
        """同一技能多次记录应正确聚合."""
        tracker = UsageTracker(log_dir=tmp_path)
        for i in range(5):
            tracker.record("codex:test", success=(i % 2 == 0))

        agg = tracker.get_aggregate("codex:test")
        assert agg is not None
        assert agg.total_count == 5
        assert agg.success_count == 3  # 0,2,4 → 3次成功

    def test_multiple_skills(self, tmp_path: Path) -> None:
        """不同技能分别聚合."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a")
        tracker.record("codex:a")
        tracker.record("codex:b")

        agg_a = tracker.get_aggregate("codex:a")
        agg_b = tracker.get_aggregate("codex:b")
        assert agg_a is not None
        assert agg_b is not None
        assert agg_a.total_count == 2
        assert agg_b.total_count == 1

    def test_get_aggregate_unknown_skill(self, tmp_path: Path) -> None:
        """无记录的技能返回 None."""
        tracker = UsageTracker(log_dir=tmp_path)
        assert tracker.get_aggregate("nonexistent") is None


class TestUsageTrackerScan:
    """日志扫描与聚合测试."""

    def test_empty_log(self, tmp_path: Path) -> None:
        """空日志不崩溃."""
        log_dir = tmp_path
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "usage_log.jsonl").write_text("", encoding="utf-8")

        tracker = UsageTracker(log_dir=log_dir)
        assert tracker.get_all_aggregates() == {}
        assert tracker.get_total_entries() == 0

    def test_corrupt_line_skipped(self, tmp_path: Path) -> None:
        """损坏行应被跳过，正常行仍可读取."""
        log_dir = tmp_path
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "usage_log.jsonl").write_text(
            '{"skill_id": "codex:a", "timestamp": "2026-01-01T00:00:00",'
            '"success": true, "feedback_type": "unknown"}\n'
            "this is not json\n"
            '{"skill_id": "codex:b", "timestamp": "2026-01-02T00:00:00",'
            '"success": true, "feedback_type": "unknown"}\n',
            encoding="utf-8",
        )

        tracker = UsageTracker(log_dir=log_dir)
        assert tracker.get_aggregate("codex:a") is not None
        assert tracker.get_aggregate("codex:b") is not None
        assert tracker.get_total_entries() == 2  # 损坏行不计数

    def test_missing_skill_id_skipped(self, tmp_path: Path) -> None:
        """缺少 skill_id 的行应被跳过."""
        log_dir = tmp_path
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "usage_log.jsonl").write_text(
            '{"timestamp": "2026-01-01T00:00:00", "success": true}\n'
            '{"skill_id": "codex:valid", "timestamp": "2026-01-02T00:00:00",'
            '"success": true, "feedback_type": "unknown"}\n',
            encoding="utf-8",
        )

        tracker = UsageTracker(log_dir=log_dir)
        assert tracker.get_total_entries() == 1

    def test_scan_preserves_first_and_last(self, tmp_path: Path) -> None:
        """扫描应正确保留首次/末次使用时间."""
        log_dir = tmp_path
        log_dir.mkdir(parents=True, exist_ok=True)

        # 按时间顺序写入
        entries = [
            {"skill_id": "codex:test", "timestamp": "2026-01-01T00:00:00",
             "success": True, "feedback_type": "unknown"},
            {"skill_id": "codex:test", "timestamp": "2026-06-01T00:00:00",
             "success": True, "feedback_type": "unknown"},
            {"skill_id": "codex:test", "timestamp": "2026-03-01T00:00:00",
             "success": True, "feedback_type": "unknown"},
        ]
        with open(log_dir / "usage_log.jsonl", "w", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps(entry) + "\n")

        tracker = UsageTracker(log_dir=log_dir)
        agg = tracker.get_aggregate("codex:test")
        assert agg is not None
        assert agg.total_count == 3
        # 首次应是最早的时间
        from datetime import datetime
        first_dt = datetime.fromisoformat("2026-01-01T00:00:00")
        last_dt = datetime.fromisoformat("2026-06-01T00:00:00")
        assert agg.first_used_at == first_dt.timestamp()
        assert agg.last_used_at == last_dt.timestamp()


class TestUsageTrackerReload:
    """reload 测试."""

    def test_reload_refreshes_cache(self, tmp_path: Path) -> None:
        """reload 应从文件重新读取."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a")

        # 外部追加一行（模拟其他进程写入）
        log_path = tmp_path / "usage_log.jsonl"
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(
                json.dumps({
                    "skill_id": "codex:b",
                    "timestamp": "2026-07-10T00:00:00",
                    "success": True,
                    "feedback_type": "unknown",
                }) + "\n"
            )

        # reload 前看不到 codex:b
        assert tracker.get_aggregate("codex:b") is None

        # reload 后可以看到
        tracker.reload()
        assert tracker.get_aggregate("codex:b") is not None


class TestGetAllAggregates:
    """get_all_aggregates 测试."""

    def test_returns_copy(self, tmp_path: Path) -> None:
        """返回值应是字典的浅拷贝."""
        tracker = UsageTracker(log_dir=tmp_path)
        tracker.record("codex:a")

        all_aggs = tracker.get_all_aggregates()
        assert "codex:a" in all_aggs

        # 修改返回值不影响内部状态
        all_aggs["new"] = UsageAggregate(skill_id="new")
        assert "new" not in tracker.get_all_aggregates()


class TestSingleton:
    """单例测试."""

    def test_get_usage_tracker_returns_same_instance(self) -> None:
        from skill_manager.usage.tracker import get_usage_tracker

        t1 = get_usage_tracker()
        t2 = get_usage_tracker()
        assert t1 is t2
