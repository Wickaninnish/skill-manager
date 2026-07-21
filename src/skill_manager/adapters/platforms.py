"""PlatformProfile — 平台格式字段映射配置.

将 YAML frontmatter 的字段名差异抽象为配置对象，
使得 YamlFrontmatterAdapter 一个类即可覆盖 Codex / Qoder / Cursor / Claude / Copilot。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class PlatformProfile:
    """平台格式字段映射配置.

    定义 YAML frontmatter 中各字段名到 CanonicalSkill 的映射关系。
    每个平台（Codex / Qoder / Cursor / Claude / Copilot）一个 profile。
    """

    # 格式标识名（与 CanonicalSkill.source_format 一致）
    format_name: str

    # === YAML frontmatter 字段名映射 ===
    name_field: str = "name"
    """YAML 中存储技能名称的键名."""

    desc_field: str = "description"
    """YAML 中存储技能描述的键名."""

    trigger_field: str = "triggers"
    """YAML 中存储触发条件的键名."""

    # === 值解析配置 ===
    trigger_separator: str | None = None
    """触发条件的分隔符。若为 None 则期望列表；若为字符串则按此分隔符拆分."""

    trigger_strip_glob: bool = False
    """是否去除触发条件中的 glob 通配符前缀（如 Cursor 的 **/*.py → *.py）."""

    # === 文件检测 ===
    extensions: list[str] = field(default_factory=lambda: [".md"])
    """该平台技能文件的典型扩展名."""

    filename_patterns: list[str] = field(default_factory=list)
    """文件名匹配模式（如 'SKILL.md', '*.mdc', '*.instructions.md'）."""

    # === 可选的自定义字段解析器 ===
    extra_field_parsers: dict[str, Callable[[object, dict[str, object]], None]] = field(
        default_factory=dict
    )
    """额外的 YAML 字段解析器.

    key: YAML 字段名
    value: callable(value, metadata_dict) — 将字段值处理后存入 metadata
    """


# ============================================================
# 预定义的平台 Profile 注册表
# ============================================================

PLATFORM_PROFILES: dict[str, PlatformProfile] = {
    "codex": PlatformProfile(
        format_name="codex",
        name_field="name",
        desc_field="description",
        trigger_field="triggers",
        extensions=[".md"],
        filename_patterns=["SKILL.md"],
    ),
    "qoder": PlatformProfile(
        format_name="qoder",
        name_field="name",
        desc_field="description",
        trigger_field="triggers",
        extensions=[".md"],
        filename_patterns=["SKILL.md"],
    ),
    "cursor": PlatformProfile(
        format_name="cursor",
        name_field="name",
        desc_field="description",
        trigger_field="globs",
        trigger_separator=",",
        trigger_strip_glob=True,
        extensions=[".mdc"],
        filename_patterns=["*.mdc"],
    ),
    "claude": PlatformProfile(
        format_name="claude",
        name_field="name",
        desc_field="description",
        trigger_field="triggers",
        extensions=[".md"],
        filename_patterns=["SKILL.md"],
    ),
    "copilot": PlatformProfile(
        format_name="copilot",
        name_field="name",
        desc_field="description",
        trigger_field="applyTo",
        extensions=[".md"],
        filename_patterns=["*.instructions.md", "copilot-instructions.md"],
    ),
}
