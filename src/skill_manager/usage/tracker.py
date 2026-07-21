"""UsageTracker — 技能使用事件追踪器.

负责：
1. 以 JSON Lines 格式追加写入使用日志（data/usage/usage_log.jsonl）
2. 启动时一次性扫描日志构建内存聚合缓存（UsageAggregate）
3. 提供按 skill_id 查询聚合数据、全量聚合数据的接口

设计原则：
- 追加写入 + 立即 flush，单进程安全
- 内存聚合避免每次评分重复扫描文件
- 损坏日志行跳过 + warning，不抛异常
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from skill_manager.usage.models import UsageAggregate

logger = logging.getLogger(__name__)

DEFAULT_LOG_DIR = "data/usage"
DEFAULT_LOG_FILE = "usage_log.jsonl"


class UsageTracker:
    """技能使用事件追踪器.

    每次 record() 追加一行 JSON 到日志文件，同时更新内存聚合缓存。
    """

    def __init__(self, log_dir: str | Path | None = None) -> None:
        """初始化追踪器.

        Args:
            log_dir: 日志目录路径（默认从环境变量 USAGE_LOG_DIR 读取，
                     回退到 data/usage）
        """
        if log_dir is None:
            log_dir = os.environ.get("SKILL_USAGE_LOG_DIR", DEFAULT_LOG_DIR)

        self._log_dir = Path(log_dir)
        self._log_path = self._log_dir / DEFAULT_LOG_FILE
        self._lock = threading.Lock()
        self._aggregates: dict[str, UsageAggregate] = {}

        # 确保日志目录存在
        self._log_dir.mkdir(parents=True, exist_ok=True)
        # 一次性扫描构建内存聚合
        self._scan_log()

    # ---- 公开 API ----

    def record(
        self,
        skill_id: str,
        success: bool = True,
        feedback_type: str = "unknown",
    ) -> None:
        """记录一次技能使用事件.

        追加一行 JSON 到 usage_log.jsonl，线程安全。

        Args:
            skill_id: 技能 ID（如 "codex:vercel-deploy"）
            success: 调用是否成功
            feedback_type: 反馈类型（unknown/rephrase/correction/clarification）
        """
        now_iso = datetime.now(timezone.utc).isoformat()
        entry: dict[str, object] = {
            "skill_id": skill_id,
            "timestamp": now_iso,
            "success": success,
            "feedback_type": feedback_type,
        }

        # 写入日志文件 + 更新内存聚合（线程安全）
        with self._lock:
            try:
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    f.flush()
            except OSError as e:
                logger.error("Failed to write usage log: %s", e)
                return

            self._update_aggregate(skill_id, success, now_iso)

    def get_aggregate(self, skill_id: str) -> Optional[UsageAggregate]:
        """获取指定技能的聚合使用摘要.

        Args:
            skill_id: 技能 ID

        Returns:
            UsageAggregate 或 None（该技能无使用记录）
        """
        return self._aggregates.get(skill_id)

    def get_all_aggregates(self) -> dict[str, UsageAggregate]:
        """获取所有技能的聚合使用摘要.

        Returns:
            {skill_id: UsageAggregate} 字典
        """
        return dict(self._aggregates)

    def get_total_entries(self) -> int:
        """获取日志总条目数.

        Returns:
            所有技能使用次数之和
        """
        return sum(agg.total_count for agg in self._aggregates.values())

    def reload(self) -> None:
        """重新扫描日志文件，刷新内存聚合缓存.

        用于外部进程写入日志后的同步场景。
        """
        with self._lock:
            self._aggregates.clear()
            self._scan_log()

    # ---- 内部方法 ----

    def _scan_log(self) -> None:
        """一次性扫描 JSONL 文件，构建内存聚合字典.

        损坏行跳过并记录 warning，不抛异常。
        """
        if not self._log_path.exists():
            logger.info("Usage log file not found, starting fresh: %s", self._log_path)
            return

        try:
            with open(self._log_path, "r", encoding="utf-8") as f:
                for line_num, line in enumerate(f, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue

                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        logger.warning(
                            "Skipping corrupted line %d in %s",
                            line_num,
                            self._log_path,
                        )
                        continue

                    skill_id = entry.get("skill_id", "")
                    if not skill_id:
                        logger.warning(
                            "Skipping line %d: missing skill_id", line_num
                        )
                        continue

                    success = entry.get("success", True)
                    timestamp = entry.get("timestamp", "")

                    self._update_aggregate(skill_id, success, timestamp)

        except OSError as e:
            logger.error("Failed to read usage log: %s", e)

        logger.info(
            "Scanned usage log: %d skills, %d total entries",
            len(self._aggregates),
            self.get_total_entries(),
        )

    def _update_aggregate(
        self,
        skill_id: str,
        success: bool,
        timestamp: str,
    ) -> None:
        """更新内存中的聚合摘要.

        Args:
            skill_id: 技能 ID
            success: 是否成功
            timestamp: ISO 8601 时间戳字符串
        """
        # 解析时间戳 → epoch
        try:
            ts_dt = datetime.fromisoformat(timestamp)
            ts_epoch = ts_dt.timestamp()
        except (ValueError, TypeError):
            ts_epoch = datetime.now(timezone.utc).timestamp()

        if skill_id not in self._aggregates:
            self._aggregates[skill_id] = UsageAggregate(
                skill_id=skill_id,
                total_count=1,
                success_count=1 if success else 0,
                first_used_at=ts_epoch,
                last_used_at=ts_epoch,
            )
        else:
            agg = self._aggregates[skill_id]
            agg.total_count += 1
            if success:
                agg.success_count += 1
            if ts_epoch < agg.first_used_at or agg.first_used_at == 0:
                agg.first_used_at = ts_epoch
            if ts_epoch > agg.last_used_at:
                if agg.last_used_at > 0:
                    interval = ts_epoch - agg.last_used_at
                    agg.intervals.append(interval)
                agg.last_used_at = ts_epoch


# ============================================================
# 模块级单例
# ============================================================

_usage_tracker_instance: Optional[UsageTracker] = None
_tracker_lock = threading.Lock()


def get_usage_tracker(log_dir: str | Path | None = None) -> UsageTracker:
    """获取全局 UsageTracker 单例.

    Args:
        log_dir: 日志目录（仅在首次创建时使用，后续调用忽略）

    Returns:
        全局唯一的 UsageTracker 实例
    """
    global _usage_tracker_instance
    if _usage_tracker_instance is None:
        with _tracker_lock:
            if _usage_tracker_instance is None:
                _usage_tracker_instance = UsageTracker(log_dir=log_dir)
    return _usage_tracker_instance
