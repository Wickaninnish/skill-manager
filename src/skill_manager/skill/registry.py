"""SkillRegistry — 技能注册表.

全局管理所有已加载的技能，支持多索引查询、全文搜索、统计。
借鉴 PersonaRevive 的 SkillRegistry 模式。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.skill.loader import SkillLoader

logger = logging.getLogger(__name__)


class SkillRegistry:
    """全局技能注册表.

    提供技能的注册、查询、搜索、统计功能。
    支持热重载（通过 SkillLoader 的 mtime 检测）。
    """

    def __init__(self, loader: Optional[SkillLoader] = None) -> None:
        """初始化注册表.

        Args:
            loader: SkillLoader 实例（默认创建新实例）
        """
        self._loader = loader or SkillLoader()
        self._skills_by_id: dict[str, CanonicalSkill] = {}
        self._skills_by_name: dict[str, CanonicalSkill] = {}
        self._skills_by_format: dict[str, list[CanonicalSkill]] = defaultdict(list)
        self._loaded = False

    @property
    def loader(self) -> SkillLoader:
        """获取关联的 SkillLoader."""
        return self._loader

    def _ensure_loaded(self) -> None:
        """确保技能已加载."""
        if not self._loaded:
            self.reload()

    def reload(self) -> None:
        """重新加载所有技能（从默认 skills 目录）."""
        self._skills_by_id.clear()
        self._skills_by_name.clear()
        self._skills_by_format.clear()

        from skill_manager.skill.managed_root import (
            ManagedRootStore,
            ManagedSkillStateStore,
        )

        self._loader.invalidate_cache()
        root_store = ManagedRootStore()
        managed = root_store.get_active()
        if managed is not None and managed.path.exists():
            skills = self._loader.load_dir(
                managed.path,
                recursive=managed.recursive,
                format_name=managed.platform,
            )
            ManagedSkillStateStore().apply(skills, managed.id)
            for skill in skills:
                self._register(skill)
        elif not root_store.is_configured():
            default_dir = Path("data/skills")
            if default_dir.exists():
                skills = self._loader.load_dir(default_dir)
                for skill in skills:
                    self._register(skill)
            else:
                logger.info("Skills directory not found: %s", default_dir)
        else:
            logger.info("No active managed platform root")

        self._loaded = True
        logger.info("Registry loaded: %d skills", len(self._skills_by_id))

    def _register(self, skill: CanonicalSkill) -> None:
        """注册一个技能到注册表.

        Args:
            skill: CanonicalSkill 实例
        """
        # Replacing an existing ID must also remove the old secondary-index
        # entries.  Otherwise repeated imports make format/name lookups grow
        # duplicate rows even though the primary ID index contains one skill.
        old = self._skills_by_id.get(skill.id)
        if old is not None:
            if self._skills_by_name.get(old.name) is old:
                self._skills_by_name.pop(old.name, None)
            bucket = self._skills_by_format.get(old.source_format, [])
            self._skills_by_format[old.source_format] = [
                item for item in bucket if item.id != old.id
            ]
            if not self._skills_by_format[old.source_format]:
                self._skills_by_format.pop(old.source_format, None)

        self._skills_by_id[skill.id] = skill
        self._skills_by_name[skill.name] = skill
        self._skills_by_format[skill.source_format].append(skill)

    def add_skill(self, skill: CanonicalSkill) -> None:
        """手动添加一个技能（覆盖同 ID 已有技能）.

        Args:
            skill: CanonicalSkill 实例
        """
        self._register(skill)
        self._loaded = True  # 手动添加后标记为已加载，避免后续 _ensure_loaded 触发 reload 清空
        logger.info("Added skill: %s (%s)", skill.name, skill.id)

    def get_by_id(self, skill_id: str) -> Optional[CanonicalSkill]:
        """按 ID 查找技能.

        Args:
            skill_id: 技能 ID（如 'codex:vercel-deploy'）

        Returns:
            CanonicalSkill 实例，或 None
        """
        self._ensure_loaded()
        return self._skills_by_id.get(skill_id)

    def get_by_name(self, name: str) -> Optional[CanonicalSkill]:
        """按名称查找技能（精确匹配）.

        Args:
            name: 技能名称

        Returns:
            CanonicalSkill 实例，或 None
        """
        self._ensure_loaded()
        return self._skills_by_name.get(name)

    def get_by_format(self, format_name: str) -> list[CanonicalSkill]:
        """按来源格式查找技能.

        Args:
            format_name: 格式名称（codex/chatgpt/qoder/cursor/claude/copilot）

        Returns:
            该格式的所有 CanonicalSkill 列表
        """
        self._ensure_loaded()
        return self._skills_by_format.get(format_name, [])

    def search(self, query: str) -> list[CanonicalSkill]:
        """全文搜索技能.

        搜索范围：name、description、triggers、instructions（首 500 字符）。

        Args:
            query: 搜索关键词

        Returns:
            匹配的 CanonicalSkill 列表（按匹配度降序）
        """
        self._ensure_loaded()
        query_lower = query.lower()
        results: list[CanonicalSkill] = []
        seen_ids: set[str] = set()

        for skill in self._skills_by_id.values():
            if skill.id in seen_ids:
                continue

            # 检查各字段
            match_score = 0
            if query_lower in skill.name.lower():
                match_score += 10
            if query_lower in skill.description.lower():
                match_score += 5
            if any(query_lower in t.lower() for t in skill.triggers):
                match_score += 3
            if query_lower in skill.instructions[:500].lower():
                match_score += 1

            if match_score > 0:
                results.append(skill)
                seen_ids.add(skill.id)

        # 按匹配度降序排列
        results.sort(key=lambda s: (
            10 if query_lower in s.name.lower() else 0,
            5 if query_lower in s.description.lower() else 0,
        ), reverse=True)

        return results

    def list_all(self) -> list[CanonicalSkill]:
        """列出所有已注册的技能.

        Returns:
            所有 CanonicalSkill 列表
        """
        self._ensure_loaded()
        return list(self._skills_by_id.values())

    def list_formats(self) -> list[str]:
        """列出所有来源格式.

        Returns:
            格式名称列表
        """
        self._ensure_loaded()
        return list(self._skills_by_format.keys())

    def stats(self) -> dict[str, object]:
        """获取注册表统计信息.

        Returns:
            包含 total、by_format 等统计信息的字典
        """
        self._ensure_loaded()
        return {
            "total": len(self._skills_by_id),
            "by_format": {
                fmt: len(skills)
                for fmt, skills in self._skills_by_format.items()
            },
        }

    def count(self) -> int:
        """返回已注册技能数量."""
        self._ensure_loaded()
        return len(self._skills_by_id)

    def __len__(self) -> int:
        return self.count()

    def __repr__(self) -> str:
        self._ensure_loaded()
        return f"SkillRegistry(skills={len(self._skills_by_id)}, formats={list(self._skills_by_format.keys())})"


# ============================================================
# 模块级单例
# ============================================================

_registry_instance: Optional[SkillRegistry] = None


def get_skill_registry() -> SkillRegistry:
    """获取全局 SkillRegistry 单例."""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = SkillRegistry()
    return _registry_instance
