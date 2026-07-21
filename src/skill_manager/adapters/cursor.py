"""Cursor 平台适配器.

Cursor Rules 使用 .cursor/rules/*.mdc 格式（YAML frontmatter + Markdown 指令体）。
特有字段：globs（文件匹配模式 → triggers）。
"""

from __future__ import annotations

from skill_manager.adapters.platforms import PLATFORM_PROFILES
from skill_manager.adapters.yaml_adapter import YamlFrontmatterAdapter


class CursorAdapter(YamlFrontmatterAdapter):
    """Cursor .mdc 格式适配器.

    继承 YamlFrontmatterAdapter，使用 Cursor 专属 PlatformProfile。
    核心差异：triggers 来自 globs 字段（逗号分隔的 glob 模式）。
    """

    def __init__(self) -> None:
        super().__init__(PLATFORM_PROFILES["cursor"])
