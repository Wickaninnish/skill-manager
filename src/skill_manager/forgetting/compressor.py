"""ProgressiveSummarizer — 渐进式技能压缩器.

基于段落评分算法，将技能 instructions 按4层渐进压缩：
- Layer 1 (COMPACT): 保留全部段落，top 40% 加粗体
- Layer 2 (SUMMARY): 保留 top 60% 段落，约束词处标 ⚠️
- Layer 3 (MVSR): 保留 top 3 段落 + triggers + 备份指针

设计原则：
- 纯文本规则，零外部 NLP 依赖
- 压缩前强制归档（调用方负责）
"""

from __future__ import annotations

import re
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.forgetting.models import CompressionLayer

# 约束词（信号强度高）
_CONSTRAINT_KW: set[str] = {
    "必须", "禁止", "不允许", "always", "never", "must",
    "required", "务必", "shall", "mandatory", "不可", "严禁",
    "don't", "do not", "should not", "required to",
}

# 动作词（信号强度中）
_ACTION_KW: set[str] = {
    "执行", "调用", "运行", "创建", "删除", "部署", "测试",
    "run", "call", "execute", "deploy", "test", "build",
    "create", "delete", "install", "configure", "setup",
}

# 触发词额外加分
_TRIGGER_BONUS = 3
_CONSTRAINT_BONUS = 2
_ACTION_BONUS = 2
_CODE_BLOCK_BONUS = 2
_LENGTH_BONUS = 1

# Layer 1: top 40% 粗体
_LAYER1_RATIO = 0.40
# Layer 2: top 60% 保留
_LAYER2_RATIO = 0.60
# Layer 3: top 3 段落
_LAYER3_TOP = 3
_LAYER3_MAX_CHARS = 500


