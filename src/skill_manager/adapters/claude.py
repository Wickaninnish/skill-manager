"""Claude 平台适配器.

Claude Agent Skills 使用 SKILL.md 格式（YAML frontmatter + Markdown 指令体）。
与 Qoder/Codex 的 SKILL.md 格式高度相似，强调三层渐进式披露。
"""

from __future__ import annotations

from skill_manager.adapters.platforms import PLATFORM_PROFILES
from skill_manager.adapters.yaml_adapter import YamlFrontmatterAdapter


class ClaudeAdapter(YamlFrontmatterAdapter):
    """Claude SKILL.md 格式适配器.

    继承 YamlFrontmatterAdapter，使用 Claude 专属 PlatformProfile。
    """

    def __init__(self) -> None:
        super().__init__(PLATFORM_PROFILES["claude"])
