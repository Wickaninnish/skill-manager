"""SkillOptimizer — 渐进式技能优化器.

消费 Phase 3 EvolutionEngine 的优化队列，
每次优化技能的一个维度（triggers/instructions/description/examples）。

设计原则：
- 纯规则回退（DSPy 不可用时）
- 单维渐进（每次只改一个维度）
- 优化前归档，支持回滚
- 模块级单例
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.models import ABTestPreview, OptimizeResult
from skill_manager.merge_optimize.versioner import VersionManager, get_version_manager

logger = logging.getLogger(__name__)

# 优化维度优先级
_DIMENSION_PRIORITY = ["triggers", "instructions", "description", "examples"]


class SkillOptimizer:
    """渐进式技能优化器.

    使用方式:
        opt = SkillOptimizer(registry, engine)
        result = opt.optimize_next()          # 优化队列中下一个
        result = opt.optimize_specific("id")  # 指定技能
        preview = opt.preview("id")           # 预览优化效果
    """

    def __init__(
        self,
        registry: Optional[object] = None,
        engine: Optional[object] = None,
        versioner: Optional[VersionManager] = None,
        dspy_backend: Optional[object] = None,
        ab_gate: Optional[object] = None,
    ) -> None:
        """初始化优化器.

        Args:
            registry: SkillRegistry 实例
            engine: EvolutionEngine 实例
            versioner: VersionManager 实例
            dspy_backend: DspyBackend 实例（可选）
            ab_gate: ABGate 实例（可选，DSPy 优化后验证）
        """
        if registry is None:
            from skill_manager.skill.registry import get_skill_registry
            registry = get_skill_registry()

        if engine is None:
            from skill_manager.usage.engine import get_evolution_engine
            engine = get_evolution_engine()

        self._registry = registry
        self._engine = engine
        self._versioner = versioner or get_version_manager()
        self._dspy = dspy_backend
        self._ab_gate = ab_gate

    # ---- 公开 API ----

    def optimize_next(self) -> OptimizeResult | None:
        """优化 EvolutionEngine 队列中的下一个技能.

        Returns:
            OptimizeResult，队列为空时返回 None
        """
        queue = self._engine.get_queue()
        if not queue:
            logger.info("Optimization queue is empty")
            return None

        next_item = queue[0]
        skill_id = next_item.get("skill_id", "")
        return self.optimize_specific(skill_id)

    def optimize_specific(
        self, skill_id: str, dimension: str | None = None
    ) -> OptimizeResult:
        """优化指定技能的指定维度.

        Args:
            skill_id: 技能 ID
            dimension: 优化维度（None=自动选择优先级最高的维度）

        Returns:
            OptimizeResult
        """
        skill = self._registry.get_by_id(skill_id)
        if skill is None:
            return OptimizeResult(
                skill_id=skill_id,
                message=f"技能未找到: {skill_id}",
                accepted=False,
            )

        # 选择维度
        if dimension is None:
            dimension = self._select_dimension(skill)

        # 收集反馈上下文（供 DSPy 使用）
        feedback_examples = self._get_feedback_context(skill_id)

        # 归档原始版本
        before_ver = self._versioner.archive(skill, reason="pre-optimize")

        # 尝试 DSPy → 回退纯规则
        dspy_used = False
        optimized = self._try_dspy(skill, dimension, feedback_examples)
        if optimized is not None:
            dspy_used = True
        else:
            optimized = self._rule_optimize(skill, dimension)

        if optimized is None:
            return OptimizeResult(
                skill_id=skill_id,
                dimension=dimension,
                before_version=before_ver,
                message="无可优化的内容",
                accepted=False,
            )

        # A/B 门控：仅 DSPy 路径触发
        if dspy_used:
            gate_result = self._run_ab_gate(skill, optimized, dimension, before_ver)
            if not gate_result.passed:
                return OptimizeResult(
                    skill_id=skill_id,
                    dimension=dimension,
                    before_version=before_ver,
                    message=f"A/B 门控未通过: {gate_result.message}",
                    accepted=False,
                )

        # 归档优化后版本
        after_ver = self._versioner.archive(
            optimized,
            reason=f"post-optimize:{dimension}",
            parent_version=before_ver,
        )

        # 更新注册表 + 移出队列
        self._registry.add_skill(optimized)
        self._engine.dequeue(skill_id)

        logger.info(
            "Optimized %s [%s]: v%d → v%d", skill_id, dimension, before_ver, after_ver
        )

        return OptimizeResult(
            skill_id=skill_id,
            dimension=dimension,
            before_version=before_ver,
            after_version=after_ver,
            changes_summary=self._describe_change(skill, optimized, dimension),
            accepted=True,
            message=f"优化完成: {dimension} (v{before_ver}→v{after_ver})",
        )

    def preview(self, skill_id: str) -> ABTestPreview:
        """预览优化效果（不执行）.

        Args:
            skill_id: 技能 ID

        Returns:
            ABTestPreview
        """
        skill = self._registry.get_by_id(skill_id)
        if skill is None:
            return ABTestPreview(skill_id=skill_id, diff_summary="技能未找到")

        dimension = self._select_dimension(skill)
        optimized = self._rule_optimize(skill, dimension)

        if optimized is None:
            return ABTestPreview(
                skill_id=skill_id,
                dimension=dimension,
                diff_summary="无可优化的内容",
            )

        original_text = self._get_dimension_text(skill, dimension)
        optimized_text = self._get_dimension_text(optimized, dimension)

        return ABTestPreview(
            skill_id=skill_id,
            dimension=dimension,
            original_text=original_text,
            optimized_text=optimized_text,
            diff_summary=self._describe_change(skill, optimized, dimension),
        )

    # ---- 内部方法 ----

    def _select_dimension(self, skill: CanonicalSkill) -> str:
        """选择优化维度（按优先级选择第一个可改进的）."""
        for dim in _DIMENSION_PRIORITY:
            if self._can_improve(skill, dim):
                return dim
        return "instructions"  # fallback

    def _can_improve(self, skill: CanonicalSkill, dimension: str) -> bool:
        """检查维度是否有改进空间."""
        if dimension == "triggers":
            normalized = {t.lower().strip() for t in skill.triggers if t.strip()}
            return len(normalized) < len(skill.triggers)  # 有重复
        elif dimension == "description":
            return not skill.description.strip()
        elif dimension == "instructions":
            text = skill.instructions
            return any(
                line.rstrip() != line for line in text.split("\n")
            ) or "\n\n\n" in text
        elif dimension == "examples":
            inputs = [e.input.strip() for e in skill.examples]
            return len(set(inputs)) < len(inputs)
        return False

    def _try_dspy(
        self,
        skill: CanonicalSkill,
        dimension: str,
        feedback_examples: list[dict] | None = None,
    ) -> CanonicalSkill | None:
        """尝试 DSPy 优化."""
        if self._dspy is None or not self._dspy.available:
            return None
        try:
            return self._dspy.optimize(skill, dimension, feedback_examples)
        except Exception as e:
            logger.warning("DSPy optimization failed: %s", e)
            return None

    def _run_ab_gate(
        self,
        original: CanonicalSkill,
        optimized: CanonicalSkill,
        dimension: str,
        before_ver: int,
    ) -> "ABGateResult":
        """执行 A/B 门控验证（仅 DSPy 优化后调用）.

        门控失败时自动回退到优化前版本。
        """
        from skill_manager.merge_optimize.models import ABGateResult

        if self._ab_gate is None:
            from skill_manager.merge_optimize.ab_gate import ABGate
            self._ab_gate = ABGate()

        if not self._ab_gate.enabled:
            return ABGateResult(
                skill_id=original.id, dimension=dimension,
                passed=True, message="A/B 门控未启用",
            )

        result = self._ab_gate.evaluate(
            original_text=original.instructions,
            optimized_text=optimized.instructions,
            skill_id=original.id,
            dimension=dimension,
        )
        gate = ABGateResult(
            skill_id=original.id,
            dimension=dimension,
            passed=bool(result["passed"]),
            win_rate=float(result["win_rate"]),
            rounds=int(result["rounds"]),
            optimized_wins=int(result["optimized_wins"]),
            original_wins=int(result["original_wins"]),
            ties=int(result["ties"]),
            message=str(result["message"]),
            cached=bool(result["cached"]),
        )

        if not gate.passed:
            logger.warning(
                "A/B gate REJECTED %s [%s]: %.0f%% win rate, rolling back",
                original.id, dimension, gate.win_rate * 100,
            )
            self._versioner.rollback(original.id, before_ver)

        return gate

    def _get_feedback_context(self, skill_id: str) -> list[dict]:
        """从 usage_log 获取指定技能的 correction 反馈历史.

        扫描 JSONL 日志，提取最近 5 条 feedback_type=="correction" 的记录。

        Args:
            skill_id: 技能 ID

        Returns:
            反馈条目列表（按时间升序）
        """
        import json

        from skill_manager.usage.tracker import get_usage_tracker

        tracker = get_usage_tracker()
        log_path = tracker._log_path

        if not log_path.exists():
            return []

        corrections: list[dict] = []
        try:
            with open(log_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        entry = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue
                    if (
                        entry.get("skill_id") == skill_id
                        and entry.get("feedback_type") == "correction"
                    ):
                        corrections.append(entry)
        except OSError:
            logger.debug("Failed to read usage log for feedback context")

        return corrections[-5:]  # 最近 5 条

    def _rule_optimize(
        self, skill: CanonicalSkill, dimension: str
    ) -> CanonicalSkill | None:
        """纯规则优化（DSPy 回退）."""
        # 深拷贝
        optimized = skill.model_copy(deep=True)

        if dimension == "triggers":
            return self._optimize_triggers(optimized)
        elif dimension == "instructions":
            return self._optimize_instructions(optimized)
        elif dimension == "description":
            return self._optimize_description(optimized)
        elif dimension == "examples":
            return self._optimize_examples(optimized)
        return None

    @staticmethod
    def _optimize_triggers(skill: CanonicalSkill) -> CanonicalSkill:
        """triggers: 小写去重."""
        seen: set[str] = set()
        deduped: list[str] = []
        for t in skill.triggers:
            key = t.lower().strip()
            if key and key not in seen:
                seen.add(key)
                deduped.append(t)
        if len(deduped) == len(skill.triggers):
            return skill  # 无变化
        skill.triggers = deduped
        return skill

    @staticmethod
    def _optimize_instructions(skill: CanonicalSkill) -> CanonicalSkill:
        """instructions: 去行尾空格 + 压缩连续空行."""
        lines = skill.instructions.split("\n")
        cleaned: list[str] = []
        blank_count = 0
        changed = False

        for line in lines:
            stripped = line.strip()
            if stripped != line:
                changed = True

            if not stripped:
                blank_count += 1
                if blank_count <= 2:
                    cleaned.append("")
            else:
                blank_count = 0
                cleaned.append(stripped)

        if not changed and len(cleaned) == len(lines):
            return skill

        skill.instructions = "\n".join(cleaned)
        return skill

    @staticmethod
    def _optimize_description(skill: CanonicalSkill) -> CanonicalSkill | None:
        """description: 为空时从 instructions 提取."""
        if skill.description.strip():
            return None

        instr = skill.instructions.strip()
        if not instr:
            return None

        # 取前 100 字符，截断到最后一个句号/换行
        desc = instr[:100].rsplit(".", 1)[0].strip()
        if not desc:
            desc = instr[:100].strip()

        skill.description = desc[:100]
        return skill

    @staticmethod
    def _optimize_examples(skill: CanonicalSkill) -> CanonicalSkill | None:
        """examples: 去掉 input 完全重复的."""
        seen_inputs: set[str] = set()
        deduped: list = []
        changed = False

        for ex in skill.examples:
            key = ex.input.strip().lower()
            if key and key not in seen_inputs:
                seen_inputs.add(key)
                deduped.append(ex)
            else:
                changed = True

        if not changed:
            return None

        skill.examples = deduped
        return skill

    @staticmethod
    def _get_dimension_text(skill: CanonicalSkill, dimension: str) -> str:
        """获取指定维度的文本内容."""
        if dimension == "triggers":
            return "\n".join(skill.triggers)
        elif dimension == "instructions":
            return skill.instructions[:500]
        elif dimension == "description":
            return skill.description
        elif dimension == "examples":
            return "\n".join(e.input for e in skill.examples[:5])
        return ""

    @staticmethod
    def _describe_change(
        original: CanonicalSkill, optimized: CanonicalSkill, dimension: str
    ) -> str:
        """生成变更摘要."""
        if dimension == "triggers":
            removed = set(original.triggers) - set(optimized.triggers)
            if removed:
                return f"去重移除 {len(removed)} 个重复 trigger"
            return "triggers 无变化"
        elif dimension == "instructions":
            orig_lines = original.instructions.count("\n")
            opt_lines = optimized.instructions.count("\n")
            return f"清理空白: {orig_lines} → {opt_lines} 行"
        elif dimension == "description":
            return f"自动生成: {optimized.description[:50]}..."
        elif dimension == "examples":
            removed = len(original.examples) - len(optimized.examples)
            return f"去重移除 {removed} 个重复示例"
        return "已优化"


# ============================================================
# 模块级单例
# ============================================================

_optimizer_instance: Optional[SkillOptimizer] = None
_optimizer_lock = threading.Lock()


def get_skill_optimizer(
    registry: Optional[object] = None,
    engine: Optional[object] = None,
    versioner: Optional[VersionManager] = None,
    dspy_backend: Optional[object] = None,
) -> SkillOptimizer:
    """获取全局 SkillOptimizer 单例."""
    global _optimizer_instance
    if _optimizer_instance is None:
        with _optimizer_lock:
            if _optimizer_instance is None:
                _optimizer_instance = SkillOptimizer(
                    registry=registry,
                    engine=engine,
                    versioner=versioner,
                    dspy_backend=dspy_backend,
                )
    return _optimizer_instance
