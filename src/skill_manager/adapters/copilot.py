"""GitHub Copilot 平台适配器.

Copilot Instructions 使用 .github/copilot-instructions.md 或 *.instructions.md 格式。
特有字段：applyTo（文件匹配 glob → triggers）。
"""

from __future__ import annotations

from skill_manager.adapters.platforms import PLATFORM_PROFILES
from skill_manager.adapters.yaml_adapter import YamlFrontmatterAdapter


class CopilotAdapter(YamlFrontmatterAdapter):
    """GitHub Copilot .instructions.md 格式适配器.

    继承 YamlFrontmatterAdapter，使用 Copilot 专属 PlatformProfile。
    核心差异：triggers 来自 applyTo 字段（glob 匹配模式）。
    """

    def __init__(self) -> None:
        super().__init__(PLATFORM_PROFILES["copilot"])
