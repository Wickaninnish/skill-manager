"""ScoringEngine 单元测试."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.usage.scorer import ScoringEngine
from skill_manager.usage.tracker import UsageTracker


# ---- helpers ----

def _make_skill(
    skill_id: str = "codex:test",
    name: str = "Test Skill",
    importance: int = 5,
) -> CanonicalSkill:
    """快速创建 CanonicalSkill 测试实例."""
    return CanonicalSkill(
        id=skill_id,
        name=name,
        instructions="Test instructions.",
        source_format=skill_id.split(":")[0],
        metadata={"importance": importance},
    )


def _add_usage(
    tracker: UsageTracker,
    skill_id: str,
    count: int = 1,
    success: bool = True,
    days_ago: float = 0.0,
) -> None:
    """添加历史使用记录."""
    from datetime import datetime, timedelta, timezone

    for i in range(count):
        ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        entry = json.dumps({
            "skill_id": skill_id,
            "timestamp": ts,
            "success": success,
            "feedback_type": "unknown",
        }) + "\n"

        log_path = tracker._log_path
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(entry)

    # 重新扫描以更新聚合
    tracker.reload()


# ---- tests ----

class TestScoringEngineBasic:
    """基础评分测试."""

    def test_zero_usage_importance_only(self, tmp_path: Path) -> None:
        """无使用记录时仅 importance 贡献."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=10)
        result = engine.compute_score(skill)

        assert result.usage_count == 0
        assert result.last_used_days is None
        assert result.freq_score == 0.0
        assert result.recency_score == 0.0
        assert result.importance_score == 100.0  # 10 × 10
        assert result.total_score == pytest.approx(20.0, abs=0.1)  # γ=0.2 × 100

    def test_zero_usage_default_importance(self, tmp_path: Path) -> None:
        """无使用记录且默认 importance=5."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=5)
        result = engine.compute_score(skill)

        assert result.importance_score == 50.0
        assert result.total_score == pytest.approx(10.0, abs=0.1)  # 0.2 × 50

    def test_with_usage(self, tmp_path: Path) -> None:
        """有使用记录时 freq 和 recency 应 > 0."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill()
        _add_usage(tracker, skill.id, count=3, days_ago=1.0)

        result = engine.compute_score(skill)

        assert result.usage_count == 3
        assert result.freq_score > 0.0
        assert result.recency_score > 0.0
        assert result.total_score > result.importance_score * engine._gamma

    def test_score_in_0_100_range(self, tmp_path: Path) -> None:
        """总分应在 0-100 范围."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        # 极端情况
        skill_high = _make_skill(importance=10)
        _add_usage(tracker, skill_high.id, count=1000, days_ago=0.0)
        result_high = engine.compute_score(skill_high)
        assert 0.0 <= result_high.total_score <= 100.0

        skill_low = _make_skill(importance=0)
        result_low = engine.compute_score(skill_low)
        assert 0.0 <= result_low.total_score <= 100.0


class TestFreqScore:
    """频率分计算测试."""

    def test_logarithmic_growth(self) -> None:
        """freq_score 应对数增长而非线性."""
        # 1次 → 10, 3次 → 20, 7次 → 30
        assert ScoringEngine._compute_freq_score(1) == pytest.approx(10.0, abs=0.1)
        assert ScoringEngine._compute_freq_score(3) == pytest.approx(20.0, abs=0.1)
        assert ScoringEngine._compute_freq_score(7) == pytest.approx(30.0, abs=0.1)
        assert ScoringEngine._compute_freq_score(15) == pytest.approx(40.0, abs=0.1)
        assert ScoringEngine._compute_freq_score(31) == pytest.approx(50.0, abs=0.1)

    def test_zero_count_returns_zero(self) -> None:
        assert ScoringEngine._compute_freq_score(0) == 0.0

    def test_negative_count_returns_zero(self) -> None:
        assert ScoringEngine._compute_freq_score(-5) == 0.0

    def test_high_count_clamped(self, tmp_path: Path) -> None:
        """即使 count 很大，freq_score 不超 100."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=0)
        _add_usage(tracker, skill.id, count=10000, days_ago=0.0)

        result = engine.compute_score(skill)
        assert result.freq_score <= 100.0


