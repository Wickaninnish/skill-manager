"""技能挖掘器 — 从使用日志发现高频技能候选.

纯规则实现（正则 + 频率统计），零 LLM 依赖。
复用 FeedbackClassifier 的 JSONL 扫描模式，
从 usage_log.jsonl 中统计高频 skill_id，生成候选技能。

设计原则：
- 零外部依赖
- 容错优先（JSONL 损坏行跳过、文件不存在静默返回）
- 模块级单例
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_OUTPUT_DIR = "data/skills/_candidates"
DEFAULT_DAYS = 30
DEFAULT_MIN_FREQ = 3


@dataclass
class _SkillCandidate:
    skill_id: str
    count: int
    first_seen_at: float
    last_seen_at: float


class SkillMiner:
    """使用日志技能挖掘器.

    扫描 usage_log.jsonl，按时间窗口 + 频率阈值筛选高频技能，
    生成 CanonicalSkill 候选并持久化到 data/skills/_candidates/。

    使用方式:
        miner = SkillMiner()
        candidates = miner.scan()
        count = miner.persist(candidates)
    """

    def __init__(
        self,
        tracker: Optional[object] = None,
        registry: Optional[object] = None,
        output_dir: str | Path | None = None,
        days: int | None = None,
        min_freq: int | None = None,
    ) -> None:
        """初始化挖掘器.

        Args:
            tracker: UsageTracker 实例（默认全局单例）
            registry: SkillRegistry 实例（默认全局单例）
            output_dir: 候选技能输出目录（默认 data/skills/_candidates）
            days: 统计窗口天数（默认 30）
            min_freq: 最低出现次数（默认 3）
        """
        if tracker is None:
            from skill_manager.usage.tracker import get_usage_tracker
            tracker = get_usage_tracker()
        if registry is None:
            from skill_manager.skill.registry import get_skill_registry
            registry = get_skill_registry()

        self._tracker = tracker
        self._registry = registry
        self._lock = threading.Lock()

        if output_dir is None:
            output_dir = os.environ.get("SKILL_MINER_OUTPUT_DIR", DEFAULT_OUTPUT_DIR)
        self._output_dir = Path(output_dir)

        self._days = days or int(
            os.environ.get("SKILL_MINER_DAYS", str(DEFAULT_DAYS))
        )
        self._min_freq = min_freq or int(
            os.environ.get("SKILL_MINER_MIN_FREQ", str(DEFAULT_MIN_FREQ))
        )

    # ---- 公开 API ----

    def scan(self) -> list[object]:
        """扫描使用日志，返回候选 CanonicalSkill 列表.

        Returns:
            符合条件的候选技能列表（可能为空）
        """
        from skill_manager.domain.canonical import CanonicalSkill

        candidates = self._scan_log()
        if not candidates:
            return []

        results: list[CanonicalSkill] = []
        for cand in candidates:
            skill = self._build_candidate(cand)
            if skill is not None:
                results.append(skill)

        logger.info(
            "Skill miner: %d candidates found (%dd window, min_freq=%d)",
            len(results), self._days, self._min_freq,
        )
        return results

    def persist(self, candidates: list[object]) -> int:
        """将候选技能持久化到文件.

        Args:
            candidates: CanonicalSkill 列表

        Returns:
            成功写入的文件数量
        """
        if not candidates:
            return 0

        from skill_manager.adapters.registry import get_adapter_registry

        adapter_registry = get_adapter_registry()
        self._output_dir.mkdir(parents=True, exist_ok=True)
        count = 0

        for skill in candidates:
            try:
                safe_id = skill.id.replace(":", "_").replace("\\", "_").replace("/", "_")
                dest_path = self._output_dir / f"{safe_id}.md"
                serialized = adapter_registry.serialize_skill(skill, "codex")
                dest_path.write_text(serialized, encoding="utf-8")
                count += 1
            except Exception:
                logger.warning("Failed to persist candidate: %s", getattr(skill, "id", "?"))
                continue

        logger.info("Skill miner: persisted %d candidates to %s", count, self._output_dir)
        return count

    # ---- 内部方法 ----

    def _scan_log(self) -> list[_SkillCandidate]:
        """扫描 JSONL 日志，统计 skill_id 频率."""
        log_path = self._tracker._log_path
        if not log_path.exists():
            logger.debug("Usage log not found: %s", log_path)
            return []

        now = datetime.now(timezone.utc).timestamp()
        cutoff = now - self._days * 86400
        counter: dict[str, _SkillCandidate] = {}

        try:
            with open(log_path, "r", encoding="utf-8") as f:
                for line_num, line in enumerate(f, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        logger.warning("Skipping corrupted line %d", line_num)
                        continue

                    skill_id = entry.get("skill_id", "")
                    if not skill_id:
                        continue

                    ts = self._parse_timestamp(entry.get("timestamp", ""))
                    if ts < cutoff:
                        continue

                    if skill_id not in counter:
                        counter[skill_id] = _SkillCandidate(
                            skill_id=skill_id,
                            count=1,
                            first_seen_at=ts,
                            last_seen_at=ts,
                        )
                    else:
                        c = counter[skill_id]
                        c.count += 1
                        c.last_seen_at = max(c.last_seen_at, ts)
                        if ts < c.first_seen_at:
                            c.first_seen_at = ts

        except OSError as e:
            logger.error("Failed to read usage log: %s", e)
            return []

        return [
            c for c in counter.values()
            if c.count >= self._min_freq
        ]

    def _build_candidate(self, cand: _SkillCandidate) -> object | None:
        """从候选信息构建 CanonicalSkill."""
        from skill_manager.domain.canonical import CanonicalSkill

        # 查注册表，复用已有技能信息
        existing = self._registry.get_by_id(cand.skill_id)
        if existing is not None:
            skill = existing.model_copy(deep=True)
        else:
            # 新技能：从 skill_id 提取 name
            name = cand.skill_id.split(":", 1)[-1].replace("-", " ").title()
            skill = CanonicalSkill(
                id=cand.skill_id,
                name=name,
                description=f"高频使用技能（{self._days}天内出现{cand.count}次，待人工完善）",
                instructions="[AUTO-MINED] 高频使用技能，待人工完善指令。",
                source_format="codex",
                source_path="",
            )

        # 注入 mining metadata
        skill.metadata["_sm_candidate"] = True
        skill.metadata["_sm_source"] = "auto_mined"
        skill.metadata["_sm_freq"] = cand.count
        skill.metadata["_sm_days_window"] = self._days
        skill.metadata["_sm_first_seen"] = datetime.fromtimestamp(
            cand.first_seen_at, tz=timezone.utc
        ).isoformat()
        skill.metadata["_sm_last_seen"] = datetime.fromtimestamp(
            cand.last_seen_at, tz=timezone.utc
        ).isoformat()

        return skill

    @staticmethod
    def _parse_timestamp(ts_str: str) -> float:
        """将 ISO 8601 时间戳转换为 epoch."""
        try:
            return datetime.fromisoformat(ts_str).timestamp()
        except (ValueError, TypeError):
            return 0.0


# ============================================================
# 模块级单例
# ============================================================

_miner_instance: Optional[SkillMiner] = None
_miner_lock = threading.Lock()


def get_skill_miner(
    tracker: Optional[object] = None,
    registry: Optional[object] = None,
    output_dir: str | Path | None = None,
    days: int | None = None,
    min_freq: int | None = None,
) -> SkillMiner:
    """获取全局 SkillMiner 单例."""
    global _miner_instance
    if _miner_instance is None:
        with _miner_lock:
            if _miner_instance is None:
                _miner_instance = SkillMiner(
                    tracker=tracker,
                    registry=registry,
                    output_dir=output_dir,
                    days=days,
                    min_freq=min_freq,
                )
    return _miner_instance
