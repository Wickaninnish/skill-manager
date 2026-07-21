"""Stage 1: TF-IDF 词汇级粗筛.

纯 Python 实现（stdlib only），零外部依赖。
对全量技能做 O(N²) pairwise 余弦相似度比较，
过滤出相似度 > threshold 的候选对。

设计原则：
- dict[str, dict[str, float]] 作为稀疏向量存储
- 字符级 n-gram 分词（中英文通用）
- 一次构建索引，多次查询/比较
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.text_processor import extract_skill_text, tokenize

logger = __import__("logging").getLogger(__name__)


class TfidfIndex:
    """内存 TF-IDF 索引.

    存储每个技能的 {term: tfidf_weight} 稀疏向量，
    支持单对比较和全量候选查找。
    """

    def __init__(self, skills: list[CanonicalSkill]) -> None:
        """初始化 TF-IDF 索引.

        Args:
            skills: CanonicalSkill 列表
        """
        self._skills = skills
        self._skill_ids: list[str] = [s.id for s in skills]
        # {skill_id → {term: tfidf_weight}}
        self._vectors: dict[str, dict[str, float]] = {}
        # {term → document_frequency}
        self._df: dict[str, int] = {}
        self._N = len(skills)  # 文档总数
        self._built = False

    # ---- 公开 API ----

    def ensure_built(self) -> None:
        """确保索引已构建（惰性）. """
        if not self._built:
            self._build_index()

    def compute_similarity(self, skill_id_a: str, skill_id_b: str) -> float:
        """计算两个技能的 TF-IDF 余弦相似度.

        Args:
            skill_id_a: 技能 A 的 ID
            skill_id_b: 技能 B 的 ID

        Returns:
            余弦相似度 [0, 1]
        """
        self.ensure_built()

        vec_a = self._vectors.get(skill_id_a, {})
        vec_b = self._vectors.get(skill_id_b, {})

        if not vec_a or not vec_b:
            return 0.0

        # 点积
        dot = 0.0
        for term, weight_a in vec_a.items():
            weight_b = vec_b.get(term, 0.0)
            dot += weight_a * weight_b

        # 模长
        norm_a = math.sqrt(sum(w ** 2 for w in vec_a.values()))
        norm_b = math.sqrt(sum(w ** 2 for w in vec_b.values()))

        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0

        return dot / (norm_a * norm_b)

    def find_candidates(
        self,
        query_id: str,
        threshold: float = 0.3,
    ) -> list[tuple[str, float]]:
        """查找与 query 相似度 > threshold 的所有技能.

        Args:
            query_id: 查询技能 ID
            threshold: 最低相似度阈值（默认 0.3）

        Returns:
            [(skill_id, similarity), ...] 按相似度降序
        """
        self.ensure_built()

        results: list[tuple[str, float]] = []
        for skill_id in self._skill_ids:
            if skill_id == query_id:
                continue
            sim = self.compute_similarity(query_id, skill_id)
            if sim > threshold:
                results.append((skill_id, sim))

        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def build_pairs(
        self,
        threshold: float = 0.3,
    ) -> list[tuple[str, str, float]]:
        """全量 pairwise 比较，返回所有相似度 > threshold 的对.

        Args:
            threshold: 最低相似度阈值

        Returns:
            [(skill_id_a, skill_id_b, similarity), ...] 列表
        """
        self.ensure_built()

        pairs: list[tuple[str, str, float]] = []
        for i in range(len(self._skill_ids)):
            for j in range(i + 1, len(self._skill_ids)):
                sim = self.compute_similarity(
                    self._skill_ids[i], self._skill_ids[j]
                )
                if sim > threshold:
                    pairs.append((self._skill_ids[i], self._skill_ids[j], sim))

        pairs.sort(key=lambda x: x[2], reverse=True)
        return pairs

    @property
    def skill_count(self) -> int:
        """返回索引中的技能数量."""
        return self._N

    # ---- 内部方法 ----

    def _build_index(self) -> None:
        """构建 TF-IDF 索引.

        对每个技能文本做 n-gram tokenization，
        计算 TF-IDF 权重并存储为稀疏向量。
        """
        if self._N == 0:
            self._built = True
            return

        # 第一趟：统计文档频率（DF）
        doc_terms: list[Counter[str]] = []
        for skill in self._skills:
            text = extract_skill_text(skill)
            # n-gram = 2-4，覆盖中英文短语
            tokens: list[str] = []
            for ng in (2, 3, 4):
                tokens.extend(tokenize(text, n=ng))
            counter = Counter(tokens)
            doc_terms.append(counter)

            for term in counter:
                self._df[term] = self._df.get(term, 0) + 1

        # 第二趟：计算 TF-IDF 向量
        for idx, skill in enumerate(self._skills):
            counter = doc_terms[idx]
            total_terms = sum(counter.values()) or 1
            vector: dict[str, float] = {}

            for term, count in counter.items():
                tf = count / total_terms
                df = self._df.get(term, 1)
                idf = math.log(self._N / (1 + df))
                vector[term] = tf * idf

            self._vectors[skill.id] = vector

        self._built = True
        logger.info(
            "TF-IDF index built: %d skills, %d unique terms",
            self._N,
            len(self._df),
        )
