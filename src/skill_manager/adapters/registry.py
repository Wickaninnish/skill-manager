"""AdapterRegistry — 适配器注册表与格式自动检测.

管理所有平台适配器的注册、查找，以及文件格式的自动检测。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from skill_manager.adapters.base import SkillAdapter
from skill_manager.adapters.chatgpt_adapter import ChatGPTAdapter
from skill_manager.adapters.claude import ClaudeAdapter
from skill_manager.adapters.copilot import CopilotAdapter
from skill_manager.adapters.cursor import CursorAdapter
from skill_manager.adapters.qoder import QoderAdapter
from skill_manager.adapters.yaml_adapter import YamlFrontmatterAdapter
from skill_manager.adapters.platforms import PLATFORM_PROFILES
from skill_manager.domain.canonical import CanonicalSkill

logger = logging.getLogger(__name__)

# 格式检测优先级：扩展名独特的排在前面，避免歧义
_DETECT_PRIORITY: list[str] = [
    "chatgpt",   # .json + "instructions" 键 → 明确
    "cursor",    # .mdc 扩展名 → 明确
    "copilot",   # .instructions.md 文件名 → 明确
    "codex",     # SKILL.md → 与 qoder/claude 相同，codex 优先
    "qoder",     # SKILL.md
    "claude",    # SKILL.md
]


class AdapterRegistry:
    """适配器注册表.

    管理所有平台适配器实例，提供：
    - 格式自动检测（基于文件扩展名 / 内容特征）
    - 适配器查找
    """

    def __init__(self) -> None:
        self._adapters: dict[str, SkillAdapter] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        """注册所有内置平台适配器."""
        # Codex / Qoder / Cursor / Claude / Copilot — 基于 YamlFrontmatterAdapter
        self._adapters["codex"] = YamlFrontmatterAdapter(PLATFORM_PROFILES["codex"])
        self._adapters["qoder"] = QoderAdapter()
        self._adapters["cursor"] = CursorAdapter()
        self._adapters["claude"] = ClaudeAdapter()
        self._adapters["copilot"] = CopilotAdapter()
        # ChatGPT — 独立适配器
        self._adapters["chatgpt"] = ChatGPTAdapter()

    def register(self, name: str, adapter: SkillAdapter) -> None:
        """注册一个适配器.

        Args:
            name: 格式名称（如 'codex', 'my-custom-format'）
            adapter: 适配器实例
        """
        self._adapters[name] = adapter
        logger.debug("Registered adapter: %s", name)

    def get(self, name: str) -> SkillAdapter:
        """获取已注册的适配器.

        Args:
            name: 格式名称

        Returns:
            适配器实例

        Raises:
            KeyError: 格式未注册
        """
        if name not in self._adapters:
            raise KeyError(f"未注册的格式: '{name}'。已注册: {list(self._adapters.keys())}")
        return self._adapters[name]

    def list_formats(self) -> list[str]:
        """列出所有已注册格式名称."""
        return list(self._adapters.keys())

    def detect_format(self, raw_content: str, file_path: str = "") -> str:
        """自动检测文件格式.

        检测策略：
        1. 扩展名优先（高置信度）
        2. 文件名模式匹配（次高置信度）
        3. 内容特征检测（回退）

        Args:
            raw_content: 文件内容
            file_path: 文件路径

        Returns:
            检测到的格式名称

        Raises:
            ValueError: 无法检测格式
        """
        path = Path(file_path)

        # === 策略 1：扩展名检测 ===
        ext = path.suffix.lower()
        if ext == ".json":
            if ChatGPTAdapter.detect(raw_content):
                return "chatgpt"
        if ext == ".mdc":
            if YamlFrontmatterAdapter.detect(raw_content):
                return "cursor"

        # === 策略 2：文件名模式 ===
        filename = path.name.lower()
        if "instructions.md" in filename or "copilot-instructions" in filename:
            if YamlFrontmatterAdapter.detect(raw_content):
                return "copilot"

        # === 策略 3：内容特征检测（SKILL.md 系列，按优先级） ===
        if YamlFrontmatterAdapter.detect(raw_content):
            # 对 SKILL.md 格式，按优先级返回：codex > qoder > claude
            for fmt in ["codex", "qoder", "claude"]:
                if fmt in self._adapters:
                    return fmt

        # === 策略 4：ChatGPT JSON（无扩展名但内容是 JSON） ===
        if ChatGPTAdapter.detect(raw_content):
            return "chatgpt"

        raise ValueError(
            f"无法检测文件格式: {file_path or '(无路径)'}。"
            f"支持格式: {self.list_formats()}"
        )

    def parse_file(self, file_path: str | Path, format_name: str | None = None) -> CanonicalSkill:
        """解析单个技能文件.

        Args:
            file_path: 文件路径
            format_name: 显式指定格式（可选，为 None 则自动检测）

        Returns:
            CanonicalSkill 实例

        Raises:
            ValueError: 格式无法检测或未注册
            AdapterParseError: 解析失败
        """
        path = Path(file_path)
        raw_content = path.read_text(encoding="utf-8")

        if format_name is None:
            format_name = self.detect_format(raw_content, str(path))

        adapter = self.get(format_name)
        return adapter.parse(raw_content, str(path))

    def serialize_skill(self, skill: CanonicalSkill, target_format: str) -> str:
        """将 CanonicalSkill 序列化为目标格式.

        Args:
            skill: 规范化的技能实例
            target_format: 目标格式名称

        Returns:
            目标格式的技能文本内容

        Raises:
            KeyError: 格式未注册
        """
        adapter = self.get(target_format)
        return adapter.serialize(skill)


# ============================================================
# 模块级单例
# ============================================================

_registry_instance: Optional[AdapterRegistry] = None


def get_adapter_registry() -> AdapterRegistry:
    """获取全局 AdapterRegistry 单例."""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = AdapterRegistry()
    return _registry_instance
