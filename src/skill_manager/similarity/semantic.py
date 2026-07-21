"""Stage 2: 语义相似度精排.

提供双后端策略：
- native: 纯 Python 加权字段短语 Jaccard（零依赖）
- sbert: SBERT 语义嵌入（需安装 sentence-transformers）

默认 "auto" 模式：优先尝试 sbert，失败时静默回退到 native。
"""

from __future__ import annotations

import logging
from typing import Literal, Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity._sbert_backend import SbertBackend
from skill_manager.similarity.text_processor import (
    extract_key_phrases,
    extract_skill_text,
    jaccard_similarity,
)

logger = logging.getLogger(__name__)

BackendMode = Literal["auto", "native", "sbert"]

# 字段权重（native 模式）
_W_NAME = 0.4
_W_DESC = 0.3
_W_INSTR = 0.3


class SemanticSimilarity:
    """语义相似度计算（双后端）.

    auto 模式：
    1. 尝试 import sentence_transformers → sbert
    2. 失败 → 静默回退 native + info log
    """

    def __init__(
        self,
        backend: BackendMode = "auto",
        sbert_model: str = "all-MiniLM-L6-v2",
    ) -> None:
        """初始化语义相似度引擎.

        Args:
            backend: 后端选择 ("auto" / "native" / "sbert")
            sbert_model: SBERT 模型名（仅 sbert 后端使用）
        """
        self._backend_mode = backend
        self._sbert: Optional[SbertBackend] = None
        self._resolved: BackendMode = "native"

        if backend in ("auto", "sbert"):
            try:
                self._sbert = SbertBackend(model_name=sbert_model)
                self._resolved = "sbert"
                logger.info("Semantic backend: sbert (%s)", sbert_model)
            except ImportError:
                if backend == "sbert":
                    raise ImportError(
                        "SBERT 后端需要安装 sentence-transformers。\n"
                        "运行: pip install skill-manager[sbert]"
                    )
                logger.info(
                    "SBERT not available, falling back to native backend. "
                    "Install with: pip install skill-manager[sbert]"
                )
                self._resolved = "native"
        else:
            self._resolved = "native"
            logger.info("Semantic backend: native")

    # ---- 公开 API ----

    @property
    def backend(self) -> str:
        """返回当前使用的后端名称."""
        return self._resolved

    def compute(self, skill_a: CanonicalSkill, skill_b: CanonicalSkill) -> float:
        """计算两个技能的语义相似度.

        Args:
            skill_a: 技能 A
            skill_b: 技能 B

        Returns:
            语义相似度 [0, 1]
        """
        if self._resolved == "sbert" and self._sbert is not None:
            return self._compute_sbert(skill_a, skill_b)
        return self._compute_native(skill_a, skill_b)

    def batch_compute(
        self,
        pairs: list[tuple[CanonicalSkill, CanonicalSkill]],
    ) -> list[float]:
        """批量计算语义相似度.

        native 模式逐对计算，sbert 模式批量 encode 后计算。

        Args:
            pairs: [(skill_a, skill_b), ...] 列表

        Returns:
            [similarity, ...] 列表
        """
        if self._resolved == "sbert" and self._sbert is not None:
            return self._batch_compute_sbert(pairs)
        return [self._compute_native(a, b) for a, b in pairs]

    # ---- 内部方法 ----

    def _compute_native(
        self, skill_a: CanonicalSkill, skill_b: CanonicalSkill
    ) -> float:
        """纯 Python 加权字段短语 Jaccard.

        分字段计算关键短语 Jaccard，加权求和：
        - name × 0.4
        - description × 0.3
        - instructions[:500] × 0.3
        """
        name_a = extract_key_phrases(skill_a.name)
        name_b = extract_key_phrases(skill_b.name)
        desc_a = extract_key_phrases(skill_a.description)
        desc_b = extract_key_phrases(skill_b.description)
        instr_a = extract_key_phrases(skill_a.instructions[:500])
        instr_b = extract_key_phrases(skill_b.instructions[:500])

        score = (
            _W_NAME * jaccard_similarity(name_a, name_b)
            + _W_DESC * jaccard_similarity(desc_a, desc_b)
            + _W_INSTR * jaccard_similarity(instr_a, instr_b)
        )

        return min(1.0, max(0.0, score))

    def _compute_sbert(
        self, skill_a: CanonicalSkill, skill_b: CanonicalSkill
    ) -> float:
        """SBERT 余弦相似度（委托 SbertBackend）."""
        assert self._sbert is not None
        return self._sbert.similarity(skill_a, skill_b)

    def _batch_compute_sbert(
        self,
        pairs: list[tuple[CanonicalSkill, CanonicalSkill]],
    ) -> list[float]:
        """SBERT 批量计算（收集所有技能 → 一次 encode → pairwise cosine）."""
        assert self._sbert is not None

        # 收集所有唯一技能
        skill_ids: set[str] = set()
        skills: list[CanonicalSkill] = []
        for a, b in pairs:
            if a.id not in skill_ids:
                skill_ids.add(a.id)
                skills.append(a)
            if b.id not in skill_ids:
                skill_ids.add(b.id)
                skills.append(b)

        # 批量 encode
        self._sbert.encode_skills(skills)

        # pairwise 计算
        results: list[float] = []
        for a, b in pairs:
            results.append(self._sbert.similarity(a, b))

        return results
