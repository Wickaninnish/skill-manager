"""DSPy 可选后端 — 结构化技能自动优化.

提供惰性加载的 DSPy 封装，利用 llm(prompt) 底层 API
对技能的四个维度（instructions/triggers/description/examples）
进行语义级优化，辅以 content_hash 内存缓存避免重复调用。

仅在 `pip install skill-manager[dspy]` 后可用。
摹仿 Phase 4 的 _sbert_backend.py 模式。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill, SkillExample

logger = logging.getLogger(__name__)

# 各维度的输入截断长度（字符）
_TRUNCATE: dict[str, int] = {
    "instructions": 2000,
    "triggers": 500,
    "description": 200,
    "examples": 1500,
    "feedback": 800,
}


def _content_hash(text: str) -> str:
    """计算文本的 sha256 前 16 位（用于缓存键）."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class DspyBackend:
    """可选的 DSPy 技能优化后端.

    特性：
    - 惰性加载（首次调用 optimize() 时 import dspy）
    - 双重检查锁线程安全
    - content_hash 内存缓存避免重复 LLM 调用
    - 任何失败自动返回 None，由调用方回退到纯规则优化
    """

    def __init__(self, model_name: str | None = None) -> None:
        """初始化 DSPy 后端.

        Args:
            model_name: LLM 模型名（默认从 SKILL_DSPY_MODEL 环境变量读取，
                        回退到 gpt-4o-mini）

        Raises:
            ImportError: 如果 dspy-ai 未安装
        """
        self._model_name = model_name or os.environ.get(
            "SKILL_DSPY_MODEL", "gpt-4o-mini"
        )
        self._dspy: Optional[object] = None
        self._lm: Optional[object] = None
        self._available: bool = False
        self._lock = threading.Lock()
        # 内存缓存: {dimension:hash → (original_text, optimized_result)}
        self._cache: dict[str, tuple[str, str]] = {}

        # 检查可用性（不加载模型）
        try:
            import dspy  # noqa: F401
            self._available = True
        except ImportError:
            logger.info(
                "DSPy not available. Install with: pip install skill-manager[dspy]"
            )

    # ---- 公开 API ----

    @property
    def available(self) -> bool:
        """DSPy 是否可用."""
        return self._available

    def optimize(
        self,
        skill: CanonicalSkill,
        dimension: str,
        feedback_examples: list[dict] | None = None,
    ) -> CanonicalSkill | None:
        """使用 DSPy 优化技能的指定维度.

        Args:
            skill: 原始 CanonicalSkill
            dimension: 优化维度 (triggers/instructions/description/examples)
            feedback_examples: correction 反馈示例列表

        Returns:
            优化后的 CanonicalSkill，失败时返回 None
        """
        if not self._available:
            logger.warning("DSPy not available, skipping optimization")
            return None

        self._ensure_model()

        try:
            if dimension == "instructions":
                return self._optimize_instructions(skill, feedback_examples)
            elif dimension == "triggers":
                return self._optimize_triggers(skill, feedback_examples)
            elif dimension == "description":
                return self._optimize_description(skill, feedback_examples)
            elif dimension == "examples":
                return self._optimize_examples(skill, feedback_examples)
            else:
                logger.warning("Unknown dimension: %s", dimension)
                return None
        except Exception as e:
            logger.error("DSPy optimization failed for %s: %s", skill.id, e)
            return None

    def invalidate_cache(self, skill_id: str | None = None) -> None:
        """清除优化缓存.

        Args:
            skill_id: 指定技能（None 则清除全部）
        """
        with self._lock:
            if skill_id is None:
                self._cache.clear()
                logger.debug("DSPy optimization cache cleared")
            else:
                keys_to_remove = [k for k in self._cache if skill_id in k]
                for k in keys_to_remove:
                    del self._cache[k]
                logger.debug("DSPy cache cleared for: %s", skill_id)

    # ---- 内部方法 ----

    def _ensure_model(self) -> None:
        """惰性加载 DSPy 模型（双重检查锁）."""
        if self._dspy is not None:
            return

        with self._lock:
            if self._dspy is not None:
                return

            try:
                import dspy

                lm = dspy.LM(self._model_name)
                dspy.configure(lm=lm)
                self._dspy = dspy
                self._lm = lm
                logger.info("DSPy model loaded: %s", self._model_name)
            except ImportError:
                raise ImportError(
                    "DSPy 后端需要安装 dspy-ai。\n"
                    "运行: pip install skill-manager[dspy]"
                )

    # ---- 辅助方法 ----

    @staticmethod
    def _clean_llm_response(text: str) -> str:
        """去除 LLM 响应的 markdown 代码块包裹、首尾空白."""
        text = text.strip()
        m = re.search(r"```(?:\w+)?\s*\n?(.*?)\n?```", text, re.DOTALL)
        if m:
            text = m.group(1).strip()
        return text

    @staticmethod
    def _parse_json_response(text: str) -> list | dict | None:
        """从 LLM 响应中安全提取 JSON.

        尝试三种策略：
        1. 直接 json.loads
        2. 正则提取 JSON 数组 [ ... ]
        3. 正则提取 JSON 对象 { ... }
        """
        cleaned = DspyBackend._clean_llm_response(text)
        # 策略 1: 直接解析
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            pass
        # 策略 2: 提取 JSON 数组
        m = re.search(r"\[.*\]", cleaned, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        # 策略 3: 提取 JSON 对象
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        return None

    @staticmethod
    def _format_feedback(feedback_examples: list[dict] | None) -> str:
        """将反馈列格式化为 prompt 可用的文本摘要."""
        if not feedback_examples:
            return "（无用户反馈）"
        lines: list[str] = []
        for i, fb in enumerate(feedback_examples[:5], start=1):
            fb_type = fb.get("feedback_type", "unknown")
            timestamp = fb.get("timestamp", "")[:19]
            lines.append(f"  {i}. [{fb_type}] {timestamp}")
        return "最近用户反馈:\n" + "\n".join(lines)

    @staticmethod
    def _truncate(text: str, max_chars: int) -> str:
        """安全截断文本，尽量在句号或换行处截断."""
        if len(text) <= max_chars:
            return text
        truncated = text[:max_chars]
        # 在最后一个句号处截断
        last_period = max(
            truncated.rfind("。"),
            truncated.rfind(". "),
            truncated.rfind("\n"),
        )
        if last_period > max_chars // 2:
            truncated = truncated[:last_period]
        return truncated.rstrip() + "..."

    def _check_cache(self, cache_key: str, original_text: str) -> str | None:
        """检查缓存，命中返回优化结果，未命中返回 None."""
        with self._lock:
            if cache_key in self._cache:
                cached_original, cached_result = self._cache[cache_key]
                if cached_original == original_text:
                    logger.debug("DSPy cache hit: %s", cache_key[:32])
                    return cached_result
        return None

    def _set_cache(self, cache_key: str, original_text: str, result: str) -> None:
        """写入缓存."""
        with self._lock:
            self._cache[cache_key] = (original_text, result)

    # ---- 4 个优化维度实现 ----

    def _optimize_instructions(
        self,
        skill: CanonicalSkill,
        feedback_examples: list[dict] | None,
    ) -> CanonicalSkill | None:
        """优化 instructions — 让 LLM 改进清晰度、结构和可操作性.

        返回优化后的 CanonicalSkill 副本，失败返回 None。
        """
        original = skill.instructions
        feedback = self._format_feedback(feedback_examples)

        # 缓存检查
        cache_key = f"instr:{skill.id}:{_content_hash(original)}"
        cached = self._check_cache(cache_key, original)
        if cached is not None:
            skill_copy = skill.model_copy(deep=True)
            skill_copy.instructions = cached
            return skill_copy

        # 构建 prompt
        prompt = (
            "You are a skill optimization expert. Improve the following skill "
            "instructions to make them clearer, more structured, and more "
            "actionable. Preserve the original intent, scope, and technical "
            "accuracy. Do NOT add features the skill does not have. "
            "Return ONLY the improved instructions text, no markdown wrappers, "
            "no explanations.\n\n"
            f"Skill name: {skill.name}\n"
            f"Description: {self._truncate(skill.description, 200)}\n"
            f"{feedback}\n\n"
            "Current instructions:\n"
        )
        truncated_instructions = self._truncate(original, _TRUNCATE["instructions"])
        response = self._lm(prompt + truncated_instructions + "\n\nImproved instructions:")[0]  # type: ignore[index]

        cleaned = self._clean_llm_response(str(response))
        if not cleaned or len(cleaned) < 10:
            logger.warning("DSPy returned empty/short instructions for %s", skill.id)
            return None

        self._set_cache(cache_key, original, cleaned)
        skill_copy = skill.model_copy(deep=True)
        skill_copy.instructions = cleaned
        logger.info("DSPy optimized instructions for %s (%d→%d chars)", skill.id, len(original), len(cleaned))
        return skill_copy

    def _optimize_triggers(
        self,
        skill: CanonicalSkill,
        feedback_examples: list[dict] | None,
    ) -> CanonicalSkill | None:
        """优化 triggers — 让 LLM 生成更多样化的触发词.

        返回优化后的 CanonicalSkill 副本，失败返回 None。
        """
        feedback = self._format_feedback(feedback_examples)
        current_triggers = json.dumps(skill.triggers, ensure_ascii=False)

        prompt = (
            "You are a skill optimization expert. Based on the skill context "
            "below, generate effective trigger keywords/phrases to help activate "
            "this skill. Triggers should be concise (1-5 words each), diverse, "
            "and cover common user phrasings in both English and Chinese.\n\n"
            "Return ONLY a JSON array of strings (triggers), no markdown, "
            'no explanations. Example: ["deploy app", "部署应用", "ship to prod"]\n\n'
            f"Skill name: {skill.name}\n"
            f"Description: {self._truncate(skill.description, 200)}\n"
            f"Current triggers: {current_triggers}\n"
            f"Instructions excerpt:\n{self._truncate(skill.instructions, 500)}\n"
            f"{feedback}\n\n"
            "Improved triggers (JSON array):"
        )

        response = self._lm(prompt)[0]  # type: ignore[index]
        parsed = self._parse_json_response(str(response))

        if not isinstance(parsed, list):
            logger.warning("DSPy triggers response not a JSON array for %s: %s", skill.id, str(response)[:100])
            return None

        new_triggers = [str(t).strip() for t in parsed if str(t).strip()]
        if not new_triggers:
            return None

        # 合并原有 + LLM 新生成，按小写去重
        seen: set[str] = {t.lower().strip() for t in skill.triggers}
        merged = list(skill.triggers)
        for t in new_triggers:
            if t.lower().strip() not in seen:
                seen.add(t.lower().strip())
                merged.append(t)

        skill_copy = skill.model_copy(deep=True)
        skill_copy.triggers = merged
        logger.info("DSPy optimized triggers for %s: +%d new (%d→%d)", skill.id, len(merged) - len(skill.triggers), len(skill.triggers), len(merged))
        return skill_copy

    def _optimize_description(
        self,
        skill: CanonicalSkill,
        feedback_examples: list[dict] | None,
    ) -> CanonicalSkill | None:
        """优化 description — 让 LLM 生成 ≤100 字符的精准描述.

        返回优化后的 CanonicalSkill 副本，失败返回 None。
        """
        feedback = self._format_feedback(feedback_examples)

        prompt = (
            "You are a skill optimization expert. Write a concise one-sentence "
            "description (STRICTLY ≤100 characters) that accurately summarizes "
            "what this skill does. Use the skill's name and instructions as "
            "context. Return ONLY the description text, no markdown, "
            "no quotation marks, no explanations.\n\n"
            f"Skill name: {skill.name}\n"
            f"Current description: {skill.description or '(empty)'}\n"
            f"Instructions excerpt:\n{self._truncate(skill.instructions, 500)}\n"
            f"{feedback}\n\n"
            "Description (≤100 chars):"
        )

        response = self._lm(prompt)[0]  # type: ignore[index]
        cleaned = self._clean_llm_response(str(response))[:100].strip()

        if not cleaned:
            logger.warning("DSPy returned empty description for %s", skill.id)
            return None

        skill_copy = skill.model_copy(deep=True)
        skill_copy.description = cleaned
        logger.info("DSPy optimized description for %s: %s", skill.id, cleaned[:60])
        return skill_copy

    def _optimize_examples(
        self,
        skill: CanonicalSkill,
        feedback_examples: list[dict] | None,
    ) -> CanonicalSkill | None:
        """优化 examples — 让 LLM 生成 2-3 个实用示例.

        返回优化后的 CanonicalSkill 副本，失败返回 None。
        """
        feedback = self._format_feedback(feedback_examples)
        current_examples = json.dumps(
            [{"input": e.input, "output": e.output} for e in skill.examples],
            ensure_ascii=False,
        )

        prompt = (
            "You are a skill optimization expert. Generate 2-3 practical usage "
            "examples for this skill. Each example must have an 'input' (what "
            "the user says/asks) and an 'output' (what the skill should produce "
            "in response). Make examples diverse and realistic.\n\n"
            "Return ONLY a JSON array of objects with 'input' and 'output' "
            'fields, no markdown, no explanations. Example format:\n'
            '[{"input": "how to deploy?", "output": "step-by-step guide..."}]\n\n'
            f"Skill name: {skill.name}\n"
            f"Description: {self._truncate(skill.description, 200)}\n"
            f"Current examples: {current_examples}\n"
            f"Instructions excerpt:\n{self._truncate(skill.instructions, 500)}\n"
            f"{feedback}\n\n"
            "Examples (JSON array):"
        )

        response = self._lm(prompt)[0]  # type: ignore[index]
        parsed = self._parse_json_response(str(response))

        if not isinstance(parsed, list):
            logger.warning("DSPy examples response not a JSON array for %s: %s", skill.id, str(response)[:100])
            return None

        # 转换为 SkillExample 对象
        new_examples: list[SkillExample] = []
        for item in parsed:
            if isinstance(item, dict) and "input" in item:
                new_examples.append(SkillExample(
                    input=str(item.get("input", "")),
                    output=str(item.get("output", "")),
                ))

        if not new_examples:
            return None

        # 合并去重（按 input 归一化）
        seen_inputs: set[str] = {e.input.strip().lower() for e in skill.examples}
        merged = list(skill.examples)
        for ex in new_examples:
            if ex.input.strip().lower() not in seen_inputs:
                seen_inputs.add(ex.input.strip().lower())
                merged.append(ex)

        skill_copy = skill.model_copy(deep=True)
        skill_copy.examples = merged
        logger.info("DSPy optimized examples for %s: +%d new (%d→%d)", skill.id, len(merged) - len(skill.examples), len(skill.examples), len(merged))
        return skill_copy
