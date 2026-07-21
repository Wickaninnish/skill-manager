"""Phase 5: 技能合并与渐进优化模块.

提供技能生命周期管理：
- VersionManager: 不可变版本历史 JSONL
- MergeEngine: 三种合并策略执行
- SkillOptimizer: 单维度渐进优化
- DspyBackend: DSPy 可选后端
- ABGate: A/B 门控优化结果验证

零新增硬依赖。DSPy 通过 pip install skill-manager[dspy] 可选安装。
"""

from __future__ import annotations

from skill_manager.merge_optimize.models import (
    ABGateResult,
    ABTestPreview,
    MergeResult,
    OptimizeResult,
    VersionRecord,
)
from skill_manager.merge_optimize.versioner import (
    VersionManager,
    get_version_manager,
)
from skill_manager.merge_optimize.merger import (
    MergeEngine,
    get_merge_engine,
)
from skill_manager.merge_optimize.optimizer import (
    SkillOptimizer,
    get_skill_optimizer,
)
from skill_manager.merge_optimize.ab_gate import ABGate

__all__ = [
    "VersionRecord",
    "MergeResult",
    "OptimizeResult",
    "ABTestPreview",
    "ABGateResult",
    "VersionManager",
    "get_version_manager",
    "MergeEngine",
    "get_merge_engine",
    "SkillOptimizer",
    "get_skill_optimizer",
    "ABGate",
]
