"""Phase 4 数据模型：相似度检测结果与合并建议.

定义 SimilarityDetector 和 CLI 之间的数据契约。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TypedDict

from pydantic import BaseModel, Field


class SkillPair(BaseModel):
    """一对技能及其多阶段相似度得分."""

    skill_a_id: str = Field(..., description="技能 A 的 ID")
    skill_b_id: str = Field(..., description="技能 B 的 ID")
    skill_a_name: str = Field("", description="技能 A 的名称（展示用）")
    skill_b_name: str = Field("", description="技能 B 的名称（展示用）")
    tfidf_score: float = Field(0.0, ge=0.0, le=1.0, description="Stage 1 TF-IDF 余弦相似度")
    semantic_score: float | None = Field(
        None, ge=0.0, le=1.0, description="Stage 2 语义相似度（None=被 Stage1 过滤）"
    )
    behavioral_score: float | None = Field(
        None, ge=0.0, le=1.0, description="Stage 3 行为等价得分"
    )
    final_score: float = Field(
        0.0, ge=0.0, le=1.0, description="加权综合得分（0-1）"
    )
    overlap_type: str = Field(
        "none",
        description="重叠类型: none / complementary / partial / full",
    )
    llm_adjudicated: bool = Field(
        False, description="是否经过 LLM 终裁"
    )
    llm_verdict: str = Field(
        "", description="LLM 终裁结果: duplicate / related / distinct / uncertain"
    )
    llm_confidence: float = Field(
        0.0, ge=0.0, le=1.0, description="LLM 判决置信度"
    )


class MergeSuggestion(BaseModel):
    """合并建议."""

    pair: SkillPair = Field(..., description="触发建议的技能对")
    strategy: str = Field(
        ...,
        description="策略: keep_high_performer / specialize / composite",
    )
    recommended_action: str = Field(
        "", description="人类可读的中文建议"
    )
    keep_skill_id: str | None = Field(None, description="建议保留的技能 ID")
    deprecate_skill_id: str | None = Field(None, description="建议淘汰的技能 ID")


class SimilarityReport(BaseModel):
    """相似度检测报告."""

    pairs: list[SkillPair] = Field(default_factory=list, description="相似技能对列表")
    total_skills: int = Field(0, description="参与比较的技能总数")
    total_pairs_compared: int = Field(0, description="实际比较的技能对数")
    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
        description="报告生成时间 ISO 8601",
    )
    suggestions: list[MergeSuggestion] = Field(
        default_factory=list, description="合并建议列表"
    )


class CachedEmbedding(TypedDict, total=False):
    """SBERT embedding 缓存条目."""

    content_hash: str  # sha256 内容哈希
    embedding: list[float]  # 384-dim 向量
    updated_at: str  # ISO 8601 更新时间


class LlmCacheEntry(TypedDict, total=False):
    """LLM 终裁缓存条目."""

    content_hash: str  # pair_content_hash(a, b)
    verdict: str  # duplicate / related / distinct / uncertain
    confidence: float  # 0.0-1.0
    reason: str  # LLM 给出的简短理由
    skill_a_id: str
    skill_b_id: str
    adjudicated_at: str  # ISO 8601
