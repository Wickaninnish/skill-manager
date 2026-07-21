"""Skill schema — 验证与序列化薄封装.

薄封装 Pydantic 的 model_validate / model_dump_json，
保持与其他 PersonaRevive 风格模块一致的接口。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from skill_manager.domain.canonical import CanonicalSkill


def validate_skill(data: dict[str, Any]) -> CanonicalSkill:
    """验证技能数据字典并返回 CanonicalSkill 实例.

    Args:
        data: 技能数据字典

    Returns:
        验证通过的 CanonicalSkill 实例

    Raises:
        ValidationError: 数据不符合 Schema
    """
    return CanonicalSkill.model_validate(data)


def validate_skill_json(json_str: str) -> CanonicalSkill:
    """从 JSON 字符串验证并返回 CanonicalSkill 实例.

    Args:
        json_str: JSON 字符串

    Returns:
        验证通过的 CanonicalSkill 实例
    """
    return CanonicalSkill.model_validate_json(json_str)


def skill_to_dict(skill: CanonicalSkill) -> dict[str, Any]:
    """将 CanonicalSkill 转换为字典.

    Args:
        skill: CanonicalSkill 实例

    Returns:
        字典表示
    """
    return skill.model_dump()


def skill_to_json(skill: CanonicalSkill, indent: int = 2) -> str:
    """将 CanonicalSkill 转换为格式化的 JSON 字符串.

    Args:
        skill: CanonicalSkill 实例
        indent: JSON 缩进级别

    Returns:
        格式化的 JSON 字符串
    """
    return skill.model_dump_json(indent=indent)


def save_skill_file(skill: CanonicalSkill, file_path: Path) -> None:
    """将 CanonicalSkill 保存为 JSON 文件.

    Args:
        skill: CanonicalSkill 实例
        file_path: 保存路径
    """
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(skill_to_json(skill))
