"""Phase 2 数据模型：使用记录、聚合摘要、评分明细.

定义 UsageTracker 和 ScoringEngine 的核心数据契约。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypedDict

from pydantic import BaseModel, Field


class UsageEntry(TypedDict, total=False):
    """单条技能使用日志的 schema.

    每行为一个 JSON 对象（JSON Lines 格式），追加写入 usage_log.jsonl。
    """

    skill_id: str
    timestamp: str  # ISO 8601 格式，如 "2026-07-10T14:30:00"
    success: bool
    feedback_type: str  # "unknown" | "rephrase" | "make_aware" | "correction" | "clarification"


@dataclass
class UsageAggregate:
    """单技能的聚合使用摘要（内存缓存）.

    由 UsageTracker._scan_log() 一次性构建，避免每次评分重复扫描文件。
    """

    skill_id: str
    total_count: int = 0
    success_count: int = 0
    first_used_at: float = 0.0  # epoch timestamp
    last_used_at: float = 0.0  # epoch timestamp
    intervals: list[float] = field(default_factory=list)  # usage intervals in seconds


class ScoreBreakdown(BaseModel):
    """技能评分明细.

    由 ScoringEngine.compute_score() 返回，CLI score/rank 命令的数据源。
    所有分数字段归一化到 0-100 范围。
    """

    skill_id: str = Field(..., description="技能 ID（如 'codex:vercel-deploy'）")
    skill_name: str = Field("", description="技能名称（便于 CLI 展示）")
    freq_score: float = Field(0.0, ge=0.0, le=100.0, description="频率分（0-100）")
    recency_score: float = Field(0.0, ge=0.0, le=100.0, description="时间衰减分（0-100）")
    importance_score: float = Field(0.0, ge=0.0, le=100.0, description="重要性分（0-100）")
    total_score: float = Field(0.0, ge=0.0, le=100.0, description="综合总分（0-100）")
    usage_count: int = Field(0, ge=0, description="总使用次数")
    last_used_days: float | None = Field(None, description="距最近一次使用的天数（None 表示从未使用）")
    importance: int = Field(5, ge=0, le=10, description="手动重要性标记（0-10）")


# ============================================================
# Phase 3 数据模型：反馈聚合 + 进化队列
# ============================================================


@dataclass
class FeedbackAggregate:
    """单技能按反馈类型的计数聚合.

    由 FeedbackClassifier 扫描 JSONL 构建，
    提供 skill 级反馈分布的一站式视图。
    """

    skill_id: str
    correction_count: int = 0
    make_aware_count: int = 0
    rephrase_count: int = 0
    clarification_count: int = 0
    unknown_count: int = 0
    total_feedback: int = 0
    last_correction_at: float = 0.0  # 最近一次 correction 的 epoch timestamp


class EvolutionQueueItem(TypedDict, total=False):
    """优化队列条目的 schema.

    每行为一个 JSON 对象（JSON Lines 格式），
    追加写入 evolution_queue.jsonl。
    """

    skill_id: str
    correction_count: int  # 触发时的 correction 累计次数
    first_correction_at: str  # 首次 correction 的 ISO 8601 时间戳
    enqueued_at: str  # 入队时间 ISO 8601
    status: str  # "pending" | "completed"
