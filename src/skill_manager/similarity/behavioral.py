"""Stage 3: 行为等价性验证.

基于技能的结构化字段比较功能重叠程度：
- triggers Jaccard overlap（触发条件重叠）
- examples input 重叠（示例请求重叠）
- resources 交集/并集（依赖资源重叠）

不依赖实际测试用例执行。
"""

from __future__ import annotations

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.text_processor import jaccard_similarity

# 子组件权重
_W_TRIGGERS = 0.35
_W_EXAMPLES = 0.35
_W_RESOURCES = 0.30


class BehavioralEquivalence:
    """行为等价性检测器.

    比较两个技能的触发条件、示例和资源来确定功能重叠程度。
    不执行实际测试用例，仅基于结构化字段的静态分析。
    """

    def compute(self, skill_a: CanonicalSkill, skill_b: CanonicalSkill) -> float:
        """计算行为等价得分.

        综合 triggers、examples、resources 三个维度的重叠度。

        Args:
            skill_a: 技能 A
            skill_b: 技能 B

        Returns:
            行为等价得分 [0, 1]
        """
        trigger_score = self._trigger_overlap(skill_a, skill_b)
        example_score = self._example_overlap(skill_a, skill_b)
        resource_score = self._resource_overlap(skill_a, skill_b)

        score = (
            _W_TRIGGERS * trigger_score
            + _W_EXAMPLES * example_score
            + _W_RESOURCES * resource_score
        )

        return min(1.0, max(0.0, score))

    # ---- 内部方法 ----

    @staticmethod
    def _trigger_overlap(skill_a: CanonicalSkill, skill_b: CanonicalSkill) -> float:
        """触发器 Jaccard 重叠.

        将 triggers 列表转为小写集合后计算 Jaccard。
        """
        set_a = {t.lower().strip() for t in skill_a.triggers if t.strip()}
        set_b = {t.lower().strip() for t in skill_b.triggers if t.strip()}
        return jaccard_similarity(set_a, set_b)

    @staticmethod
    def _example_overlap(skill_a: CanonicalSkill, skill_b: CanonicalSkill) -> float:
        """示例输入重叠.

        比较两个技能 example 的 input 字段文本的 Jaccard 相似度。
        """
        inputs_a = {e.input.lower().strip() for e in skill_a.examples if e.input.strip()}
        inputs_b = {e.input.lower().strip() for e in skill_b.examples if e.input.strip()}

        if not inputs_a and not inputs_b:
            return 0.5  # 双方都无示例 → 中性

        return jaccard_similarity(inputs_a, inputs_b)

    @staticmethod
    def _resource_overlap(skill_a: CanonicalSkill, skill_b: CanonicalSkill) -> float:
        """资源交集/并集比.

        计算 resources 列表的重叠程度。
        """
        set_a = {r.lower().strip() for r in skill_a.resources if r.strip()}
        set_b = {r.lower().strip() for r in skill_b.resources if r.strip()}

        if not set_a and not set_b:
            return 0.5  # 双方都无资源 → 中性

        return jaccard_similarity(set_a, set_b)
