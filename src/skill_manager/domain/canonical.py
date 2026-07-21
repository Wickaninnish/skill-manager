"""CanonicalSkill — 技能规范内部表示.

定义跨平台统一的技能数据模型，所有适配器的输入输出均围绕此模型。
设计原则：纯数据契约，零业务逻辑依赖。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class SkillExample(BaseModel):
    """技能使用示例.

    各平台对示例的表示方式不同（Markdown 章节 / JSON 数组 / 对话列表），
    统一规范为 input → output 对。
    """

    input: str = Field(..., description="示例输入或触发条件")
    output: str = Field("", description="示例输出或期望响应")


class CanonicalSkill(BaseModel):
    """技能规范内部表示（Canonical Representation）.

    所有平台格式（Qoder/Cursor/Claude/Copilot/Codex/ChatGPT）的技能
    在解析后统一转换为 CanonicalSkill，便于跨格式导出、合并、进化。
    """

    id: str = Field(
        ...,
        description="全局唯一标识符，格式: {platform}:{name}，如 'codex:vercel-deploy'",
    )
    name: str = Field(..., description="技能名称，简短且具有描述性")
    description: str = Field("", description="功能简述，约 100 tokens，用于渐进式披露的元数据层")
    triggers: list[str] = Field(
        default_factory=list,
        description="触发条件列表（关键词/场景/glob 模式），用于自动匹配激活",
    )
    instructions: str = Field(
        ...,
        description="核心指令块，≤5000 tokens，技能被触发后加载的完整指导文本",
    )
    examples: list[SkillExample] = Field(
        default_factory=list,
        description="使用示例，帮助 Agent 理解技能的预期输入输出",
    )
    resources: list[str] = Field(
        default_factory=list,
        description="引用资源路径列表（scripts/、references/、assets/ 等）",
    )
    source_format: str = Field(
        ...,
        description="来源格式标识: qoder / cursor / claude / copilot / codex / chatgpt",
    )
    source_path: str = Field("", description="原始文件路径（用于热重载的 mtime 检测）")
    format_version: str = Field("1.0", description="CanonicalSkill 自身版本号")
    metadata: dict[str, object] = Field(
        default_factory=dict,
        description=(
            "扩展元数据，存储平台特有字段（如 ChatGPT 的 capabilities、"
            "Cursor 的 priority 等）。Phase 2+ 的评分/反馈数据也可暂存于此。"
        ),
    )


class SkillManifest(BaseModel):
    """技能清单 — 用于批量导入导出."""

    skills: list[CanonicalSkill] = Field(default_factory=list, description="技能列表")
    version: str = Field("1.0", description="清单格式版本")
