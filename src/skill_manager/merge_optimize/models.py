"""Phase 5 数据模型：合并结果、优化结果、版本记录.

定义 MergeEngine、SkillOptimizer、VersionManager 之间的数据契约。
"""

from __future__ import annotations

from typing import TypedDict

from pydantic import BaseModel, Field


class VersionRecord(TypedDict, total=False):
    """版本历史记录（JSONL schema）."""

    skill_id: str
    version_num: int
    snapshot_json: str  # CanonicalSkill.model_dump_json()
    created_at: str  # ISO 8601
    reason: str
    parent_version: int | None


class MergeResult(BaseModel):
    """单条合并建议的执行结果."""

    action: str = Field(
        ...,
        description="执行的动作: kept / deprecated / specialized / composite / noop",
    )
    deprecate_skill_id: str | None = Field(
        None, description="被废弃的技能 ID"
    )
    keep_skill_id: str | None = Field(
        None, description="保留的技能 ID"
    )
    new_skill_id: str | None = Field(
        None, description="新创建的技能 ID（specialize/composite时）"
    )
    version_changes: dict[str, int] = Field(
        default_factory=dict,
        description="{skill_id: new_version_num}",
    )
    message: str = Field("", description="人类可读的结果描述")
    success: bool = Field(True, description="是否执行成功")


class OptimizeResult(BaseModel):
    """单次优化的结果."""

    skill_id: str = Field(..., description="被优化的技能 ID")
    dimension: str = Field(
        "", description="优化的维度: triggers/instructions/description/examples"
    )
    before_version: int = Field(0, description="优化前版本号")
    after_version: int = Field(0, description="优化后版本号")
    changes_summary: str = Field("", description="变更摘要")
    accepted: bool = Field(False, description="优化是否被接受")
    message: str = Field("", description="人类可读的结果描述")


class ABTestPreview(BaseModel):
    """A/B 测试预览（不实际执行）."""

    skill_id: str = Field(..., description="技能 ID")
    dimension: str = Field(..., description="优化维度")
    original_text: str = Field("", description="原技能关键字段内容")
    optimized_text: str = Field("", description="优化后关键字段内容")
    diff_summary: str = Field("", description="差异摘要")


class ABGateResult(BaseModel):
    """A/B 门控评估结果."""

    skill_id: str = Field("", description="技能 ID")
    dimension: str = Field("", description="优化维度")
    passed: bool = Field(False, description="是否通过门控")
    win_rate: float = Field(0.0, description="优化版胜率")
    rounds: int = Field(0, description="评估轮数")
    optimized_wins: int = Field(0, description="优化版胜出轮数")
    original_wins: int = Field(0, description="原版胜出轮数")
    ties: int = Field(0, description="平局轮数")
    message: str = Field("", description="人类可读结果")
    cached: bool = Field(False, description="是否命中缓存")
