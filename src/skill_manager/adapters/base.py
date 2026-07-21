"""SkillAdapter 抽象接口 — 所有平台适配器的基类.

定义 parse/serialize/detect 三个核心方法契约。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from skill_manager.domain.canonical import CanonicalSkill


class AdapterError(Exception):
    """适配器通用异常."""


class AdapterParseError(AdapterError):
    """解析失败异常 — 技能内容不符合预期格式."""


class AdapterSerializeError(AdapterError):
    """序列化失败异常 — CanonicalSkill 无法序列化为目标格式."""


class SkillAdapter(ABC):
    """技能格式适配器抽象基类.

    每个平台（Qoder / Cursor / Claude / Copilot / Codex / ChatGPT）
    各自实现一个适配器，负责：
    1. parse:  原始格式 → CanonicalSkill
    2. serialize: CanonicalSkill → 原始格式
    3. detect: 根据文件路径或内容判断是否属于该格式
    """

    @abstractmethod
    def parse(self, raw_content: str, source_path: str = "") -> CanonicalSkill:
        """将原始技能内容解析为 CanonicalSkill.

        Args:
            raw_content: 技能文件的原始文本内容
            source_path: 源文件路径（用于追踪和错误报告）

        Returns:
            规范化的 CanonicalSkill 实例

        Raises:
            AdapterParseError: 内容格式不符合预期
        """
        ...

    @abstractmethod
    def serialize(self, skill: CanonicalSkill) -> str:
        """将 CanonicalSkill 序列化为该平台的原始格式.

        Args:
            skill: 规范化的技能实例

        Returns:
            平台格式的技能文本内容

        Raises:
            AdapterSerializeError: 序列化失败
        """
        ...

    @classmethod
    def detect(cls, raw_content: str, file_path: str = "") -> bool:
        """判断给定内容是否属于该适配器负责的格式.

        用于自动格式检测。各子类应覆写此方法以实现启发式匹配。

        Args:
            raw_content: 文件内容（可能为空字符串）
            file_path: 文件路径（用于扩展名检测）

        Returns:
            True 如果内容匹配该格式
        """
        return False

    def on_skill_used(self, skill_id: str, feedback_type: str = "unknown") -> None:
        """Phase 2+ 使用追踪钩子 — 自动记录使用事件.

        当技能被 Agent 加载/调用后自动触发，写入 usage_log.jsonl。
        子类可覆写以添加平台特有逻辑。

        Args:
            skill_id: 被使用的技能 ID
            feedback_type: 反馈类型（rephrase / correction / clarification / unknown）
        """
        from skill_manager.usage.tracker import get_usage_tracker

        get_usage_tracker().record(
            skill_id, success=True, feedback_type=feedback_type
        )
