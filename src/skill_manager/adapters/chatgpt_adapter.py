"""ChatGPTAdapter — ChatGPT Custom GPT JSON 格式适配器.

解析 ChatGPT GPT Store 导出的 JSON 配置格式，
将其 name/description/instructions/conversation_starters/knowledge_files
映射为 CanonicalSkill。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from skill_manager.adapters.base import AdapterParseError, AdapterSerializeError, SkillAdapter
from skill_manager.domain.canonical import CanonicalSkill, SkillExample

logger = logging.getLogger(__name__)


class ChatGPTAdapter(SkillAdapter):
    """ChatGPT Custom GPT JSON 格式适配器.

    GPT Store 自定义 GPT 导出格式：
    {
        "name": "...",
        "description": "...",
        "instructions": "...",
        "conversation_starters": [...],
        "knowledge_files": [...],
        "capabilities": {...}
    }

    格式推断依据：
    - 参考文献 [6] Towards AI — "Tutorial: Publishing a Custom Version of ChatGPT
      on the GPT Store"
    - GPT Store 自定义 GPT 配置界面包含 Name、Description、Instructions、
      Conversation Starters、Knowledge files、Capabilities
    """

    FORMAT_NAME = "chatgpt"

    def parse(self, raw_content: str, source_path: str = "") -> CanonicalSkill:
        """解析 ChatGPT GPT JSON 格式.

        Args:
            raw_content: JSON 文本内容
            source_path: 源文件路径

        Returns:
            CanonicalSkill 实例

        Raises:
            AdapterParseError: JSON 格式不符合预期
        """
        try:
            data = json.loads(raw_content)
        except json.JSONDecodeError as e:
            raise AdapterParseError(f"JSON 解析失败: {e}") from e

        if not isinstance(data, dict):
            raise AdapterParseError("GPT 配置必须是 JSON 对象")

        name = data.get("name") or Path(source_path).stem
        description = data.get("description", "")
        instructions = data.get("instructions", "")

        # conversation_starters → SkillExample（input=starter, output=""）
        raw_starters = data.get("conversation_starters", [])
        if isinstance(raw_starters, list):
            examples = [
                SkillExample(input=str(s), output="")
                for s in raw_starters
            ]
        else:
            examples = []

        # knowledge_files → resources
        raw_files = data.get("knowledge_files", [])
        if isinstance(raw_files, list):
            resources = [str(f) for f in raw_files]
        else:
            resources = []

        # capabilities → metadata
        metadata: dict[str, object] = {}
        capabilities = data.get("capabilities")
        if isinstance(capabilities, dict):
            metadata["capabilities"] = capabilities

        # 存储完整原始数据（用于 serialize 往返）
        metadata["_raw_gpt_config"] = data

        skill_id = f"chatgpt:{str(name).lower().replace(' ', '-')}"

        if not instructions:
            logger.warning(
                "ChatGPT GPT '%s' 的 instructions 为空，技能可能无法正常工作",
                name,
            )

        return CanonicalSkill(
            id=skill_id,
            name=str(name),
            description=str(description),
            triggers=[str(s) for s in raw_starters] if isinstance(raw_starters, list) else [],
            instructions=str(instructions),
            examples=examples,
            resources=resources,
            source_format=self.FORMAT_NAME,
            source_path=source_path,
            metadata=metadata,
        )

    def serialize(self, skill: CanonicalSkill) -> str:
        """将 CanonicalSkill 序列化为 ChatGPT GPT JSON 格式.

        Args:
            skill: 规范化的技能实例

        Returns:
            ChatGPT GPT 配置 JSON 字符串

        Raises:
            AdapterSerializeError: 序列化失败
        """
        # 尝试从 metadata 恢复原始配置
        raw_config: dict[str, object] = {}
        if "_raw_gpt_config" in skill.metadata:
            raw = skill.metadata["_raw_gpt_config"]
            if isinstance(raw, dict):
                raw_config = dict(raw)

        # 更新核心字段
        raw_config["name"] = skill.name
        raw_config["description"] = skill.description
        raw_config["instructions"] = skill.instructions
        raw_config["conversation_starters"] = [ex.input for ex in skill.examples]
        raw_config["knowledge_files"] = skill.resources

        # 保留 capabilities
        if "capabilities" not in raw_config:
            raw_config["capabilities"] = {
                "code_interpreter": False,
                "web_browsing": False,
                "dalle": False,
            }

        # 移除内部字段
        raw_config.pop("_raw_gpt_config", None)  # type: ignore[arg-type]

        try:
            return json.dumps(raw_config, ensure_ascii=False, indent=2)
        except (TypeError, ValueError) as e:
            raise AdapterSerializeError(f"JSON 序列化失败: {e}") from e

    @classmethod
    def detect(cls, raw_content: str, file_path: str = "") -> bool:
        """检测是否为 ChatGPT GPT JSON 格式.

        判断依据：
        1. JSON 根对象包含 'instructions' 键
        2. 不包含典型的 SKILL.md YAML frontmatter（避免误判）

        Args:
            raw_content: 文件内容
            file_path: 文件路径

        Returns:
            True 如果匹配该格式
        """
        # 快速检查：是否以 { 开头（JSON 特征）
        stripped = raw_content.strip()
        if not stripped.startswith("{"):
            return False

        # 排除 SKILL.md（含 YAML frontmatter）
        if stripped.startswith("---"):
            return False

        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            return False

        return isinstance(data, dict) and "instructions" in data
