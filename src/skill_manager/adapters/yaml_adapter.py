"""YamlFrontmatterAdapter — 通用 YAML frontmatter + Markdown 格式适配器.

通过 PlatformProfile 配置字段映射，一个适配器类覆盖 Codex / Qoder / Cursor / Claude / Copilot
五种 YAML-MD 格式。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from skill_manager.adapters.base import AdapterParseError, AdapterSerializeError, SkillAdapter
from skill_manager.adapters.platforms import PlatformProfile
from skill_manager.domain.canonical import CanonicalSkill, SkillExample

logger = logging.getLogger(__name__)

# 匹配 YAML frontmatter: 以 --- 开头和结尾的块（兼容 CRLF/LF 换行符）
_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)$", re.DOTALL)


def _split_frontmatter(raw_content: str) -> tuple[dict[str, object], str]:
    """从原始内容中分离 YAML frontmatter 和 Markdown body.

    Args:
        raw_content: 包含 YAML frontmatter 的文本

    Returns:
        (frontmatter_dict, markdown_body) 元组

    Raises:
        AdapterParseError: 无法找到有效的 frontmatter
    """
    # 规范化换行符（CRLF → LF），确保跨平台一致性
    normalized = raw_content.replace("\r\n", "\n").replace("\r", "\n")
    match = _FRONTMATTER_RE.match(normalized)
    if not match:
        raise AdapterParseError(
            "未找到有效的 YAML frontmatter（需要以 '---' 包裹的 YAML 块）"
        )
    yaml_str = match.group(1)
    body = match.group(2).strip()

    try:
        frontmatter: dict[str, object] = yaml.safe_load(yaml_str) or {}
    except yaml.YAMLError as e:
        raise AdapterParseError(f"YAML frontmatter 解析失败: {e}") from e

    if not isinstance(frontmatter, dict):
        raise AdapterParseError("YAML frontmatter 必须是字典/映射类型")

    return frontmatter, body



def _extract_value(frontmatter: dict[str, object], key: str) -> object | None:
    """从 frontmatter 中安全提取字段值，支持嵌套键（如 'qoder.name'）."""
    parts = key.split(".")
    current: object = frontmatter
    for part in parts:
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
        if current is None:
            return None
    return current


def _parse_triggers(
    raw_triggers: object, profile: PlatformProfile
) -> list[str]:
    """将原始触发条件值解析为字符串列表.

    Args:
        raw_triggers: 从 YAML 提取的原始触发条件值
        profile: 平台配置（提供 separator 和 strip_glob 设置）

    Returns:
        规范化后的触发条件列表
    """
    if raw_triggers is None:
        return []

    if isinstance(raw_triggers, list):
        triggers = [str(t) for t in raw_triggers]
    elif isinstance(raw_triggers, str):
        if profile.trigger_separator:
            triggers = [
                t.strip()
                for t in raw_triggers.split(profile.trigger_separator)
                if t.strip()
            ]
        else:
            triggers = [raw_triggers.strip()]
    else:
        triggers = [str(raw_triggers)]

    if profile.trigger_strip_glob:
        # 去除 glob 模式前缀，提取语义化触发词
        triggers = [t.lstrip("*.") for t in triggers]

    return triggers


def _parse_examples_from_body(body: str) -> list[SkillExample]:
    """从 Markdown body 中提取 ## Examples 章节.

    支持两种格式：
    1. ### Example N → Input: ... / Output: ...
    2. - **Input**: ... / **Output**: ...
    """
    examples: list[SkillExample] = []

    # 查找 Examples 章节
    examples_match = re.search(
        r"##\s*Examples?\s*\n(.*?)(?=\n##\s|\Z)", body, re.DOTALL | re.IGNORECASE
    )
    if not examples_match:
        return examples

    examples_section = examples_match.group(1)

    # 按 ### Example 或 ### 标题分隔
    blocks = re.split(r"\n###\s+", examples_section)
    for block in blocks:
        block = block.strip()
        if not block or block.lower().startswith("example"):
            # 跳过标题行本身
            continue

        input_match = re.search(
            r"(?:input|query|触发)[:：]\s*(.+?)(?:\n|$)", block, re.IGNORECASE
        )
        output_match = re.search(
            r"(?:output|response|响应)[:：]\s*(.+?)(?:\n|$)", block, re.IGNORECASE
        )
        if input_match:
            examples.append(
                SkillExample(
                    input=input_match.group(1).strip(),
                    output=output_match.group(1).strip() if output_match else "",
                )
            )

    return examples


class YamlFrontmatterAdapter(SkillAdapter):
    """通用 YAML frontmatter + Markdown 技能格式适配器.

    通过 PlatformProfile 配置字段映射，覆盖以下平台：
    - Codex:    SKILL.md（标准 YAML frontmatter + Markdown）
    - Qoder:    SKILL.md（Qoder 特有字段如 qoder.*）
    - Cursor:   .cursor/rules/*.mdc（globs 触发条件）
    - Claude:   SKILL.md（Claude 平台特有字段）
    - Copilot:  .github/copilot-instructions.md（applyTo 触发条件）
    """

    def __init__(self, profile: PlatformProfile) -> None:
        """初始化适配器.

        Args:
            profile: 平台字段映射配置
        """
        self.profile = profile

    @property
    def format_name(self) -> str:
        """返回该适配器对应的格式名称."""
        return self.profile.format_name

    def parse(self, raw_content: str, source_path: str = "") -> CanonicalSkill:
        """解析 YAML frontmatter + Markdown 格式的技能文件.

        Args:
            raw_content: 文件原始文本内容
            source_path: 源文件路径

        Returns:
            CanonicalSkill 实例

        Raises:
            AdapterParseError: 格式不符合预期
        """
        frontmatter, body = _split_frontmatter(raw_content)

        # 提取核心字段
        name = str(
            _extract_value(frontmatter, self.profile.name_field) or Path(source_path).stem
        )
        description = str(
            _extract_value(frontmatter, self.profile.desc_field) or ""
        )
        raw_triggers = _extract_value(frontmatter, self.profile.trigger_field)
        triggers = _parse_triggers(raw_triggers, self.profile)

        # 提取示例
        examples = _parse_examples_from_body(body)

        # 处理额外字段 → metadata
        metadata: dict[str, object] = {}
        for field_name, parser in self.profile.extra_field_parsers.items():
            value = _extract_value(frontmatter, field_name)
            if value is not None:
                parser(value, metadata)

        # 存储所有 frontmatter 原始字段到 metadata（用于 serialize 往返）
        metadata["_raw_frontmatter"] = frontmatter

        skill_id = f"{self.profile.format_name}:{name.lower().replace(' ', '-')}"

        return CanonicalSkill(
            id=skill_id,
            name=name,
            description=description,
            triggers=triggers,
            instructions=body,
            examples=examples,
            source_format=self.profile.format_name,
            source_path=source_path,
            metadata=metadata,
        )

    def serialize(self, skill: CanonicalSkill) -> str:
        """将 CanonicalSkill 序列化为 YAML frontmatter + Markdown 格式.

        Args:
            skill: 规范化的技能实例

        Returns:
            平台格式的技能文本内容

        Raises:
            AdapterSerializeError: 序列化失败
        """
        # 尝试从 metadata 恢复原始 frontmatter，同时更新核心字段
        raw_frontmatter: dict[str, object] = {}
        if "_raw_frontmatter" in skill.metadata:
            raw = skill.metadata["_raw_frontmatter"]
            if isinstance(raw, dict):
                raw_frontmatter = dict(raw)

        # 更新核心字段
        raw_frontmatter[self.profile.name_field] = skill.name
        raw_frontmatter[self.profile.desc_field] = skill.description
        raw_frontmatter[self.profile.trigger_field] = skill.triggers

        # 移除内部字段
        raw_frontmatter.pop("_raw_frontmatter", None)  # type: ignore[arg-type]

        try:
            yaml_str = yaml.dump(
                raw_frontmatter,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ).strip()
        except yaml.YAMLError as e:
            raise AdapterSerializeError(f"YAML 序列化失败: {e}") from e

        return f"---\n{yaml_str}\n---\n\n{skill.instructions}\n"

    @classmethod
    def detect(cls, raw_content: str, file_path: str = "") -> bool:
        """检测是否为 YAML frontmatter + Markdown 格式.

        Args:
            raw_content: 文件内容
            file_path: 文件路径

        Returns:
            True 如果匹配该格式
        """
        return bool(_FRONTMATTER_RE.match(raw_content))
