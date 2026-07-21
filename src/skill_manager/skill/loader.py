"""SkillLoader — 技能文件加载器.

负责从磁盘加载技能文件，自动检测格式、解析、验证。
借鉴 PersonaRevive 的 SkillLoader 模式，新增多格式支持。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from skill_manager.adapters.registry import AdapterRegistry, get_adapter_registry
from skill_manager.domain.canonical import CanonicalSkill

logger = logging.getLogger(__name__)

# 文件大小上限（防止解析超大文件导致内存溢出）
_MAX_FILE_SIZE_BYTES = 1_048_576  # 1 MB


def _matches_format_path(path: Path, format_name: str | None) -> bool:
    if format_name is None:
        return True
    name = path.name.lower()
    if format_name in {"codex", "claude", "qoder"}:
        return name == "skill.md"
    if format_name == "cursor":
        return path.suffix.lower() == ".mdc"
    if format_name == "copilot":
        return name == "copilot-instructions.md" or name.endswith(".instructions.md")
    if format_name == "chatgpt":
        return path.suffix.lower() == ".json"
    return False


class SkillLoader:
    """技能文件加载器.

    负责从磁盘加载技能文件，支持：
    - 单文件加载（自动检测格式）
    - 目录批量加载（容错：单文件失败不中断整体流程）
    - mtime 缓存（避免重复解析未变更的文件）
    """

    def __init__(
        self,
        registry: Optional[AdapterRegistry] = None,
    ) -> None:
        """初始化加载器.

        Args:
            registry: 适配器注册表实例（默认使用全局单例）
        """
        self._registry = registry or get_adapter_registry()
        # mtime 缓存: {file_path_str: (mtime, CanonicalSkill)}
        self._mtime_cache: dict[str, tuple[float, CanonicalSkill]] = {}

    def load_file(self, file_path: str | Path, format_name: str | None = None) -> CanonicalSkill:
        """加载单个技能文件.

        Args:
            file_path: 文件路径
            format_name: 显式指定格式（可选）

        Returns:
            CanonicalSkill 实例

        Raises:
            FileNotFoundError: 文件不存在
            ValueError: 格式无法检测
            AdapterParseError: 解析失败
        """
        path = Path(file_path)

        if not path.exists():
            raise FileNotFoundError(f"技能文件不存在: {path}")

        # 文件大小检查
        file_size = path.stat().st_size
        if file_size > _MAX_FILE_SIZE_BYTES:
            logger.warning(
                "技能文件过大 (%d bytes > %d bytes)，可能影响解析性能: %s",
                file_size,
                _MAX_FILE_SIZE_BYTES,
                path,
            )

        # mtime 缓存检查
        path_str = f"{path}::{format_name or 'auto'}"
        current_mtime = path.stat().st_mtime
        if path_str in self._mtime_cache:
            cached_mtime, cached_skill = self._mtime_cache[path_str]
            if cached_mtime == current_mtime:
                logger.debug("Cache hit: %s", path_str)
                return cached_skill

        # 解析
        skill = self._registry.parse_file(path, format_name=format_name)

        # 更新缓存
        self._mtime_cache[path_str] = (current_mtime, skill)
        logger.info("Loaded skill: %s (%s) from %s", skill.name, skill.id, path)

        return skill

    def load_dir(
        self,
        dir_path: str | Path,
        recursive: bool = True,
        format_name: str | None = None,
    ) -> list[CanonicalSkill]:
        """加载目录下所有技能文件.

        Args:
            dir_path: 目录路径
            recursive: 是否递归子目录

        Returns:
            成功加载的 CanonicalSkill 列表（失败的文件被跳过并记录日志）
        """
        path = Path(dir_path)

        if not path.exists():
            logger.warning("技能目录不存在: %s", path)
            return []

        if not path.is_dir():
            raise NotADirectoryError(f"不是目录: {path}")

        # 扫描技能文件
        glob_pattern = "**/*" if recursive else "*"
        all_files = list(path.glob(glob_pattern))

        skills: list[CanonicalSkill] = []
        success_count = 0
        error_count = 0

        for file_path in all_files:
            if not file_path.is_file():
                continue
            if not _matches_format_path(file_path, format_name):
                continue

            try:
                skill = self.load_file(file_path, format_name=format_name)
                skills.append(skill)
                success_count += 1
            except (ValueError, FileNotFoundError):
                # 非技能文件（格式无法识别 / 权限问题）— 静默跳过
                continue
            except Exception as e:
                error_count += 1
                logger.warning("Failed to load skill from %s: %s", file_path, e)

        logger.info(
            "Loaded %d skills from %s (%d succeeded, %d failed, %d skipped)",
            success_count,
            path,
            success_count,
            error_count,
            len(all_files) - success_count - error_count,
        )
        return skills

    def is_modified(self, file_path: str | Path) -> bool:
        """检查文件是否被修改（用于热重载）.

        Args:
            file_path: 文件路径

        Returns:
            文件是否被修改
        """
        path_str = f"{file_path}::auto"
        if path_str not in self._mtime_cache:
            return True
        try:
            current_mtime = Path(file_path).stat().st_mtime
            cached_mtime, _ = self._mtime_cache[path_str]
            return current_mtime > cached_mtime
        except OSError:
            return True

    def reload_if_modified(self, file_path: str | Path) -> Optional[CanonicalSkill]:
        """如果文件被修改则重新加载.

        Args:
            file_path: 文件路径

        Returns:
            重新加载的 CanonicalSkill，或 None（文件未修改）
        """
        if self.is_modified(file_path):
            try:
                return self.load_file(file_path)
            except Exception as e:
                logger.error("Failed to reload skill from %s: %s", file_path, e)
        return None

    def invalidate_cache(self, file_path: str | Path | None = None) -> None:
        """清除缓存.

        Args:
            file_path: 指定文件路径（为 None 则清除全部）
        """
        if file_path is None:
            self._mtime_cache.clear()
            logger.debug("Cleared all mtime cache")
        else:
            prefix = f"{file_path}::"
            for cache_key in list(self._mtime_cache):
                if cache_key.startswith(prefix):
                    self._mtime_cache.pop(cache_key, None)
            logger.debug("Cleared cache for: %s", file_path)
