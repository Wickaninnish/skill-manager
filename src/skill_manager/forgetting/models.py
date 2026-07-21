"""Phase 6 数据模型：压缩层、遗忘决策、审计记录.

定义 ForgettingEngine 和 CLI 之间的数据契约。
"""

from __future__ import annotations

from enum import Enum
from typing import TypedDict

from pydantic import BaseModel, Field


class CompressionLayer(str, Enum):
    """压缩层级."""

    FULL = "full"        # Layer 0: 完整原始技能
    COMPACT = "compact"  # Layer 1: 粗体关键指令（~30天）
    SUMMARY = "summary"  # Layer 2: 高亮约束信息（~60天）
    MVSR = "mvsr"        # Layer 3: 最小可行表示（~90天）


class ForgettingDecision(BaseModel):
    """遗忘决策结果."""

    skill_id: str = Field(..., description="技能 ID")
    skill_name: str = Field("", description="技能名称")
    current_score: float = Field(0.0, description="当前评分 (0-100)")
    usage_count: int = Field(0, description="使用次数")
    days_since_last: float | None = Field(None, description="距最近使用天数")
    importance: int = Field(5, ge=0, le=10, description="手动重要性")
    current_layer: CompressionLayer = Field(
        CompressionLayer.FULL, description="当前压缩层级"
    )
    recommended_layer: CompressionLayer = Field(
        CompressionLayer.FULL, description="建议压缩层级"
    )
    should_compress: bool = Field(
        False, description="是否需要压缩"
    )
    reason: str = Field("", description="决策理由")
    cooldown_active: bool = Field(
        False, description="是否处于冷却期"
    )


class ForgettingRecord(TypedDict, total=False):
    """遗忘审计记录（JSONL schema）."""

    skill_id: str
    timestamp: str  # ISO 8601
    action: str  # "compress" | "restore"
    from_layer: str
    to_layer: str
    score_before: float
    backup_version: int
    reason: str


class ForgettingReport(BaseModel):
    """遗忘扫描报告."""

    total_skills: int = Field(0, description="扫描的技能总数")
    candidates: list[ForgettingDecision] = Field(
        default_factory=list, description="候选压缩决策"
    )
    executed: int = Field(0, description="已执行数量")
    skipped_cooldown: int = Field(0, description="因冷却期跳过数量")
    skipped_protected: int = Field(0, description="因 importance=10 保护跳过数量")
