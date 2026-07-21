"""Qoder 平台适配器.

Qoder Skills 使用 SKILL.md 格式（YAML frontmatter + Markdown 指令体）。
与 Codex 的 SKILL.md 格式 90% 相同，但 Qoder 特有 `qoder:` 命名空间字段。
"""

from __future__ import annotations

from skill_manager.adapters.platforms import PLATFORM_PROFILES
from skill_manager.adapters.yaml_adapter import YamlFrontmatterAdapter


class QoderAdapter(YamlFrontmatterAdapter):
    """Qoder SKILL.md 格式适配器.

    继承 YamlFrontmatterAdapter，使用 Qoder 专属 PlatformProfile。
    """

    def __init__(self) -> None:
        super().__init__(PLATFORM_PROFILES["qoder"])