class ProgressiveSummarizer:
    """渐进式摘要压缩器.

    使用方式:
        s = ProgressiveSummarizer()
        compressed = s.compress(skill, CompressionLayer.COMPACT)
        preview = s.preview(skill, CompressionLayer.MVSR)
    """

    # ---- 公开 API ----

    def compress(
        self,
        skill: CanonicalSkill,
        target_layer: CompressionLayer,
        backup_version: int | None = None,
    ) -> CanonicalSkill:
        """压缩技能到目标层级.

        Args:
            skill: 原始 CanonicalSkill
            target_layer: 目标压缩层级
            backup_version: VersionManager 归档版本号（MVSR 时使用）

        Returns:
            压缩后的 CanonicalSkill 副本
        """
        compressed = skill.model_copy(deep=True)

        if target_layer == CompressionLayer.FULL:
            # 恢复完整版 —— 从 metadata 中读取原始 instructions
            original = skill.metadata.get("_sm_forget_original_instructions")
            if original and isinstance(original, str):
                compressed.instructions = original
                compressed.metadata["_sm_forget_layer"] = "full"
            return compressed

        paragraphs = self._split_paragraphs(compressed.instructions)
        if not paragraphs:
            compressed.metadata["_sm_forget_layer"] = target_layer.value
            return compressed

        scored = self._score_paragraphs(paragraphs, compressed.triggers)

        if target_layer == CompressionLayer.COMPACT:
            compressed.instructions = self._apply_layer1(paragraphs, scored)
        elif target_layer == CompressionLayer.SUMMARY:
            compressed.instructions = self._apply_layer2(paragraphs, scored)
        elif target_layer == CompressionLayer.MVSR:
            compressed.instructions = self._apply_layer3(
                compressed, paragraphs, scored, backup_version
            )

        # 标记当前层级
        compressed.metadata["_sm_forget_layer"] = target_layer.value

        # 首次压缩时备份原始 instructions
        if "_sm_forget_original_instructions" not in compressed.metadata:
            compressed.metadata["_sm_forget_original_instructions"] = skill.instructions

        return compressed

    def preview(
        self, skill: CanonicalSkill, target_layer: CompressionLayer
    ) -> str:
        """生成压缩预览文本.

        Args:
            skill: 原始技能
            target_layer: 目标层级

        Returns:
            可读的预览文本
        """
        compressed = self.compress(skill, target_layer)
        orig_len = len(skill.instructions)
        comp_len = len(compressed.instructions)
        reduction = (
            f"{(1 - comp_len / max(orig_len, 1)) * 100:.0f}%"
            if orig_len > 0
            else "0%"
        )

        layer_names = {
            CompressionLayer.FULL: "完整",
            CompressionLayer.COMPACT: "紧凑 (粗体关键段)",
            CompressionLayer.SUMMARY: "摘要 (保留核心段)",
            CompressionLayer.MVSR: "最小可行 (MVSR)",
        }

        return (
            f"[{layer_names.get(target_layer, target_layer.value)}]\n"
            f"原始: {orig_len} 字符 → 压缩后: {comp_len} 字符 (减少 {reduction})\n"
            f"---\n{compressed.instructions[:500]}"
        )

    # ---- 内部方法 ----

    @staticmethod
    def _split_paragraphs(text: str) -> list[str]:
        """按空行分割为段落."""
        return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]

    def _score_paragraphs(
        self, paragraphs: list[str], triggers: list[str]
    ) -> list[tuple[int, float]]:
        """对段落评分，返回 [(index, score), ...] 按分降序."""
        trigger_lower = {t.lower() for t in triggers}
        scored: list[tuple[int, float]] = []

        for i, para in enumerate(paragraphs):
            score = 0.0
            lower = para.lower()

            # trigger 关键词
            for t in trigger_lower:
                if t in lower:
                    score += _TRIGGER_BONUS
                    break  # 每个段落只加一次 trigger 分

            # 约束词
            constraint_count = sum(1 for kw in _CONSTRAINT_KW if kw in lower)
            score += min(constraint_count * _CONSTRAINT_BONUS, 6)

            # 动作词
            action_count = sum(1 for kw in _ACTION_KW if kw in lower)
            score += min(action_count * _ACTION_BONUS, 4)

            # 代码块
            if "```" in para:
                score += _CODE_BLOCK_BONUS

            # 长度适中
            if 50 <= len(para) <= 500:
                score += _LENGTH_BONUS

            scored.append((i, score))

        # 按分数降序
        scored.sort(key=lambda x: -x[1])
        return scored

    def _apply_layer1(
        self, paragraphs: list[str], scored: list[tuple[int, float]]
    ) -> str:
        """Layer 1: 全部段落保留，top 40% 加 **粗体**."""
        top_count = max(1, int(len(paragraphs) * _LAYER1_RATIO))
        top_indices = {idx for idx, _ in scored[:top_count]}

        result: list[str] = []
        for i, para in enumerate(paragraphs):
            if i in top_indices:
                result.append(f"**{para}**")
            else:
                result.append(para)

        return "\n\n".join(result)

    def _apply_layer2(
        self, paragraphs: list[str], scored: list[tuple[int, float]]
    ) -> str:
        """Layer 2: 保留 top 60% 段落，约束词前加 ⚠️."""
        top_count = max(1, int(len(paragraphs) * _LAYER2_RATIO))
        top_indices = {idx for idx, _ in scored[:top_count]}

        result: list[str] = []
        for i, para in enumerate(paragraphs):
            if i not in top_indices:
                continue
            # 约束词前加 ⚠️
            highlighted = para
            for kw in _CONSTRAINT_KW:
                if kw in para:
                    highlighted = highlighted.replace(kw, f"⚠️ {kw}")
            result.append(highlighted)

        return "\n\n".join(result)

    def _apply_layer3(
        self,
        skill: CanonicalSkill,
        paragraphs: list[str],
        scored: list[tuple[int, float]],
        backup_version: int | None,
    ) -> str:
        """Layer 3 (MVSR): top 3 段落 + triggers + 备份指针."""
        top_count = min(_LAYER3_TOP, len(scored))
        top_indices = {idx for idx, _ in scored[:top_count]}
        top_paras = [paragraphs[i] for i in range(len(paragraphs)) if i in top_indices]

        summary = "\n".join(top_paras)
        triggers_text = ", ".join(skill.triggers[:5])
        backup_text = (
            f"v{backup_version}" if backup_version is not None
            else f"versions.jsonl"
        )

        mvsr = (
            f"[摘要]\n{summary}\n\n"
            f"[触发条件]\n{triggers_text}\n\n"
            f"[备份]\n{backup_text}"
        )

        # 截断到 500 字符
        if len(mvsr) > _LAYER3_MAX_CHARS:
            mvsr = mvsr[:_LAYER3_MAX_CHARS - 3] + "..."

        return mvsr
