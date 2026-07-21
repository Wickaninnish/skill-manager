"""EvolutionEngine — 进化引擎基础框架.

维护技能优化队列，接收高信号反馈（correction 类型），
当信号累积达到阈值时自动入队，为 Phase 5 DSPy 优化流水线提供输入。

设计原则：
- 独立 JSONL 队列持久化（data/usage/evolution_queue.jsonl）
- 内存信号累加器避免重复扫描
- 线程安全 + 模块级单例
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from skill_manager.usage.models import EvolutionQueueItem

logger = logging.getLogger(__name__)

# 默认配置（可环境变量覆盖）
DEFAULT_QUEUE_DIR = "data/usage"
DEFAULT_QUEUE_FILE = "evolution_queue.jsonl"
DEFAULT_SIGNAL_THRESHOLD = 3  # correction 次数阈值
DEFAULT_DAYS_THRESHOLD = 7  # 距首次 correction 天数阈值


@dataclass
class _SkillSignal:
    """Per-skill 进化信号内存累加器."""

    skill_id: str
    correction_count: int = 0
    first_correction_at: float = 0.0
    last_correction_at: float = 0.0
    enqueued: bool = False


class EvolutionEngine:
    """进化引擎 — 优化队列管理.

    接收 correction 类型反馈，累积信号，达到阈值时自动入队。
    队列持久化到独立 JSONL 文件。
    """

    def __init__(
        self,
        classifier: Optional[object] = None,
        queue_dir: str | Path | None = None,
        signal_threshold: int | None = None,
        days_threshold: int | None = None,
    ) -> None:
        """初始化进化引擎.

        Args:
            classifier: FeedbackClassifier 实例（默认使用全局单例）
            queue_dir: 队列目录（默认从 SKILL_EVOLUTION_QUEUE_DIR 环境变量读取）
            signal_threshold: correction 次数阈值（默认 3）
            days_threshold: 天数阈值（默认 7）
        """
        if classifier is None:
            from skill_manager.usage.classifier import get_feedback_classifier

            classifier = get_feedback_classifier()

        self._classifier = classifier
        self._lock = threading.Lock()

        # 队列目录
        if queue_dir is None:
            queue_dir = os.environ.get("SKILL_EVOLUTION_QUEUE_DIR", DEFAULT_QUEUE_DIR)
        self._queue_dir = Path(queue_dir)
        self._queue_path = self._queue_dir / DEFAULT_QUEUE_FILE

        # 阈值配置
        self._signal_threshold = self._resolve_int_param(
            signal_threshold,
            "SKILL_EVOLUTION_SIGNAL_THRESHOLD",
            DEFAULT_SIGNAL_THRESHOLD,
        )
        self._days_threshold = self._resolve_int_param(
            days_threshold,
            "SKILL_EVOLUTION_DAYS_THRESHOLD",
            DEFAULT_DAYS_THRESHOLD,
        )

        # 内存信号累加器
        self._signals: dict[str, _SkillSignal] = {}

        # 确保队列目录存在
        self._queue_dir.mkdir(parents=True, exist_ok=True)

        # 启动时加载已有队列（去重依据）
        self._queued_ids: set[str] = self._load_queued_ids()

    # ---- 公开 API ----

    def ingest(self, skill_id: str, feedback_type: str) -> bool:
        """接收反馈信号.

        若 feedback_type == "correction"，更新信号累加器；
        达到阈值则自动入队。

        Args:
            skill_id: 技能 ID
            feedback_type: 反馈类型

        Returns:
            True 如果此次 ingest 触发了入队
        """
        if feedback_type != "correction":
            return False

        with self._lock:
            now = datetime.now(timezone.utc).timestamp()

            if skill_id not in self._signals:
                self._signals[skill_id] = _SkillSignal(
                    skill_id=skill_id,
                    correction_count=1,
                    first_correction_at=now,
                    last_correction_at=now,
                )
            else:
                sig = self._signals[skill_id]
                sig.correction_count += 1
                sig.last_correction_at = now
                if sig.first_correction_at == 0.0:
                    sig.first_correction_at = now

            # 检查是否已入队（去重）
            if skill_id in self._queued_ids:
                return False

            sig = self._signals[skill_id]
            if self._should_trigger(sig):
                self._enqueue(skill_id, sig)
                return True

        return False

    def check_and_enqueue(self) -> int:
        """扫描 classifier 结果，将满足条件的技能入队.

        用于 CLI 手动触发或定期巡检。

        Returns:
            本次新增入队的技能数量
        """
        # 刷新 classifier 缓存以获取最新数据
        self._classifier.invalidate()
        feedback_map = self._classifier.classify_all()

        enqueued_count = 0
        now = datetime.now(timezone.utc).timestamp()

        with self._lock:
            for skill_id, agg in feedback_map.items():
                if skill_id in self._queued_ids:
                    continue

                if agg.correction_count >= self._signal_threshold:
                    # 更新或创建信号
                    if skill_id not in self._signals:
                        self._signals[skill_id] = _SkillSignal(
                            skill_id=skill_id,
                            correction_count=agg.correction_count,
                            first_correction_at=agg.last_correction_at,
                            last_correction_at=agg.last_correction_at,
                        )
                    else:
                        sig = self._signals[skill_id]
                        sig.correction_count = agg.correction_count
                        if agg.last_correction_at > 0:
                            sig.last_correction_at = agg.last_correction_at
                            if sig.first_correction_at == 0.0:
                                sig.first_correction_at = agg.last_correction_at

                    self._enqueue(skill_id, self._signals[skill_id])
                    enqueued_count += 1

        return enqueued_count

    def get_queue(self) -> list[EvolutionQueueItem]:
        """获取待优化队列.

        Returns:
            status="pending" 的队列项列表（按入队时间升序）
        """
        items: list[EvolutionQueueItem] = []
        now = datetime.now(timezone.utc).timestamp()

        if not self._queue_path.exists():
            return items

        try:
            with open(self._queue_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue

                    if entry.get("status") == "pending":
                        skill_id = entry.get("skill_id", "")
                        # 过滤已 dequeue 的条目（_queued_ids 中不存在 = 已完成）
                        if skill_id not in self._queued_ids:
                            continue
                        items.append(EvolutionQueueItem(
                            skill_id=skill_id,
                            correction_count=entry.get("correction_count", 0),
                            first_correction_at=entry.get("first_correction_at", ""),
                            enqueued_at=entry.get("enqueued_at", ""),
                            status="pending",
                        ))
        except OSError as e:
            logger.error("Failed to read evolution queue: %s", e)

        return items

    def dequeue(self, skill_id: str) -> bool:
        """将技能移出活跃队列（标记为 completed）.

        Args:
            skill_id: 技能 ID

        Returns:
            True 如果成功标记
        """
        with self._lock:
            if skill_id not in self._queued_ids:
                return False

            # 追加一条 completed 记录
            entry: EvolutionQueueItem = {
                "skill_id": skill_id,
                "correction_count": (
                    self._signals[skill_id].correction_count
                    if skill_id in self._signals
                    else 0
                ),
                "first_correction_at": "",
                "enqueued_at": datetime.now(timezone.utc).isoformat(),
                "status": "completed",
            }

            try:
                with open(self._queue_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    f.flush()
            except OSError as e:
                logger.error("Failed to dequeue skill %s: %s", skill_id, e)
                return False

            self._queued_ids.discard(skill_id)
            if skill_id in self._signals:
                self._signals[skill_id].enqueued = False

            logger.info("Dequeued skill: %s", skill_id)
            return True

    # ---- 内部方法 ----

    def _should_trigger(self, sig: _SkillSignal) -> bool:
        """判断是否达到入队触发条件.

        条件1: correction_count >= signal_threshold
        条件2: correction_count >= 1 且距首次 correction >= days_threshold

        Args:
            sig: 技能信号累加器

        Returns:
            True 如果应入队
        """
        if sig.correction_count >= self._signal_threshold:
            return True

        if sig.correction_count >= 1 and sig.first_correction_at > 0:
            now = datetime.now(timezone.utc).timestamp()
            days_elapsed = (now - sig.first_correction_at) / 86400.0
            if days_elapsed >= self._days_threshold:
                return True

        return False

    def _enqueue(self, skill_id: str, sig: _SkillSignal) -> None:
        """执行入队操作（调用方持有锁）.

        Args:
            skill_id: 技能 ID
            sig: 技能信号累加器
        """
        now_iso = datetime.now(timezone.utc).isoformat()
        first_iso = ""
        if sig.first_correction_at > 0:
            first_iso = datetime.fromtimestamp(
                sig.first_correction_at, tz=timezone.utc
            ).isoformat()

        entry: EvolutionQueueItem = {
            "skill_id": skill_id,
            "correction_count": sig.correction_count,
            "first_correction_at": first_iso,
            "enqueued_at": now_iso,
            "status": "pending",
        }

        try:
            with open(self._queue_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
        except OSError as e:
            logger.error("Failed to enqueue skill %s: %s", skill_id, e)
            return

        sig.enqueued = True
        self._queued_ids.add(skill_id)
        logger.info(
            "Enqueued skill for optimization: %s (corrections=%d)",
            skill_id,
            sig.correction_count,
        )
        
        try:
            from skill_manager.scheduler import SkillDaemon
            SkillDaemon.signal_optimize()
        except Exception as e:
            logger.error("Failed to signal daemon for optimization: %s", e)

    def _load_queued_ids(self) -> set[str]:
        """启动时扫描队列文件，加载已入队 skill_id 集合.

        Returns:
            所有 status="pending" 的 skill_id 集合
        """
        queued: set[str] = set()
        if not self._queue_path.exists():
            return queued

        try:
            with open(self._queue_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue
                    skill_id = entry.get("skill_id", "")
                    if entry.get("status") == "pending":
                        queued.add(skill_id)
                    elif entry.get("status") == "completed":
                        # JSONL is an event log: a later completion supersedes
                        # the earlier pending record across process restarts.
                        queued.discard(skill_id)
        except OSError as e:
            logger.error("Failed to load evolution queue: %s", e)

        return queued

    @staticmethod
    def _resolve_int_param(
        explicit: int | None,
        env_key: str,
        default: int,
    ) -> int:
        """解析整数配置参数：显式值 > 环境变量 > 默认值."""
        if explicit is not None:
            return explicit
        env_val = os.environ.get(env_key)
        if env_val is not None:
            try:
                return int(env_val)
            except ValueError:
                logger.warning(
                    "Invalid env %s=%s, using default %d",
                    env_key,
                    env_val,
                    default,
                )
        return default


# ============================================================
# 模块级单例
# ============================================================

_evolution_engine_instance: Optional[EvolutionEngine] = None
_engine_lock = threading.Lock()


def get_evolution_engine(
    classifier: Optional[object] = None,
    queue_dir: str | Path | None = None,
) -> EvolutionEngine:
    """获取全局 EvolutionEngine 单例.

    Args:
        classifier: FeedbackClassifier 实例（仅在首次创建时使用）
        queue_dir: 队列目录（仅在首次创建时使用）

    Returns:
        全局唯一的 EvolutionEngine 实例
    """
    global _evolution_engine_instance
    if _evolution_engine_instance is None:
        with _engine_lock:
            if _evolution_engine_instance is None:
                _evolution_engine_instance = EvolutionEngine(
                    classifier=classifier,
                    queue_dir=queue_dir,
                )
    return _evolution_engine_instance
