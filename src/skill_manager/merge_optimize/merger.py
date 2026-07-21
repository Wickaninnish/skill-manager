"""MergeEngine — 技能合并执行器.

消费 Phase 4 的 MergeSuggestion，执行三种合并策略：
- keep_high_performer: 保留高分版本，软废弃低分版本
- specialize: 两技能各自标注变体关系
- composite: 创建组合技能 + 保留原技能

设计原则：
- 软废弃（metadata._sm_deprecated + _sm_superseded_by）
- 循环依赖检测（防止 A→B→A）
- 版本归档 + 线程安全 + 模块级单例
"""

from __future__ import annotations

import hashlib
import logging
import threading
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.models import MergeResult
from skill_manager.merge_optimize.versioner import VersionManager, get_version_manager
from skill_manager.similarity.models import MergeSuggestion

logger = logging.getLogger(__name__)

_DEPRECATED_KEY = "_sm_deprecated"
_SUPERSEDED_KEY = "_sm_superseded_by"
_SPECIALIZED_KEY = "_sm_specialized_from"
_COMPOSITE_KEY = "_sm_composed_from"


class MergeEngine:
    """技能合并执行器.

    使用方式:
        engine = MergeEngine(registry)
        result = engine.execute(suggestion)
        preview = engine.preview(suggestion)
    """

    def __init__(
        self,
        registry: Optional[object] = None,
        versioner: Optional[VersionManager] = None,
        scorer: Optional[object] = None,
    ) -> None:
        """初始化合并引擎.

        Args:
            registry: SkillRegistry 实例（默认全局单例）
            versioner: VersionManager 实例（默认全局单例）
            scorer: ScoringEngine 实例（可选，用于评分仲裁）
        """
        if registry is None:
            from skill_manager.skill.registry import get_skill_registry
            registry = get_skill_registry()

        self._registry = registry
        self._versioner = versioner or get_version_manager()
        self._scorer = scorer
        self._lock = threading.Lock()

    # ---- 公开 API ----

    def execute(self, suggestion: MergeSuggestion) -> MergeResult:
        """执行单条合并建议.

        Args:
            suggestion: MergeSuggestion 实例

        Returns:
            MergeResult
        """
        skill_a = self._registry.get_by_id(suggestion.pair.skill_a_id)
        skill_b = self._registry.get_by_id(suggestion.pair.skill_b_id)
        if (
            skill_a is not None
            and skill_b is not None
            and skill_a.source_format != skill_b.source_format
        ):
            return MergeResult(
                action="noop",
                message=(
                    "单平台模式不允许跨平台合并: "
                    f"{skill_a.source_format} != {skill_b.source_format}"
                ),
                success=False,
            )

        strategy = suggestion.strategy

        if strategy == "keep_high_performer":
            return self._execute_keep_high(suggestion)
        elif strategy == "specialize":
            return self._execute_specialize(suggestion)
        elif strategy == "composite":
            return self._execute_composite(suggestion)
        else:
            return MergeResult(
                action="noop",
                message=f"未知策略: {strategy}",
                success=False,
            )

    def execute_all(
        self, suggestions: list[MergeSuggestion]
    ) -> list[MergeResult]:
        """批量执行合并建议（去重 + 循环依赖检测）.

        Args:
            suggestions: MergeSuggestion 列表

        Returns:
            MergeResult 列表
        """
        results: list[MergeResult] = []
        seen_pairs: set[tuple[str, str]] = set()

        with self._lock:
            for sug in suggestions:
                # 去重
                pair_key = (
                    sug.keep_skill_id or sug.pair.skill_a_id,
                    sug.deprecate_skill_id or sug.pair.skill_b_id,
                )
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)

                # 循环依赖检测
                if sug.strategy == "keep_high_performer":
                    if self._has_cycle(sug):
                        results.append(MergeResult(
                            action="noop",
                            message=f"检测到循环依赖: {sug.keep_skill_id} ↔ {sug.deprecate_skill_id}",
                            success=False,
                        ))
                        continue

                result = self.execute(sug)
                results.append(result)

        return results

    def preview(self, suggestion: MergeSuggestion) -> str:
        """生成人类可读的合并预览.

        Args:
            suggestion: MergeSuggestion 实例

        Returns:
            预览文本
        """
        strategy = suggestion.strategy
        if strategy == "keep_high_performer":
            return (
                f"[bold red]完全重叠 — 保留高分版本[/bold red]\n"
                f"  保留: {suggestion.keep_skill_id}\n"
                f"  废弃: {suggestion.deprecate_skill_id}\n"
                f"  {suggestion.recommended_action}"
            )
        elif strategy == "specialize":
            return (
                f"[bold yellow]部分重叠 — 特殊化变体[/bold yellow]\n"
                f"  技能A: {suggestion.pair.skill_a_id}\n"
                f"  技能B: {suggestion.pair.skill_b_id}\n"
                f"  {suggestion.recommended_action}"
            )
        elif strategy == "composite":
            return (
                f"[bold cyan]互补功能 — 组合技能[/bold cyan]\n"
                f"  技能A: {suggestion.pair.skill_a_id}\n"
                f"  技能B: {suggestion.pair.skill_b_id}\n"
                f"  {suggestion.recommended_action}"
            )
        return f"未知策略: {strategy}"

    # ---- 内部方法 ----

    def _execute_keep_high(self, suggestion: MergeSuggestion) -> MergeResult:
        """执行 keep_high_performer 策略."""
        keep_id = suggestion.keep_skill_id
        deprecate_id = suggestion.deprecate_skill_id

        if not keep_id or not deprecate_id:
            return MergeResult(
                action="noop",
                message="缺少 keep_skill_id 或 deprecate_skill_id",
                success=False,
            )

        keeper = self._registry.get_by_id(keep_id)
        deprecated = self._registry.get_by_id(deprecate_id)

        if keeper is None or deprecated is None:
            return MergeResult(
                action="noop",
                message=f"技能未找到: keep={keep_id}, deprecate={deprecate_id}",
                success=False,
            )

        # 评分仲裁（如 scorer 可用且两技能得分接近）
        if self._scorer is not None:
            try:
                score_keeper = self._scorer.compute_score(keeper).total_score
                score_dep = self._scorer.compute_score(deprecated).total_score
                if score_dep > score_keeper:
                    # 低分版本实际更好 → 交换
                    logger.info(
                        "Scoring swap: %s (%.1f) > %s (%.1f)",
                        deprecate_id, score_dep, keep_id, score_keeper,
                    )
                    keep_id, deprecate_id = deprecate_id, keep_id
                    keeper, deprecated = deprecated, keeper
            except Exception as e:
                logger.warning("Scoring failed for merge: %s", e)

        # 循环检测
        if self._is_superseded_by(keep_id, deprecate_id):
            return MergeResult(
                action="noop",
                message=f"循环依赖: {keep_id} 已被 {deprecate_id} 取代",
                success=False,
            )

        # 归档
        self._versioner.archive(keeper, reason="pre-merge:keep_high_performer")
        self._versioner.archive(deprecated, reason="pre-merge:deprecated")

        # 标记废弃
        deprecated.metadata[_DEPRECATED_KEY] = True
        deprecated.metadata[_SUPERSEDED_KEY] = keep_id

        # 更新注册表
        self._registry.add_skill(deprecated)
        self._versioner.bump_version(keeper)
        self._registry.add_skill(keeper)

        ver_keep = self._versioner._read_version(keeper)
        ver_dep = self._versioner._read_version(deprecated)

        logger.info("Merged: %s kept, %s deprecated", keep_id, deprecate_id)

        return MergeResult(
            action="deprecated",
            deprecate_skill_id=deprecate_id,
            keep_skill_id=keep_id,
            version_changes={keep_id: ver_keep, deprecate_id: ver_dep},
            message=f"保留 {keep_id} (v{ver_keep})，废弃 {deprecate_id} (v{ver_dep})",
            success=True,
        )

    def _execute_specialize(self, suggestion: MergeSuggestion) -> MergeResult:
        """执行 specialize 策略."""
        pair = suggestion.pair
        skill_a = self._registry.get_by_id(pair.skill_a_id)
        skill_b = self._registry.get_by_id(pair.skill_b_id)

        if skill_a is None or skill_b is None:
            return MergeResult(
                action="noop",
                message="技能未找到",
                success=False,
            )

        self._versioner.archive(skill_a, reason="pre-merge:specialize")
        self._versioner.archive(skill_b, reason="pre-merge:specialize")

        # 标注变体关系
        skill_a.metadata[_SPECIALIZED_KEY] = pair.skill_b_id
        skill_b.metadata[_SPECIALIZED_KEY] = pair.skill_a_id

        # Keep each variant's own trigger boundary.  Copying the other
        # variant's triggers here would make the two skills less specialized.

        self._versioner.bump_version(skill_a)
        self._versioner.bump_version(skill_b)
        self._registry.add_skill(skill_a)
        self._registry.add_skill(skill_b)

        ver_a = self._versioner._read_version(skill_a)
        ver_b = self._versioner._read_version(skill_b)

        return MergeResult(
            action="specialized",
            version_changes={pair.skill_a_id: ver_a, pair.skill_b_id: ver_b},
            message=f"特殊化: {pair.skill_a_id} ↔ {pair.skill_b_id}",
            success=True,
        )

    def _execute_composite(self, suggestion: MergeSuggestion) -> MergeResult:
        """执行 composite 策略."""
        pair = suggestion.pair
        skill_a = self._registry.get_by_id(pair.skill_a_id)
        skill_b = self._registry.get_by_id(pair.skill_b_id)

        if skill_a is None or skill_b is None:
            return MergeResult(
                action="noop",
                message="技能未找到",
                success=False,
            )

        # 生成新技能 ID
        composite_hash = hashlib.sha256(
            f"{pair.skill_a_id}:{pair.skill_b_id}".encode()
        ).hexdigest()[:12]
        composite_name = f"composite-{composite_hash}"
        new_id = f"{skill_a.source_format}:{composite_name}"

        # 拼接 instructions
        combined_instructions = (
            f"[组合技能 — 来源: {pair.skill_a_id} + {pair.skill_b_id}]\n\n"
            f"## {skill_a.name}\n{skill_a.instructions}\n\n"
            f"---\n\n"
            f"## {skill_b.name}\n{skill_b.instructions}"
        )

        # 合并 triggers（去重）
        combined_triggers = list(
            dict.fromkeys(skill_a.triggers + skill_b.triggers)
        )

        # 合并 examples
        combined_examples = list(skill_a.examples) + list(skill_b.examples)

        composite = CanonicalSkill(
            id=new_id,
            name=composite_name,
            description=(
                f"组合技能: {skill_a.description[:80]} + {skill_b.description[:80]}"
            ),
            instructions=combined_instructions,
            triggers=combined_triggers,
            examples=combined_examples,
            source_format=skill_a.source_format,
            source_path="",
            metadata={
                _COMPOSITE_KEY: [pair.skill_a_id, pair.skill_b_id],
                "_sm_version": 1,
            },
        )

        self._registry.add_skill(composite)

        return MergeResult(
            action="composite",
            new_skill_id=new_id,
            version_changes={new_id: 1},
            message=f"组合技能已创建: {new_id} ({composite.name})",
            success=True,
        )

    def _is_superseded_by(self, skill_id: str, target_id: str) -> bool:
        """检查 skill_id 是否已被 target_id 替代（递归检查链条）."""
        skill = self._registry.get_by_id(skill_id)
        if skill is None:
            return False
        superseded = skill.metadata.get(_SUPERSEDED_KEY, "")
        if str(superseded) == target_id:
            return True
        if str(superseded) and str(superseded) != skill_id:
            return self._is_superseded_by(str(superseded), target_id)
        return False

    def _has_cycle(self, suggestion: MergeSuggestion) -> bool:
        """检测合并建议中的循环依赖."""
        keep_id = suggestion.keep_skill_id
        dep_id = suggestion.deprecate_skill_id
        if keep_id and dep_id:
            return self._is_superseded_by(keep_id, dep_id)
        return False


# ============================================================
# 模块级单例
# ============================================================

_merge_engine_instance: Optional[MergeEngine] = None
_merge_lock = threading.Lock()


def get_merge_engine(
    registry: Optional[object] = None,
    versioner: Optional[VersionManager] = None,
    scorer: Optional[object] = None,
) -> MergeEngine:
    """获取全局 MergeEngine 单例."""
    global _merge_engine_instance
    if _merge_engine_instance is None:
        with _merge_lock:
            if _merge_engine_instance is None:
                _merge_engine_instance = MergeEngine(
                    registry=registry,
                    versioner=versioner,
                    scorer=scorer,
                )
    return _merge_engine_instance