class TestRecencyScore:
    """时间衰减分计算测试."""

    def test_recent_use_high_score(self, tmp_path: Path) -> None:
        """最近使用应得高分."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=0)
        _add_usage(tracker, skill.id, count=1, days_ago=0.0)

        result = engine.compute_score(skill)
        assert result.recency_score == pytest.approx(100.0, abs=1.0)

    def test_old_use_low_score(self, tmp_path: Path) -> None:
        """久未使用应得低分."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=0)
        _add_usage(tracker, skill.id, count=1, days_ago=60.0)

        result = engine.compute_score(skill)
        # 60天 = 2个半衰期 → 25% ≈ 25
        assert result.recency_score == pytest.approx(25.0, abs=2.0)

    def test_half_life_30_days(self, tmp_path: Path) -> None:
        """30天前半衰期 → recency ≈ 50."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=0)
        _add_usage(tracker, skill.id, count=1, days_ago=30.0)

        result = engine.compute_score(skill)
        assert result.recency_score == pytest.approx(50.0, abs=2.0)


class TestImportance:
    """重要性分测试."""

    def test_read_from_metadata(self, tmp_path: Path) -> None:
        """从 metadata 读取 importance."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = _make_skill(importance=7)
        result = engine.compute_score(skill)
        assert result.importance == 7
        assert result.importance_score == 70.0

    def test_default_when_missing(self, tmp_path: Path) -> None:
        """metadata 无 importance 时默认 5."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill = CanonicalSkill(
            id="codex:no-imp",
            name="No Importance",
            instructions="...",
            source_format="codex",
        )
        result = engine.compute_score(skill)
        assert result.importance == 5

    def test_clamp_to_0_10(self, tmp_path: Path) -> None:
        """importance 越界应钳制到 [0, 10]."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill_high = _make_skill(skill_id="codex:high", importance=15)
        result_high = engine.compute_score(skill_high)
        assert result_high.importance == 10

        skill_low = _make_skill(skill_id="codex:low", importance=-3)
        result_low = engine.compute_score(skill_low)
        assert result_low.importance == 0


class TestCustomWeights:
    """自定义权重测试."""

    def test_constructor_params(self, tmp_path: Path) -> None:
        """构造函数传入的权重应生效."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(
            tracker=tracker, alpha=1.0, beta=0.0, gamma=0.0
        )

        skill = _make_skill()
        _add_usage(tracker, skill.id, count=3, days_ago=1.0)

        result = engine.compute_score(skill)
        # α=1.0, β=0, γ=0 → total = freq_score
        assert result.total_score == pytest.approx(result.freq_score, abs=0.1)

    def test_env_var_override(self, tmp_path: Path) -> None:
        """环境变量应覆盖默认值."""
        tracker = UsageTracker(log_dir=tmp_path)

        with patch.dict(os.environ, {"SKILL_SCORE_GAMMA": "1.0"}):
            engine = ScoringEngine(tracker=tracker)
        assert engine._gamma == 1.0

        skill = _make_skill(importance=5)
        result = engine.compute_score(skill)
        # γ=1.0, freq=0, recency=0 → total = 1.0 × 50 = 50
        assert result.total_score == pytest.approx(50.0, abs=0.1)

    def test_invalid_env_var_falls_back(self, tmp_path: Path) -> None:
        """无效环境变量回退到默认值."""
        tracker = UsageTracker(log_dir=tmp_path)

        with patch.dict(os.environ, {"SKILL_SCORE_ALPHA": "not_a_number"}):
            engine = ScoringEngine(tracker=tracker)
        assert engine._alpha == 0.4  # 回退默认值


class TestRankAll:
    """排名测试."""

    def test_rank_sorts_descending(self, tmp_path: Path) -> None:
        """rank_all 应按总分降序排列."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skill_high = _make_skill("codex:high", importance=10)
        skill_low = _make_skill("codex:low", importance=0)

        _add_usage(tracker, skill_high.id, count=10, days_ago=0.0)
        _add_usage(tracker, skill_low.id, count=1, days_ago=60.0)

        results = engine.rank_all([skill_low, skill_high])
        assert len(results) == 2
        assert results[0].skill_id == "codex:high"
        assert results[1].skill_id == "codex:low"

    def test_rank_with_limit(self, tmp_path: Path) -> None:
        """limit 参数限制返回数量."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        skills = [_make_skill(f"codex:s{i}", importance=i) for i in range(5)]
        for s in skills:
            _add_usage(tracker, s.id, count=1, days_ago=0.0)

        results = engine.rank_all(skills, limit=3)
        assert len(results) == 3

    def test_rank_empty_list(self, tmp_path: Path) -> None:
        """空列表返回空列表."""
        tracker = UsageTracker(log_dir=tmp_path)
        engine = ScoringEngine(tracker=tracker)

        results = engine.rank_all([])
        assert results == []


class TestSingleton:
    """单例测试."""

    def test_get_scoring_engine_returns_same_instance(self) -> None:
        from skill_manager.usage.scorer import get_scoring_engine

        e1 = get_scoring_engine()
        e2 = get_scoring_engine()
        assert e1 is e2
