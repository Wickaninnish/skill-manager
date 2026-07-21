"""SimilarityDetector — 三阶段相似度检测流水线.

编排 Stage 1(TF-IDF) → Stage 2(语义) → Stage 3(行为等价)，
生成相似度报告和合并建议。

设计原则：
- 模块级单例（get_similarity_detector）
- 线程安全（threading.Lock）
- 零修改已有模块
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.behavioral import BehavioralEquivalence
from skill_manager.similarity.models import (
    MergeSuggestion,
    SimilarityReport,
    SkillPair,
)
from skill_manager.similarity.semantic import BackendMode, SemanticSimilarity
from skill_manager.similarity.tfidf import TfidfIndex

logger = logging.getLogger(__name__)

# 综合得分权重
_W_TFIDF = float(os.environ.get("SKILL_SIM_W_TFIDF", "0.35"))
_W_SEMANTIC = float(os.environ.get("SKILL_SIM_W_SEMANTIC", "0.40"))
_W_BEHAVIORAL = float(os.environ.get("SKILL_SIM_W_BEHAVIORAL", "0.25"))

# 重叠分类阈值
_THRESHOLD_FULL = 0.9
_THRESHOLD_PARTIAL = 0.7
_THRESHOLD_COMPLEMENTARY = 0.5

# TF-IDF 粗筛阈值
_TFIDF_THRESHOLD = float(os.environ.get("SKILL_SIM_TFIDF_THRESHOLD", "0.3"))

# LLM 终裁灰色地带阈值
_THRESHOLD_GRAY_LOW = float(os.environ.get("SKILL_SIM_GRAY_LOW", "0.65"))
_THRESHOLD_GRAY_HIGH = float(os.environ.get("SKILL_SIM_GRAY_HIGH", "0.75"))
_LLM_BATCH_SIZE = 10


class SimilarityDetector:
    """三阶段相似度检测流水线.

    使用方式:
        detector = SimilarityDetector(registry)
        report = detector.scan_all()          # 全量扫描
        report = detector.find_similar("id")  # 单技能查询
        suggestions = detector.detect_duplicates()  # 查重
    """

    def __init__(
        self,
        registry: Optional[object] = None,
        scorer: Optional[object] = None,
        backend: BackendMode = "auto",
        enable_llm: bool = False,
    ) -> None:
        """初始化检测器.

        Args:
            registry: SkillRegistry 实例（默认全局单例）
            scorer: ScoringEngine 实例（可选，用于合并排序）
            backend: 语义后端 ("auto" / "native" / "sbert")
            enable_llm: 是否启用 LLM 终裁层（默认 False，需 httpx + API key）
        """
        if registry is None:
            from skill_manager.skill.registry import get_skill_registry

            registry = get_skill_registry()

        self._registry = registry
        self._scorer = scorer
        self._semantic = SemanticSimilarity(backend=backend)
        self._behavioral = BehavioralEquivalence()
        self._lock = threading.Lock()

        # LLM 终裁层（可选）
        self._llm_adjudicator: Optional[object] = None
        if enable_llm or os.environ.get("SKILL_LLM_ADJUDICATION_ENABLED", "").lower() == "true":
            try:
                from skill_manager.similarity.llm_adjudicator import LlmAdjudicator
                self._llm_adjudicator = LlmAdjudicator()
                if self._llm_adjudicator.available:
                    logger.info("LLM arbiter enabled for gray-zone adjudication")
                else:
                    logger.info("LLM arbiter loaded but not available (no API key)")
            except ImportError:
                logger.info(
                    "LLM arbiter not available (httpx not installed). "
                    "Install with: pip install httpx"
                )

    # ---- 公开 API ----

    def find_similar(
        self,
        skill_id: str,
        threshold: float = 0.5,
        top_n: int = 20,
    ) -> SimilarityReport:
        """查找与指定技能相似的其他技能.

        Args:
            skill_id: 查询技能 ID
            threshold: 最终得分阈值
            top_n: 最多返回数量

        Returns:
            SimilarityReport
        """
        skills = self._registry.list_all()
        query_skill = self._registry.get_by_id(skill_id)
        if query_skill is None:
            return SimilarityReport(total_skills=len(skills))

        # Stage 1: TF-IDF 候选查找
        tfidf = TfidfIndex(skills)
        candidates = tfidf.find_candidates(skill_id, threshold=_TFIDF_THRESHOLD)

        # Stage 2: 语义精排
        pairs: list[SkillPair] = []
        for cand_id, tfidf_score in candidates:
            cand_skill = self._registry.get_by_id(cand_id)
            if cand_skill is None:
                continue

            semantic_score = self._semantic.compute(query_skill, cand_skill)

            # Stage 3: 行为等价
            behavioral_score = self._behavioral.compute(query_skill, cand_skill)

            # 综合得分
            final_score = self._compute_final_score(
                tfidf_score, semantic_score, behavioral_score
            )

            if final_score >= threshold:
                overlap_type = self._classify_overlap(final_score)
                pairs.append(SkillPair(
                    skill_a_id=query_skill.id,
                    skill_b_id=cand_skill.id,
                    skill_a_name=query_skill.name,
                    skill_b_name=cand_skill.name,
                    tfidf_score=tfidf_score,
                    semantic_score=semantic_score,
                    behavioral_score=behavioral_score,
                    final_score=final_score,
                    overlap_type=overlap_type,
                ))

        # 排序 + 截断
        pairs.sort(key=lambda p: p.final_score, reverse=True)
        pairs = pairs[:top_n]

        return SimilarityReport(
            pairs=pairs,
            total_skills=len(skills),
            total_pairs_compared=len(candidates),
        )

    def scan_all(
        self,
        threshold: float = 0.5,
        top_n: int = 50,
    ) -> SimilarityReport:
        """全量扫描所有技能，检测相似对.

        Args:
            threshold: 最终得分阈值
            top_n: 最多返回数量

        Returns:
            SimilarityReport
        """
        skills = self._registry.list_all()
        if len(skills) < 2:
            return SimilarityReport(total_skills=len(skills))

        # Stage 1: 全量 pairwise
        tfidf = TfidfIndex(skills)
        tfidf_pairs = tfidf.build_pairs(threshold=_TFIDF_THRESHOLD)

        # Stage 2 & 3: 对候选对精排
        pairs: list[SkillPair] = []
        for id_a, id_b, tfidf_score in tfidf_pairs:
            skill_a = self._registry.get_by_id(id_a)
            skill_b = self._registry.get_by_id(id_b)
            if skill_a is None or skill_b is None:
                continue

            semantic_score = self._semantic.compute(skill_a, skill_b)
            behavioral_score = self._behavioral.compute(skill_a, skill_b)

            final_score = self._compute_final_score(
                tfidf_score, semantic_score, behavioral_score
            )

            if final_score >= threshold:
                overlap_type = self._classify_overlap(final_score)
                pairs.append(SkillPair(
                    skill_a_id=id_a,
                    skill_b_id=id_b,
                    skill_a_name=skill_a.name,
                    skill_b_name=skill_b.name,
                    tfidf_score=tfidf_score,
                    semantic_score=semantic_score,
                    behavioral_score=behavioral_score,
                    final_score=final_score,
                    overlap_type=overlap_type,
                ))

        pairs.sort(key=lambda p: p.final_score, reverse=True)
        pairs = pairs[:top_n]

        # Stage 4 (P4): LLM 终裁灰色地带
        self._adjudicate_gray_pairs(pairs)

        # 生成合并建议
        suggestions = self._generate_suggestions(pairs)

        return SimilarityReport(
            pairs=pairs,
            total_skills=len(skills),
            total_pairs_compared=len(tfidf_pairs),
            suggestions=suggestions,
        )

    def detect_duplicates(self) -> list[MergeSuggestion]:
        """检测完全重叠的技能对（final_score > 0.9）.

        Returns:
            合并建议列表
        """
        report = self.scan_all(threshold=_THRESHOLD_FULL, top_n=50)
        return report.suggestions

    @property
    def backend(self) -> str:
        """返回当前语义后端."""
        return self._semantic.backend

    # ---- 内部方法 ----

    @staticmethod
    def _compute_final_score(
        tfidf: float,
        semantic: float,
        behavioral: float,
    ) -> float:
        """计算加权综合得分."""
        return (
            _W_TFIDF * tfidf
            + _W_SEMANTIC * semantic
            + _W_BEHAVIORAL * behavioral
        )

    @staticmethod
    def _classify_overlap(final_score: float) -> str:
        """根据最终得分分类重叠类型."""
        if final_score > _THRESHOLD_FULL:
            return "full"
        if final_score > _THRESHOLD_PARTIAL:
            return "partial"
        if final_score > _THRESHOLD_COMPLEMENTARY:
            return "complementary"
        return "none"

    def _adjudicate_gray_pairs(self, pairs: list[SkillPair]) -> None:
        """对灰色地带技能对进行 LLM 终裁，原地修改 overlap_type.

        仅处理 final_score ∈ [0.65, 0.75] 的边界对。
        LLM 不可用时静默跳过。
        """
        if self._llm_adjudicator is None:
            return

        gray_indices = [
            i for i, p in enumerate(pairs)
            if _THRESHOLD_GRAY_LOW <= p.final_score <= _THRESHOLD_GRAY_HIGH
        ]
        if not gray_indices:
            return

        # 构建 (CanonicalSkill, CanonicalSkill) 列表
        skill_pairs: list[tuple[object, object]] = []
        valid_indices: list[int] = []
        for i in gray_indices:
            pair = pairs[i]
            a = self._registry.get_by_id(pair.skill_a_id)
            b = self._registry.get_by_id(pair.skill_b_id)
            if a is not None and b is not None:
                skill_pairs.append((a, b))
                valid_indices.append(i)

        if not skill_pairs:
            return

        # 分批调用 LLM
        for batch_start in range(0, len(skill_pairs), _LLM_BATCH_SIZE):
            batch_end = batch_start + _LLM_BATCH_SIZE
            batch = skill_pairs[batch_start:batch_end]

            try:
                results = self._llm_adjudicator.adjudicate_batch(batch)
            except Exception:
                logger.warning("LLM adjudication batch failed, skipping")
                continue

            for j, result in enumerate(results):
                pair_idx = valid_indices[batch_start + j]
                pair = pairs[pair_idx]
                verdict = str(result.get("verdict", "uncertain"))
                confidence = float(result.get("confidence", 0.0))

                pair.llm_adjudicated = True
                pair.llm_verdict = verdict
                pair.llm_confidence = confidence

                if verdict == "duplicate":
                    pair.overlap_type = "full"
                    pair.final_score = max(pair.final_score, 0.91)
                elif verdict == "related":
                    pass  # 保持原判
                elif verdict == "distinct":
                    pair.overlap_type = "none"

        logger.info(
            "LLM adjudicated %d gray-zone pairs (of %d total)",
            len(skill_pairs), len(pairs),
        )

    def _generate_suggestions(
        self, pairs: list[SkillPair]
    ) -> list[MergeSuggestion]:
        """生成合并建议.

        仅对 full/partial 重叠生成建议。
        """
        suggestions: list[MergeSuggestion] = []

        scoring = None
        if self._scorer is not None:
            scoring = self._scorer

        for pair in pairs:
            if pair.overlap_type == "full":
                # 完全重叠 → 保留高分版本
                keep_id, deprecate_id = pair.skill_a_id, pair.skill_b_id
                reason = "两者功能完全相同"
                if scoring is not None:
                    try:
                        skill_a = self._registry.get_by_id(pair.skill_a_id)
                        skill_b = self._registry.get_by_id(pair.skill_b_id)
                        if skill_a and skill_b:
                            score_a = scoring.compute_score(skill_a).total_score
                            score_b = scoring.compute_score(skill_b).total_score
                            if score_a < score_b:
                                keep_id, deprecate_id = pair.skill_b_id, pair.skill_a_id
                            reason += (
                                f"（{pair.skill_a_name}: {score_a:.1f} vs "
                                f"{pair.skill_b_name}: {score_b:.1f}）"
                            )
                    except Exception:
                        pass

                suggestions.append(MergeSuggestion(
                    pair=pair,
                    strategy="keep_high_performer",
                    recommended_action=(
                        f"建议保留 [bold]{keep_id}[/bold]，"
                        f"淘汰 [bold]{deprecate_id}[/bold]。{reason}"
                    ),
                    keep_skill_id=keep_id,
                    deprecate_skill_id=deprecate_id,
                ))

            elif pair.overlap_type == "partial":
                # 部分重叠 → 子技能特殊化
                suggestions.append(MergeSuggestion(
                    pair=pair,
                    strategy="specialize",
                    recommended_action=(
                        f"部分重叠: [bold]{pair.skill_a_id}[/bold] 与 "
                        f"[bold]{pair.skill_b_id}[/bold]。"
                        f"建议将其中一个作为另一个的特殊化变体，"
                        f"通过参数化触发条件区分。"
                    ),
                ))

            elif pair.overlap_type == "complementary":
                # 互补 → 建议组合
                suggestions.append(MergeSuggestion(
                    pair=pair,
                    strategy="composite",
                    recommended_action=(
                        f"互补功能: [bold]{pair.skill_a_id}[/bold] 与 "
                        f"[bold]{pair.skill_b_id}[/bold]。"
                        f"建议创建组合技能协同完成更大任务，"
                        f"同时保留原技能作为 fallback。"
                    ),
                ))

        return suggestions


# ============================================================
# 模块级单例
# ============================================================

_detector_instance: Optional[SimilarityDetector] = None
_detector_lock = threading.Lock()


def get_similarity_detector(
    registry: Optional[object] = None,
    scorer: Optional[object] = None,
    backend: BackendMode = "auto",
) -> SimilarityDetector:
    """获取全局 SimilarityDetector 单例.

    Args:
        registry: SkillRegistry 实例（仅在首次创建时使用）
        scorer: ScoringEngine 实例（仅在首次创建时使用）
        backend: 语义后端

    Returns:
        全局唯一的 SimilarityDetector 实例
    """
    global _detector_instance
    if _detector_instance is None:
        with _detector_lock:
            if _detector_instance is None:
                _detector_instance = SimilarityDetector(
                    registry=registry,
                    scorer=scorer,
                    backend=backend,
                )
    return _detector_instance
