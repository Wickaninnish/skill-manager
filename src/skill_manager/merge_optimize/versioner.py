"""VersionManager — 技能版本管理器.

提供不可变版本历史：追加写入 versions.jsonl 完整快照，
支持版本查询、回滚、和版本号递增。

设计原则：
- JSONL 追加写入（兼容现有模式）
- metadata._sm_version 追踪版本号（_sm_ 前缀防冲突）
- 线程安全 + 模块级单例
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.models import VersionRecord

logger = logging.getLogger(__name__)

DEFAULT_HISTORY_DIR = "data/versions"
DEFAULT_HISTORY_FILE = "versions.jsonl"
_SM_VERSION_KEY = "_sm_version"
_SM_PARENT_KEY = "_sm_parent_version"


class VersionManager:
    """技能版本管理器.

    使用方式:
        vm = VersionManager()
        new_ver = vm.archive(skill, reason="pre-optimize")
        history = vm.get_history("codex:test")
        old = vm.rollback("codex:test", to_version=1)
    """

    def __init__(self, history_dir: str | Path | None = None) -> None:
        """初始化版本管理器.

        Args:
            history_dir: 历史目录（默认 data/versions）
        """
        if history_dir is None:
            history_dir = os.environ.get(
                "SKILL_VERSION_HISTORY_DIR", DEFAULT_HISTORY_DIR
            )
        self._history_dir = Path(history_dir)
        self._history_path = self._history_dir / DEFAULT_HISTORY_FILE
        self._lock = threading.Lock()

        self._history_dir.mkdir(parents=True, exist_ok=True)

    # ---- 公开 API ----

    def archive(
        self,
        skill: CanonicalSkill,
        reason: str = "archive",
        parent_version: int | None = None,
    ) -> int:
        """归档当前技能为不可变版本.

        读取当前版本号 → 递增 → 写入 JSONL 快照 → 更新 skill.metadata。

        Args:
            skill: CanonicalSkill 实例
            reason: 归档原因
            parent_version: 父版本号（回滚时使用）

        Returns:
            新版本号
        """
        with self._lock:
            current_ver = self._read_version(skill)
            new_ver = current_ver + 1

            # 写入快照
            snapshot = skill.model_dump_json()
            now = datetime.now(timezone.utc).isoformat()
            record: VersionRecord = {
                "skill_id": skill.id,
                "version_num": new_ver,
                "snapshot_json": snapshot,
                "created_at": now,
                "reason": reason,
                "parent_version": parent_version,
            }

            try:
                with open(self._history_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                    f.flush()
            except OSError as e:
                logger.error(
                    "Failed to archive version for %s: %s", skill.id, e
                )
                raise

            # 更新 metadata
            skill.metadata[_SM_VERSION_KEY] = new_ver
            if parent_version is not None:
                skill.metadata[_SM_PARENT_KEY] = parent_version

            logger.info(
                "Archived %s v%d: %s", skill.id, new_ver, reason
            )
            return new_ver

    def get_history(self, skill_id: str) -> list[VersionRecord]:
        """获取指定技能的完整版本链.

        Args:
            skill_id: 技能 ID

        Returns:
            版本记录列表（按版本号升序）
        """
        records: list[VersionRecord] = []
        if not self._history_path.exists():
            return records

        try:
            with open(self._history_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue

                    if entry.get("skill_id") == skill_id:
                        records.append(VersionRecord(
                            skill_id=entry.get("skill_id", ""),
                            version_num=entry.get("version_num", 0),
                            snapshot_json=entry.get("snapshot_json", ""),
                            created_at=entry.get("created_at", ""),
                            reason=entry.get("reason", ""),
                            parent_version=entry.get("parent_version"),
                        ))
        except OSError as e:
            logger.error("Failed to read version history: %s", e)

        records.sort(key=lambda r: r.get("version_num", 0))
        return records

    def get_version(
        self, skill_id: str, version_num: int
    ) -> CanonicalSkill | None:
        """从快照还原指定版本的 CanonicalSkill.

        Args:
            skill_id: 技能 ID
            version_num: 目标版本号

        Returns:
            CanonicalSkill 实例，或 None
        """
        history = self.get_history(skill_id)
        for record in history:
            if record.get("version_num") == version_num:
                try:
                    return CanonicalSkill.model_validate_json(
                        record.get("snapshot_json", "{}")
                    )
                except Exception as e:
                    logger.error(
                        "Failed to restore %s v%d: %s",
                        skill_id, version_num, e,
                    )
                    return None
        return None

    def rollback(
        self, skill_id: str, to_version: int
    ) -> CanonicalSkill | None:
        """回滚技能到指定版本.

        归档当前版本（reason="pre-rollback"），
        激活目标版本，返回还原后的 CanonicalSkill。

        Args:
            skill_id: 技能 ID
            to_version: 目标版本号

        Returns:
            还原后的 CanonicalSkill，或 None（目标版本不存在）
        """
        target = self.get_version(skill_id, to_version)
        if target is None:
            logger.warning(
                "Rollback target not found: %s v%d", skill_id, to_version
            )
            return None

        # 归档当前（保留回滚前的状态）
        try:
            from skill_manager.skill.registry import get_skill_registry

            registry = get_skill_registry()
            current = registry.get_by_id(skill_id)
            if current is not None:
                self.archive(current, reason="pre-rollback")
        except Exception as e:
            logger.warning("Failed to archive before rollback: %s", e)

        # 激活目标版本
        target.metadata[_SM_VERSION_KEY] = to_version
        logger.info(
            "Rolled back %s to v%d", skill_id, to_version
        )
        return target

    def bump_version(self, skill: CanonicalSkill) -> CanonicalSkill:
        """递增技能版本号（不归档）.

        用于合并/优化后在内存中标记新版本。

        Args:
            skill: CanonicalSkill 实例

        Returns:
            更新后的 CanonicalSkill（同一实例）
        """
        current = self._read_version(skill)
        new_ver = current + 1
        skill.metadata[_SM_VERSION_KEY] = new_ver
        return skill

    # ---- 内部方法 ----

    @staticmethod
    def _read_version(skill: CanonicalSkill) -> int:
        """从 metadata 读取当前版本号."""
        raw = skill.metadata.get(_SM_VERSION_KEY, 0)
        try:
            return int(raw)  # type: ignore[arg-type]
        except (ValueError, TypeError):
            return 0


# ============================================================
# 模块级单例
# ============================================================

_version_manager_instance: Optional[VersionManager] = None
_versioner_lock = threading.Lock()


def get_version_manager(
    history_dir: str | Path | None = None,
) -> VersionManager:
    """获取全局 VersionManager 单例.

    Args:
        history_dir: 历史目录（仅在首次创建时使用）

    Returns:
        全局唯一的 VersionManager 实例
    """
    global _version_manager_instance
    if _version_manager_instance is None:
        with _versioner_lock:
            if _version_manager_instance is None:
                _version_manager_instance = VersionManager(
                    history_dir=history_dir
                )
    return _version_manager_instance
