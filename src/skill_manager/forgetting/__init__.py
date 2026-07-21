"""Phase 6: 遗忘引擎模块.

提供评分驱动的渐进式技能压缩与遗忘：
- ProgressiveSummarizer: 段落评分4层压缩
- ForgettingEngine: 决策+执行+恢复+审计

零新增硬依赖。所有操作可回溯、可恢复。
"""

from __future__ import annotations

from skill_manager.forgetting.models import (
    CompressionLayer,
    ForgettingDecision,
    ForgettingRecord,
    ForgettingReport,
)
from skill_manager.forgetting.engine import (
    ForgettingEngine,
    get_forgetting_engine,
)

__all__ = [
    "CompressionLayer",
    "ForgettingDecision",
    "ForgettingRecord",
    "ForgettingReport",
    "ForgettingEngine",
    "get_forgetting_engine",
]
