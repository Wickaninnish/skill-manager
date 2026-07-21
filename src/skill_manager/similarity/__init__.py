"""Phase 4: 技能相似度检测模块.

提供三阶段相似度检测流水线：
- Stage 1: TF-IDF 词汇级粗筛
- Stage 2: 语义相似度精排（native + 可选 SBERT）
- Stage 3: 行为等价性验证

零新增硬依赖。SBERT 通过 pip install skill-manager[sbert] 可选安装。
"""

from __future__ import annotations

from skill_manager.similarity.models import (
    MergeSuggestion,
    SimilarityReport,
    SkillPair,
)
from skill_manager.similarity.detector import (
    SimilarityDetector,
    get_similarity_detector,
)

__all__ = [
    "SkillPair",
    "MergeSuggestion",
    "SimilarityReport",
    "SimilarityDetector",
    "get_similarity_detector",
]
