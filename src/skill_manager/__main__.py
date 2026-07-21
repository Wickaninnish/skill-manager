"""Skill Manager CLI — Typer 命令行入口

提供技能导入、导出、列表、统计等命令。
参考 PersonaRevive __main__.py 的 lazy import 模式。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(
    name="skill-manager",
    help="AI Agent 技能管理模块 — 多格式技能导入、导出、查询",
    no_args_is_help=True,
)

console = Console()

# skills 持久化目录
_SKILLS_DIR = Path("data/skills")


def _persist_skill(skill: "CanonicalSkill", adapter_registry: "AdapterRegistry") -> None:
    """Persist one skill and surface publication failures."""
    from skill_manager.skill.persistence import persist_skill

    if not persist_skill(skill, adapter_registry, skills_dir=_SKILLS_DIR):
        raise RuntimeError(f"技能写入失败: {skill.id}")


def _publish_skill_ids(skill_ids: set[str], operation: str) -> None:
    """Publish changed registry entries as one backed-up transaction."""
    from skill_manager.adapters.registry import get_adapter_registry
    from skill_manager.skill.persistence import persist_skills
    from skill_manager.skill.registry import get_skill_registry

    registry = get_skill_registry()
    skills = [
        skill for skill_id in skill_ids
        if (skill := registry.get_by_id(skill_id)) is not None
    ]
    result = persist_skills(skills, get_adapter_registry(), operation=operation)
    if not result.success:
        registry.reload()
        raise RuntimeError(result.error or "技能目录发布失败")
    registry.reload()


def _trigger_similarity_scan() -> None:
    """触发即时相似度扫描（Daemon 运行时生效）."""
    try:
        from skill_manager.scheduler import SkillDaemon
        SkillDaemon.signal_similarity_scan()
    except Exception:
        pass  # Daemon 未运行时静默忽略


@app.command()
def import_file(
    path: str = typer.Argument(..., help="技能文件路径"),
    format_name: Optional[str] = typer.Option(None, "--format", "-f", help="显式指定格式（默认自动检测）"),
) -> None:
    """导入单个技能文件，自动记录使用事件."""
    from skill_manager.adapters.registry import get_adapter_registry
    from skill_manager.skill.loader import SkillLoader
    from skill_manager.skill.registry import get_skill_registry

    loader = SkillLoader()
    registry = get_skill_registry()
    adapter_registry = get_adapter_registry()

    try:
        skill = loader.load_file(path, format_name=format_name)
        registry.add_skill(skill)
        _persist_skill(skill, adapter_registry)
        # 自动记录使用事件
        adapter_config = adapter_registry.get(skill.source_format)
        adapter_config.on_skill_used(skill.id)
        console.print(f"[green]✓[/green] 已导入 [bold]{skill.name}[/bold] ({skill.source_format})")
        console.print(f"  ID: {skill.id}")
        console.print(f"  触发条件: {', '.join(skill.triggers) if skill.triggers else '(无)'}")
        console.print(f"  [dim]使用已自动记录[/dim]")
        # 触发即时相似度扫描
        _trigger_similarity_scan()
    except Exception as e:
        console.print(f"[red]✗[/red] 导入失败: {e}")
        raise typer.Exit(code=1)


@app.command()
def import_dir(
    path: str = typer.Argument(..., help="技能目录路径"),
    recursive: bool = typer.Option(True, "--recursive/--no-recursive", help="是否递归子目录"),
) -> None:
    """批量导入目录下所有技能文件，自动记录使用事件."""
    from skill_manager.adapters.registry import get_adapter_registry
    from skill_manager.skill.loader import SkillLoader
    from skill_manager.skill.registry import get_skill_registry

    loader = SkillLoader()
    registry = get_skill_registry()
    adapter_registry = get_adapter_registry()

    try:
        skills = loader.load_dir(path, recursive=recursive)
        for skill in skills:
            registry.add_skill(skill)
        if skills:
            from skill_manager.skill.persistence import persist_skills

            published = persist_skills(
                skills, adapter_registry, operation="cli-import-directory"
            )
            if not published.success:
                registry.reload()
                raise RuntimeError(published.error or "批量导入发布失败")
        for skill in skills:
            try:
                adapter = adapter_registry.get(skill.source_format)
                adapter.on_skill_used(skill.id)
            except Exception:
                pass  # 单条记录失败不中断批量导入

        console.print(f"[green]✓[/green] 成功导入 [bold]{len(skills)}[/bold] 个技能（使用已自动记录）")
        # 触发即时相似度扫描
        if skills:
            _trigger_similarity_scan()
    except Exception as e:
        console.print(f"[red]✗[/red] 导入失败: {e}")
        raise typer.Exit(code=1)


@app.command(name="manage-root")
def manage_root(
    path: str = typer.Argument(..., help="Agent 平台实际使用的 skills/rules 目录"),
    platform: str = typer.Option(
        ..., "--platform", "-p",
        help="平台格式: codex/claude/qoder/cursor/copilot/chatgpt",
    ),
    recursive: bool = typer.Option(
        True, "--recursive/--no-recursive", help="是否递归发现技能"
    ),
) -> None:
    """以单平台模式接管一个真实目录，不复制到 data/skills."""
    from skill_manager.adapters.registry import get_adapter_registry
    from skill_manager.skill.discovery import discover_path
    from skill_manager.skill.managed_root import ManagedRootStore
    from skill_manager.skill.registry import get_skill_registry

    if platform not in get_adapter_registry().list_formats():
        console.print(f"[red]✗[/red] 不支持的平台: {platform}")
        raise typer.Exit(code=1)
    rows = discover_path(path, platform=platform, recursive=recursive)
    invalid = [row for row in rows if row.get("_skill") is None]
    versions: dict[str, set[str]] = {}
    for row in rows:
        if row.get("skill_id"):
            versions.setdefault(row["skill_id"], set()).add(row.get("fingerprint", ""))
    duplicate_ids = [skill_id for skill_id, values in versions.items() if len(values) > 1]
    if invalid or duplicate_ids:
        console.print(
            f"[red]✗[/red] 未接管：无效技能 {len(invalid)} 个，"
            f"重复 ID {len(duplicate_ids)} 个"
        )
        raise typer.Exit(code=1)

    try:
        managed = ManagedRootStore().register(
            path, platform, recursive=recursive
        )
        get_skill_registry().reload()
        _trigger_similarity_scan()
    except Exception as exc:
        console.print(f"[red]✗[/red] 接管失败: {exc}")
        raise typer.Exit(code=1)

    console.print(f"[green]✓[/green] 已接管 {managed.skills_path}")
    console.print(f"  平台: {managed.platform}")
    console.print(f"  技能: {len(rows)}")
    console.print(f"  修改前备份目录: {managed.backup_path}")


@app.command(name="unmanage-root")
def unmanage_root() -> None:
    """解除当前目录接管，不删除 Agent 平台中的任何文件."""
    from skill_manager.skill.managed_root import ManagedRootStore
    from skill_manager.skill.registry import get_skill_registry

    store = ManagedRootStore()
    active = store.get_active()
    if active is None:
        console.print("[yellow]当前没有已接管的平台目录[/yellow]")
        return
    store.clear_active()
    get_skill_registry().reload()
    console.print(f"[green]✓[/green] 已解除接管: {active.skills_path}")


@app.command(name="backup-list")
def backup_list() -> None:
    """列出当前平台目录的完整备份."""
    import json

    from skill_manager.skill.managed_root import ManagedRootStore

    active = ManagedRootStore().get_active()
    if active is None:
        console.print("[yellow]当前没有已接管的平台目录[/yellow]")
        return
    rows = []
    if active.backups.exists():
        for snapshot in sorted(active.backups.iterdir(), reverse=True):
            manifest_path = snapshot / "manifest.json"
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            rows.append((snapshot.name, manifest))
    if not rows:
        console.print("[yellow]当前没有备份[/yellow]")
        return

    table = Table(title=f"备份: {active.skills_path}")
    table.add_column("快照")
    table.add_column("时间")
    table.add_column("操作")
    table.add_column("摘要")
    for name, manifest in rows:
        table.add_row(
            name,
            str(manifest.get("created_at", ""))[:19],
            str(manifest.get("operation", "")),
            str(manifest.get("digest", ""))[:12],
        )
    console.print(table)


@app.command(name="backup-restore")
def backup_restore(
    snapshot: str = typer.Argument(..., help="backup-list 显示的快照名称"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过交互确认"),
) -> None:
    """恢复完整目录快照；恢复前会再次备份当前目录."""
    from skill_manager.skill.backup import restore_managed_snapshot
    from skill_manager.skill.managed_root import ManagedRootStore
    from skill_manager.skill.registry import get_skill_registry

    active = ManagedRootStore().get_active()
    if active is None:
        console.print("[red]✗[/red] 当前没有已接管的平台目录")
        raise typer.Exit(code=1)
    target = active.backups / snapshot
    if not yes and not typer.confirm(
        f"确认用 {snapshot} 恢复整个目录 {active.skills_path}？"
    ):
        console.print("[yellow]已取消[/yellow]")
        return
    try:
        safety = restore_managed_snapshot(
            target, active.path, active.backups
        )
        get_skill_registry().reload()
    except Exception as exc:
        console.print(f"[red]✗[/red] 恢复失败: {exc}")
        raise typer.Exit(code=1)
    console.print(f"[green]✓[/green] 已恢复 {snapshot}")
    console.print(f"  恢复前状态已备份到: {safety.path.name}")


@app.command(name="list")
def list_skills(
    format_filter: Optional[str] = typer.Option(None, "--format", "-f", help="按格式过滤"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="显示详细信息"),
) -> None:
    """列出所有已注册的技能"""
    from skill_manager.skill.registry import get_skill_registry

    registry = get_skill_registry()

    if format_filter:
        skills = registry.get_by_format(format_filter)
    else:
        skills = registry.list_all()

    if not skills:
        console.print("[yellow]暂无已注册的技能[/yellow]")
        console.print("使用 [bold]skill-manager import <path>[/bold] 导入技能文件")
        return

    table = Table(title=f"已注册技能({len(skills)})")
    table.add_column("名称", style="cyan", no_wrap=True)
    table.add_column("格式", style="magenta")
    table.add_column("触发条件")

    if verbose:
        table.add_column("描述")
        table.add_column("ID")

    for skill in skills:
        triggers = ", ".join(skill.triggers[:3])
        if len(skill.triggers) > 3:
            triggers += f" ... (+{len(skill.triggers) - 3})"

        row = [skill.name, skill.source_format, triggers or "(无)"]
        if verbose:
            row.append(skill.description[:60] + ("..." if len(skill.description) > 60 else ""))
            row.append(skill.id)

        table.add_row(*row)

    console.print(table)


@app.command()
def export(
    skill_id: str = typer.Argument(..., help="技能 ID（如 'codex:vercel-deploy'）"),
    target_format: str = typer.Argument(..., help="目标格式（codex/qoder/cursor/claude/copilot/chatgpt）"),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="输出文件路径（默认输出到控制台）"),
) -> None:
    """将技能导出为指定格式."""
    from skill_manager.adapters.registry import get_adapter_registry
    from skill_manager.skill.registry import get_skill_registry

    skill_registry = get_skill_registry()
    adapter_registry = get_adapter_registry()

    skill = skill_registry.get_by_id(skill_id)
    if skill is None:
        console.print(f"[red]✗[/red] 未找到技能 {skill_id}")
        raise typer.Exit(code=1)

    try:
        serialized = adapter_registry.serialize_skill(skill, target_format)

        if output:
            Path(output).write_text(serialized, encoding="utf-8")
            console.print(f"[green]✓[/green] 已导出到: {output}")
        else:
            console.print(serialized)
    except KeyError:
        console.print(f"[red]✗[/red] 不支持的格式: {target_format}")
        console.print(f"  支持格式: {adapter_registry.list_formats()}")
        raise typer.Exit(code=1)
    except Exception as e:
        console.print(f"[red]✗[/red] 导出失败: {e}")
        raise typer.Exit(code=1)


@app.command()
def stats() -> None:
    """显示注册表统计信息"""
    from skill_manager.skill.registry import get_skill_registry

    registry = get_skill_registry()
    stats_data = registry.stats()

    console.print(f"[bold]技能统计[/bold]")
    console.print(f"  总计: [cyan]{stats_data['total']}[/cyan] 个技能")

    by_format = stats_data.get("by_format", {})
    if by_format:
        table = Table(title="按格式分布")
        table.add_column("格式", style="magenta")
        table.add_column("数量", style="cyan", justify="right")
        for fmt, count in sorted(by_format.items(), key=lambda x: -x[1]):
            table.add_row(fmt, str(count))
        console.print(table)

    console.print(f"  支持格式: {', '.join(registry.list_formats())}")


@app.command()
def formats() -> None:
    """列出所有支持的平台格式."""
    from skill_manager.adapters.registry import get_adapter_registry

    registry = get_adapter_registry()

    table = Table(title="支持的平台格式")
    table.add_column("格式名", style="cyan")
    table.add_column("文件类型")

    format_info = {
        "codex": "SKILL.md（YAML frontmatter + Markdown）",
        "qoder": "SKILL.md（Qoder 扩展字段）",
        "cursor": ".cursor/rules/*.mdc",
        "claude": "SKILL.md（Claude 渐进式披露）",
        "copilot": ".github/copilot-instructions.md / *.instructions.md",
        "chatgpt": "GPT Store JSON 导出格式",
    }

    for fmt in registry.list_formats():
        table.add_row(fmt, format_info.get(fmt, "—"))

    console.print(table)


# ============================================================
# Phase 2 命令：使用追踪与评分
# ============================================================


@app.command(name="record-usage")
def record_usage(
    skill_id: str = typer.Argument(..., help="技能 ID（如 'codex:vercel-deploy'）"),
    success: bool = typer.Option(True, "--success/--failure", help="调用是否成功"),
    feedback: str = typer.Option(
        "unknown",
        "--feedback",
        "-f",
        help="反馈类型: unknown/rephrase/correction/clarification",
    ),
) -> None:
    """记录一次技能使用事件"""
    from skill_manager.skill.registry import get_skill_registry
    from skill_manager.usage.tracker import get_usage_tracker

    registry = get_skill_registry()
    tracker = get_usage_tracker()

    # 验证 skill_id
    skill = registry.get_by_id(skill_id)
    if skill is None:
        console.print(
            f"[yellow]⚠[/yellow] 技能 [bold]{skill_id}[/bold] 未在注册表中，\n"
            "仍记录使用事件"
        )

    tracker.record(skill_id, success=success, feedback_type=feedback)
    status = "成功" if success else "失败"
    console.print(
        f"[green]✓[/green] 已记录使用 [bold]{skill_id}[/bold] ({status})"
    )


@app.command()
def score(
    skill_id: str = typer.Argument(..., help="技能 ID（如 'codex:vercel-deploy'）"),
) -> None:
    """显示技能评分明细"""
    from skill_manager.skill.registry import get_skill_registry
    from skill_manager.usage.scorer import get_scoring_engine

    registry = get_skill_registry()
    engine = get_scoring_engine()

    skill = registry.get_by_id(skill_id)
    if skill is None:
        console.print(f"[red]✗[/red] 未找到技能 {skill_id}")
        raise typer.Exit(code=1)

    breakdown = engine.compute_score(skill)

    # 显示评分明细表
    table = Table(title=f"评分明细: [bold cyan]{skill.name}[/bold cyan]")
    table.add_column("维度", style="magenta")
    table.add_column("分数", style="cyan", justify="right")
    table.add_column("说明")

    table.add_row("频率分", f"{breakdown.freq_score:.1f}", f"基于 {breakdown.usage_count} 次使用")
    table.add_row(
        "时间衰减",
        f"{breakdown.recency_score:.1f}",
        f"最近使用 {breakdown.last_used_days} 天前" if breakdown.last_used_days is not None else "从未使用",
    )
    table.add_row("重要性", f"{breakdown.importance_score:.1f}", f"手动标记: {breakdown.importance}/10")
    table.add_row(
        "[bold]总分[/bold]",
        f"[bold green]{breakdown.total_score:.1f}[/bold green]",
        f"α={engine._alpha} β={engine._beta} γ={engine._gamma}",
    )

    console.print(table)

    if breakdown.usage_count == 0:
        console.print(
            f"\n[yellow]💡 提示:[/yellow] 该技能尚无使用记录，"
            f"使用 [bold]skill-manager import-file <path>[/bold] 导入即可自动记录"
        )


@app.command()
def rank(
    limit: int = typer.Option(20, "--limit", "-n", help="显示前 N 名"),
    format_filter: Optional[str] = typer.Option(
        None, "--format", "-f", help="按格式过滤（codex/qoder/cursor/claude/copilot/chatgpt）"
    ),
) -> None:
    """按评分排名显示所有技能"""
    from skill_manager.skill.registry import get_skill_registry
    from skill_manager.usage.scorer import get_scoring_engine

    registry = get_skill_registry()
    engine = get_scoring_engine()

    # 获取技能列表
    if format_filter:
        skills = registry.get_by_format(format_filter)
    else:
        skills = registry.list_all()

    if not skills:
        console.print("[yellow]暂无已注册的技能[/yellow]")
        console.print("使用 [bold]skill-manager import <path>[/bold] 导入技能文件")
        return

    # 计算排名
    rankings = engine.rank_all(skills, limit=limit)

    table = Table(title="技能评分排名")
    table.add_column("#", style="dim", justify="right")
    table.add_column("名称", style="cyan", no_wrap=True)
    table.add_column("格式", style="magenta")
    table.add_column("总分", style="green", justify="right")
    table.add_column("频率分", justify="right")
    table.add_column("使用次数", justify="right")
    table.add_column("最近使用")

    for i, b in enumerate(rankings, start=1):
        last_used_str = (
            f"{b.last_used_days:.0f}天前"
            if b.last_used_days is not None
            else "—"
        )
        table.add_row(
            str(i),
            b.skill_name or b.skill_id,
            b.skill_id.split(":")[0] if ":" in b.skill_id else "—",
            f"{b.total_score:.1f}",
            f"{b.freq_score:.1f}",
            str(b.usage_count),
            last_used_str,
        )

    console.print(table)

    if any(b.usage_count == 0 for b in rankings):
        console.print(
            "\n[yellow]💡 提示:[/yellow] 部分技能尚无使用记录，"
            "使用 [bold]skill-manager import-dir <path>[/bold] 批量导入即可自动记录"
        )


# ============================================================
# Phase 3 命令：反馈采集与进化队列
# ============================================================


@app.command(name="feedback-stats")
def feedback_stats(
    skill_id: Optional[str] = typer.Argument(
        None, help="技能 ID（省略则显示全部技能的反馈分布）"
    ),
    min_signal: int = typer.Option(
        0, "--min-signal", "-m", help="仅显示 correction >= N 的技能"
    ),
) -> None:
    """显示技能反馈统计（按类型分布）."""
    from skill_manager.usage.collector import get_feedback_collector

    collector = get_feedback_collector()

    if skill_id:
        # 单技能详情
        summary = collector.get_feedback_summary(skill_id)
        table = Table(title=f"反馈统计: [bold cyan]{skill_id}[/bold cyan]")
        table.add_column("反馈类型", style="magenta")
        table.add_column("次数", style="cyan", justify="right")
        table.add_column("占比", justify="right")

        total = summary.total_feedback or 1
        table.add_row(
            "纠正 (correction)",
            str(summary.correction_count),
            f"{summary.correction_count / total * 100:.1f}%",
        )
        table.add_row(
            "提醒 (make_aware)",
            str(summary.make_aware_count),
            f"{summary.make_aware_count / total * 100:.1f}%",
        )
        table.add_row(
            "重述 (rephrase)",
            str(summary.rephrase_count),
            f"{summary.rephrase_count / total * 100:.1f}%",
        )
        table.add_row(
            "澄清 (clarification)",
            str(summary.clarification_count),
            f"{summary.clarification_count / total * 100:.1f}%",
        )
        table.add_row(
            "未分类(unknown)",
            str(summary.unknown_count),
            f"{summary.unknown_count / total * 100:.1f}%",
        )
        table.add_row(
            "[bold]总计[/bold]",
            f"[bold]{summary.total_feedback}[/bold]",
            "100%",
        )
        console.print(table)

        if summary.correction_count >= 3:
            console.print(
                f"\n[red]🔔 高信号[/red] 该技能已有"
                f"[bold]{summary.correction_count}[/bold] 次纠正反馈，"
                f"建议检查[bold]skill-manager optimize-queue[/bold]"
            )
    else:
        # 全量汇总
        summaries = collector.get_all_summaries()
        if not summaries:
            console.print("[yellow]暂无反馈记录[/yellow]")
            console.print(
                "使用 [bold]skill-manager record-usage <id> --feedback correction[/bold] 手动标记纠正反馈"
            )
            return

        # 过滤
        if min_signal > 0:
            summaries = {
                k: v
                for k, v in summaries.items()
                if v.correction_count >= min_signal
            }

        if not summaries:
            console.print(
                f"[yellow]无 correction >= {min_signal} 的技能[/yellow]"
            )
            return

        table = Table(title="反馈分布汇总")
        table.add_column("技能 ID", style="cyan", no_wrap=True)
        table.add_column("correction", justify="right")
        table.add_column("make_aware", justify="right")
        table.add_column("rephrase", justify="right")
        table.add_column("clarification", justify="right")
        table.add_column("总计", justify="right", style="bold")

        for sid, s in sorted(
            summaries.items(), key=lambda x: -x[1].correction_count
        ):
            table.add_row(
                sid,
                str(s.correction_count),
                str(s.make_aware_count),
                str(s.rephrase_count),
                str(s.clarification_count),
                str(s.total_feedback),
            )

        console.print(table)


@app.command(name="feedback-detail")
def feedback_detail(
    skill_id: str = typer.Argument(..., help="skill ID"),
    limit: int = typer.Option(20, "--limit", "-n", help="limit"),
) -> None:
    """显示指定技能的最近反馈条目"""
    from skill_manager.usage.tracker import get_usage_tracker

    tracker = get_usage_tracker()

    # 读取 JSONL 获取该技能的反馈条目
    entries: list[dict] = []
    log_path = tracker._log_path

    if not log_path.exists():
        console.print("[yellow]暂无使用日志[/yellow]")
        return

    import json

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
                if entry.get("skill_id") == skill_id:
                    entries.append(entry)
    except OSError as e:
        console.print(f"[red]✗[/red] 读取日志失败: {e}")
        raise typer.Exit(code=1)

    if not entries:
        console.print(f"[yellow]技能 [bold]{skill_id}[/bold] 暂无反馈记录[/yellow]")
        console.print(
            f"基本使用已自动记录，纠正反馈需手动:\n"
            f"  [bold]skill-manager record-usage {skill_id} --feedback correction[/bold]"
        )
        return

    # 取最近 N 条（日志文件按时间追加，尾部最新）
    entries = entries[-limit:]

    table = Table(title=f"反馈详情: [bold cyan]{skill_id}[/bold cyan]")
    table.add_column("#", style="dim", justify="right")
    table.add_column("时间", style="cyan")
    table.add_column("类型", style="magenta")
    table.add_column("结果")

    feedback_labels = {
        "correction": "[red]纠正[/red]",
        "make_aware": "[yellow]提醒[/yellow]",
        "rephrase": "[blue]重述[/blue]",
        "clarification": "[cyan]澄清[/cyan]",
        "unknown": "未分类",
    }

    for i, entry in enumerate(entries, start=1):
        fb_type = entry.get("feedback_type", "unknown")
        fb_label = feedback_labels.get(fb_type, fb_type)
        success_label = "Yes" if entry.get("success", True) else "No"
        ts = entry.get("timestamp", "")[:19]  # 截断毫秒
        table.add_row(str(i), ts, fb_label, success_label)

    console.print(table)


@app.command(name="optimize-queue")
def optimize_queue(
    check: bool = typer.Option(
        False, "--check", "-c", help="check"
    ),
) -> None:
    """显示待优化技能队列"""
    from datetime import datetime, timezone

    from skill_manager.usage.collector import get_feedback_collector
    from skill_manager.usage.engine import get_evolution_engine

    engine = get_evolution_engine()

    if check:
        added = engine.check_and_enqueue()
        if added > 0:
            console.print(
                f"[green]✓[/green] 新增 [bold]{added}[/bold] 个技能到优化队列"
            )
        else:
            console.print("[dim]无新增入队技能[/dim]")

    queue = engine.get_queue()

    if not queue:
        console.print("[yellow]优化队列为空[/yellow]")
        console.print(
            "导入时已自动记录基本使用；纠正反馈需手动:\n"
            "  [bold]skill-manager record-usage <id> --feedback correction[/bold]"
        )
        console.print(
            "或使用 [bold]skill-manager optimize-queue --check[/bold] 扫描已有日志"
        )
        return

    now = datetime.now(timezone.utc).timestamp()

    table = Table(title="优化队列")
    table.add_column("技能 ID", style="cyan", no_wrap=True)
    table.add_column("correction 次数", justify="right")
    table.add_column("入队时间")
    table.add_column("等待天数", justify="right")

    for item in queue:
        enqueued_str = item.get("enqueued_at", "")[:10]
        days_waiting = "-"
        try:
            enqueued_ts = datetime.fromisoformat(
                item.get("enqueued_at", "")
            ).timestamp()
            days_waiting = f"{(now - enqueued_ts) / 86400:.0f}"
        except (ValueError, TypeError):
            pass

        table.add_row(
            item.get("skill_id", "-"),
            str(item.get("correction_count", 0)),
            enqueued_str,
            days_waiting,
        )

    console.print(table)
    console.print(
        f"\n[dim]共 [bold]{len(queue)}[/bold] 个技能待优化[/dim]"
    )


# ============================================================
# Phase 4 命令：技能相似度检测
# ============================================================


@app.command(name="similarity-scan")
def similarity_scan(
    skill_id: Optional[str] = typer.Argument(
        None, help="技能 ID（省略则全量扫描所有技能对）"
    ),
    threshold: float = typer.Option(
        0.5, "--threshold", "-t", help="threshold"
    ),
    top_n: int = typer.Option(20, "--top", "-n", help="top n"),
    backend: str = typer.Option(
        "auto", "--backend", "-b", help="语义后端: auto / native / sbert"
    ),
) -> None:
    """扫描技能库，检测相似技能对."""
    from skill_manager.similarity.detector import get_similarity_detector

    detector = get_similarity_detector(backend=backend)  # type: ignore[arg-type]

    with console.status("[bold green]正在分析技能相似度...[/bold green]"):
        if skill_id:
            report = detector.find_similar(skill_id, threshold=threshold, top_n=top_n)
        else:
            report = detector.scan_all(threshold=threshold, top_n=top_n)

    if not report.pairs:
        console.print("[yellow]未检测到相似技能对[/yellow]")
        console.print(
            f"已比对 [bold]{report.total_skills}[/bold] 个技能，"
            f"共 [bold]{report.total_pairs_compared}[/bold] 对"
        )
        if detector.backend == "native":
            console.print(
                "\n[dim]💡 安装 sentence-transformers 可开启 SBERT 语义精排: "
                "pip install skill-manager[sbert][/dim]"
            )
        return

    # 相似对表格
    table = Table(title=f"相似技能对 (阈值: {threshold:.1f}, 共{len(report.pairs)}对)")
    table.add_column("#", style="dim", justify="right")
    table.add_column("技能 A", style="cyan", no_wrap=True)
    table.add_column("技能 B", style="cyan", no_wrap=True)
    table.add_column("TF-IDF", justify="right")
    table.add_column("语义", justify="right")
    table.add_column("最终分", style="green", justify="right")
    table.add_column("重叠类型")

    overlap_labels = {
        "full": "[red]完全重叠[/red]",
        "partial": "[yellow]部分重叠[/yellow]",
        "complementary": "[cyan]互补[/cyan]",
        "none": "无",
    }

    for i, pair in enumerate(report.pairs, start=1):
        table.add_row(
            str(i),
            pair.skill_a_name or pair.skill_a_id,
            pair.skill_b_name or pair.skill_b_id,
            f"{pair.tfidf_score:.2f}",
            f"{pair.semantic_score:.2f}" if pair.semantic_score is not None else "-",
            f"{pair.final_score:.2f}",
            overlap_labels.get(pair.overlap_type, pair.overlap_type),
        )

    console.print(table)

    # 合并建议
    if report.suggestions:
        console.print(f"\n[bold]合并建议 ({len(report.suggestions)} 个):[/bold]")
        for sug in report.suggestions[:5]:
            console.print(f"  • {sug.recommended_action}")

    console.print(
        f"\n[dim]已比对 [bold]{report.total_skills}[/bold] 个技能，"
        f"共 [bold]{report.total_pairs_compared}[/bold] 对；"
        f"语义后端: [bold]{detector.backend}[/bold][/dim]"
    )
    if detector.backend == "native":
        console.print(
            "[dim]💡 安装 sentence-transformers 可开启 SBERT 语义精排: "
            "pip install skill-manager[sbert][/dim]"
        )


@app.command(name="similarity-compare")
def similarity_compare(
    skill_a: str = typer.Argument(..., help="技能 A ID"),
    skill_b: str = typer.Argument(..., help="技能 B ID"),
    backend: str = typer.Option(
        "auto", "--backend", "-b", help="语义后端: auto / native / sbert"
    ),
) -> None:
    """比较两个指定技能的相似度."""
    from skill_manager.similarity.detector import SimilarityDetector
    from skill_manager.skill.registry import get_skill_registry

    registry = get_skill_registry()
    skill_obj_a = registry.get_by_id(skill_a)
    skill_obj_b = registry.get_by_id(skill_b)

    if skill_obj_a is None:
        console.print(f"[red]✗[/red] 未找到技能 {skill_a}")
        raise typer.Exit(code=1)
    if skill_obj_b is None:
        console.print(f"[red]✗[/red] 未找到技能 {skill_b}")
        raise typer.Exit(code=1)

    detector = SimilarityDetector(registry=registry, backend=backend)  # type: ignore[arg-type]

    with console.status("[bold green]正在比较...[/bold green]"):
        report = detector.find_similar(skill_a, threshold=0.0, top_n=100)

    # 找到 skill_b 的 pair
    target_pair = None
    for pair in report.pairs:
        if pair.skill_b_id == skill_b or pair.skill_a_id == skill_b:
            target_pair = pair
            break

    if target_pair is None:
        console.print(
            f"[yellow]两技能相似度极低（可能 < 0.3），未通过 Stage 1 粗筛[/yellow]"
        )
        return

    # 详细对比
    console.print(f"\n[bold]相似度对比[/bold]")
    console.print(f"  技能 A: [cyan]{skill_obj_a.name}[/cyan] ({skill_a})")
    console.print(f"  技能 B: [cyan]{skill_obj_b.name}[/cyan] ({skill_b})")
    console.print()

    table = Table(title="多维度得分")
    table.add_column("阶段", style="magenta")
    table.add_column("得分", style="cyan", justify="right")
    table.add_column("说明")

    table.add_row(
        "Stage 1: TF-IDF",
        f"{target_pair.tfidf_score:.3f}",
        "词汇与 n-gram 余弦相似度",
    )
    table.add_row(
        "Stage 2: 语义",
        f"{target_pair.semantic_score:.3f}" if target_pair.semantic_score is not None else "-",
        f"加权字段短语 Jaccard (后端: {detector.backend})",
    )
    table.add_row(
        "Stage 3: 行为等价",
        f"{target_pair.behavioral_score:.3f}" if target_pair.behavioral_score is not None else "-",
        "triggers + examples + resources 重叠",
    )
    table.add_row(
        "[bold]综合得分[/bold]",
        f"[bold green]{target_pair.final_score:.3f}[/bold green]",
        f"重叠类型: {target_pair.overlap_type}",
    )

    console.print(table)

    # 合并建议
    overlap_labels = {
        "full": "完全重叠",
        "partial": "部分重叠",
        "complementary": "互补功能",
        "none": "无显著重叠",
    }
    console.print(
        f"\n[bold]判定:[/bold] "
        f"{overlap_labels.get(target_pair.overlap_type, target_pair.overlap_type)}"
    )


@app.command(name="similarity-duplicates")
def similarity_duplicates(
    threshold: float = typer.Option(
        0.9, "--threshold", "-t", help="完全重复阈值"
    ),
    backend: str = typer.Option(
        "auto", "--backend", "-b", help="语义后端: auto / native / sbert"
    ),
) -> None:
    """检测注册表中的潜在重复技能."""
    from skill_manager.similarity.detector import get_similarity_detector

    detector = get_similarity_detector(backend=backend)  # type: ignore[arg-type]

    with console.status("[bold green]正在检测重复技能...[/bold green]"):
        suggestions = detector.detect_duplicates()

    if not suggestions:
        console.print("[green]✓[/green] 未检测到完全重复的技能")
        console.print(f"  语义后端: [bold]{detector.backend}[/bold]")
        return

    console.print(
        f"[yellow]🔍[/yellow] 发现 [bold red]{len(suggestions)}[/bold red] 对可能重复的技能"
    )

    for i, sug in enumerate(suggestions, start=1):
        console.print(f"\n  [bold]#{i}[/bold] {sug.recommended_action}")

    console.print(
        f"\n[dim]使用 [bold]skill-manager similarity-compare <id_a> <id_b>[/bold] 查看详细对比[/dim]"
    )


# ============================================================
# Phase 5 命令：技能合并 + 渐进优化
# ============================================================


@app.command(name="merge-preview")
def merge_preview(
    threshold: float = typer.Option(
        0.7, "--threshold", "-t", help="threshold"
    ),
    top_n: int = typer.Option(10, "--top", "-n", help="top_n"),
) -> None:
    """预览合并建议（基?Phase 4 相似度检测）."""
    from skill_manager.merge_optimize.merger import get_merge_engine
    from skill_manager.similarity.detector import get_similarity_detector

    detector = get_similarity_detector()
    merger = get_merge_engine()

    with console.status("[bold green]正在分析合并建议...[/bold green]"):
        report = detector.scan_all(threshold=threshold, top_n=top_n)

    if not report.suggestions:
        console.print("[yellow]无可用合并建议[/yellow]")
        console.print(f"  检测到 [bold]{len(report.pairs)}[/bold] 对相似技能，但无合并建议")
        return

    table = Table(title=f"合并建议 ({len(report.suggestions)} 个)")
    table.add_column("#", style="dim", justify="right")
    table.add_column("策略", style="magenta")
    table.add_column("技能", style="cyan")
    table.add_column("操作")

    strategy_labels = {
        "keep_high_performer": "[red]保留高分[/red]",
        "specialize": "[yellow]特殊化[/yellow]",
        "composite": "[cyan]组合[/cyan]",
    }

    for i, sug in enumerate(report.suggestions, start=1):
        table.add_row(
            str(i),
            strategy_labels.get(sug.strategy, sug.strategy),
            f"{sug.keep_skill_id or '-'} / {sug.deprecate_skill_id or '-'}",
            sug.recommended_action[:80],
        )

    console.print(table)
    console.print(
        f"\n[dim]使用 [bold]skill-manager merge-execute <#>[/bold] 执行合并[/dim]"
    )


@app.command(name="merge-execute")
def merge_execute(
    index: Optional[int] = typer.Argument(
        None, help="index"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="dry run"
    ),
) -> None:
    """执行技能合并."""
    from skill_manager.merge_optimize.merger import get_merge_engine
    from skill_manager.similarity.detector import get_similarity_detector

    detector = get_similarity_detector()
    merger = get_merge_engine()

    report = detector.scan_all(threshold=0.5, top_n=100)
    suggestions = report.suggestions

    if not suggestions:
        console.print("[yellow]无可用合并建议[/yellow]")
        return

    # 选择建议
    if index is not None:
        if index < 1 or index > len(suggestions):
            console.print(f"[red]✗[/red] 无效序号: {index}（共 {len(suggestions)} 条）")
            raise typer.Exit(code=1)
        selected = [suggestions[index - 1]]
    else:
        selected = suggestions

    # 预览
    for sug in selected:
        preview = merger.preview(sug)
        console.print(preview)
        console.print()

    if dry_run:
        console.print("[dim]干跑模式 — 未实际执行[/dim]")
        return

    # 执行
    results = merger.execute_all(selected)
    changed_ids = {
        skill_id
        for result in results if result.success
        for skill_id in result.version_changes
    }
    if changed_ids:
        try:
            _publish_skill_ids(changed_ids, "cli-merge")
        except RuntimeError as exc:
            console.print(f"[red]✗[/red] 合并未发布: {exc}")
            raise typer.Exit(code=1)

    for r in results:
        if r.success:
            console.print(f"[green]✓[/green] {r.message}")
        else:
            console.print(f"[red]✗[/red] {r.message}")

    console.print(
        f"\n[dim]成功: [bold]{sum(1 for r in results if r.success)}[/bold]"
        f"/{len(results)}[/dim]"
    )


@app.command(name="merge-pair")
def merge_pair(
    skill_a: str = typer.Argument(..., help="技能 A ID"),
    skill_b: str = typer.Argument(..., help="技能 B ID"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="干跑模式"
    ),
    llm: bool = typer.Option(
        False, "--llm/--no-llm",
        help="llm",
    ),
) -> None:
    """直接合并两个指定技能."""
    from skill_manager.merge_optimize.merger import MergeEngine
    from skill_manager.similarity.detector import SimilarityDetector
    from skill_manager.skill.registry import get_skill_registry

    registry = get_skill_registry()
    detector = SimilarityDetector(registry=registry, backend="native")
    report = detector.find_similar(skill_a, threshold=0.0, top_n=50)

    # 查找对应 pair 的建议
    target_suggestion = None
    for sug in report.suggestions:
        ids = {sug.keep_skill_id, sug.deprecate_skill_id,
               sug.pair.skill_a_id, sug.pair.skill_b_id}
        if skill_a in ids and skill_b in ids:
            target_suggestion = sug
            break

    if target_suggestion is None:
        console.print(
            f"[yellow]两技能无合并建议（相似度可能不足）[/yellow]"
        )
        return

    merger = MergeEngine(registry=registry)
    preview = merger.preview(target_suggestion)
    console.print(preview)

    if dry_run:
        console.print("[dim]干跑模式 — 未实际执行[/dim]")
        return

    result = merger.execute(target_suggestion)
    if result.success:
        # LLM 增强：合并成功后优化新组合技能
        if llm and result.action == "composite" and result.new_skill_id:
            try:
                from skill_manager.merge_optimize._dspy_backend import DspyBackend
                from skill_manager.merge_optimize.optimizer import get_skill_optimizer
                dspy = DspyBackend()
                if dspy.available:
                    opt = get_skill_optimizer(dspy_backend=dspy)
                    opt_result = opt.optimize_specific(result.new_skill_id)
                    if opt_result.accepted:
                        console.print(f"  [green]✓[/green] LLM 增强: {opt_result.changes_summary}")
                    else:
                        console.print(f"  [dim]LLM 增强: {opt_result.message}[/dim]")
                else:
                    console.print("  [dim]DSPy 不可用，跳过 LLM 增强[/dim]")
            except Exception:
                console.print("  [dim]LLM 增强失败，合并结果不受影响[/dim]")
        try:
            _publish_skill_ids(set(result.version_changes), "cli-merge-pair")
        except RuntimeError as exc:
            console.print(f"[red]✗[/red] 合并未发布: {exc}")
            raise typer.Exit(code=1)
        console.print(f"[green]✓[/green] {result.message}")
    else:
        console.print(f"[red]✗[/red] {result.message}")


@app.command(name="version-history")
def version_history(
    skill_id: str = typer.Argument(..., help="技能 ID"),
) -> None:
    """查看技能版本历史."""
    from skill_manager.merge_optimize.versioner import get_version_manager

    vm = get_version_manager()
    history = vm.get_history(skill_id)

    if not history:
        console.print(f"[yellow]技能 [bold]{skill_id}[/bold] 无版本历史[/yellow]")
        return

    table = Table(title=f"版本历史: [bold cyan]{skill_id}[/bold cyan]")
    table.add_column("版本", style="cyan", justify="right")
    table.add_column("时间")
    table.add_column("原因")
    table.add_column("父版本", justify="right")

    for record in history:
        table.add_row(
            f"v{record.get('version_num', 0)}",
            record.get("created_at", "")[:19],
            record.get("reason", ""),
            str(record.get("parent_version") or "-"),
        )

    console.print(table)


@app.command(name="version-rollback")
def version_rollback(
    skill_id: str = typer.Argument(..., help="技能 ID"),
    version: int = typer.Argument(..., help="目标版本"),
) -> None:
    """回滚技能到指定版本."""
    from skill_manager.merge_optimize.versioner import get_version_manager
    from skill_manager.skill.registry import get_skill_registry

    vm = get_version_manager()
    registry = get_skill_registry()

    restored = vm.rollback(skill_id, version)
    if restored is None:
        console.print(
            f"[red]✗[/red] 版本 v{version} 不存在于 {skill_id} 的历史中"
        )
        raise typer.Exit(code=1)

    registry.add_skill(restored)
    try:
        _publish_skill_ids({skill_id}, f"cli-version-rollback-{version}")
    except RuntimeError as exc:
        console.print(f"[red]✗[/red] 回滚未发布: {exc}")
        raise typer.Exit(code=1)
    console.print(
        f"[green]✓[/green] 已回滚 [bold]{skill_id}[/bold] 到 v{version}"
    )


@app.command(name="optimize-run")
def optimize_run(
    from_queue: bool = typer.Option(
        False, "--from-queue", "-q", help="从优化队列中取技能优化"
    ),
    skill_id: Optional[str] = typer.Option(
        None, "--skill-id", "-s", help="指定技能 ID"
    ),
    dimension: Optional[str] = typer.Option(
        None, "--dimension", "-d",
        help="优化维度: triggers/instructions/description/examples",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="仅预览不执行"
    ),
    llm: bool = typer.Option(
        False, "--llm/--no-llm",
        help="使用 LLM (DSPy) 增强优化（默认关闭，纯规则模式）",
    ),
) -> None:
    """运行技能优化."""
    from skill_manager.merge_optimize.optimizer import get_skill_optimizer

    # 根据 --llm flag 决定是否启用 DSPy
    dspy_backend = None
    if llm:
        from skill_manager.merge_optimize._dspy_backend import DspyBackend
        dspy_backend = DspyBackend()
        if not dspy_backend.available:
            console.print("[yellow]⚠[/yellow] DSPy 不可用，回退纯规则优化")
    optimizer = get_skill_optimizer(dspy_backend=dspy_backend)

    if dry_run:
        target_id = skill_id
        if target_id is None and from_queue:
            from skill_manager.usage.engine import get_evolution_engine
            engine = get_evolution_engine()
            queue = engine.get_queue()
            if not queue:
                console.print("[yellow]优化队列为空[/yellow]")
                return
            target_id = queue[0].get("skill_id", "")

        if target_id is None:
            console.print("[red]✗[/red] 请指定 --skill-id 或 --from-queue[/red]")
            raise typer.Exit(code=1)

        preview = optimizer.preview(target_id)
        console.print(f"[bold]优化预览: {preview.skill_id} [{preview.dimension}][/bold]")
        console.print(f"\n[bold cyan]原始:[/bold cyan]\n{preview.original_text[:300]}")
        console.print(f"\n[bold green]优化后:[/bold green]\n{preview.optimized_text[:300]}")
        console.print(f"\n[dim]{preview.diff_summary}[/dim]")
        return

    # 执行优化
    if skill_id:
        result = optimizer.optimize_specific(skill_id, dimension)
    elif from_queue:
        result = optimizer.optimize_next()
        if result is None:
            console.print("[yellow]优化队列为空[/yellow]")
            return
    else:
        console.print("[red]✗[/red] 请指定 --skill-id 或 --from-queue[/red]")
        raise typer.Exit(code=1)

    if result.accepted:
        try:
            _publish_skill_ids({result.skill_id}, "cli-optimize")
        except RuntimeError as exc:
            console.print(f"[red]✗[/red] 优化未发布: {exc}")
            raise typer.Exit(code=1)
        console.print(
            f"[green]✓[/green] {result.message} "
            f"([bold]{result.dimension}[/bold] v{result.before_version}→v{result.after_version})"
        )
        console.print(f"  {result.changes_summary}")
    else:
        console.print(f"[yellow]⚠[/yellow] {result.message}")


# ============================================================
# Phase 6 命令：遗忘引擎
# ============================================================


@app.command(name="forget-analyze")
def forget_analyze(
    min_score: float = typer.Option(
        40.0, "--score", "-s", help="评分阈值（≤此分纳入候选）"
    ),
    min_days: int = typer.Option(
        30, "--days", "-d", help="最少未使用天数"
    ),
) -> None:
    """扫描并展示可遗忘/压缩的技能候选"""
    from skill_manager.forgetting.engine import get_forgetting_engine
    from skill_manager.forgetting.models import CompressionLayer

    engine = get_forgetting_engine()

    with console.status("[bold green]正在分析遗忘候选...[/bold green]"):
        report = engine.analyze_all()

    if not report.candidates:
        console.print("[green]✓[/green] 无需要压缩的技能")
        console.print(
            f"  扫描: [bold]{report.total_skills}[/bold] 个技能，"
            f"保护: [bold]{report.skipped_protected}[/bold] 个"
        )
        return

    layer_names = {
        CompressionLayer.COMPACT: "[yellow]紧凑[/yellow]",
        CompressionLayer.SUMMARY: "[yellow]摘要[/yellow]",
        CompressionLayer.MVSR: "[red]MVSR[/red]",
    }

    table = Table(title=f"遗忘候选 ({len(report.candidates)} 个)")
    table.add_column("技能", style="cyan", no_wrap=True)
    table.add_column("评分", justify="right")
    table.add_column("未用天数", justify="right")
    table.add_column("当前层→建议层")
    table.add_column("冷却")
    table.add_column("原因")

    for dec in report.candidates:
        layer_change = (
            f"{dec.current_layer.value}→"
            f"{layer_names.get(dec.recommended_layer, dec.recommended_layer.value)}"
        )
        cooldown = "[red]是[/red]" if dec.cooldown_active else "否"
        days_str = f"{dec.days_since_last:.0f}" if dec.days_since_last is not None else "—"

        table.add_row(
            dec.skill_name or dec.skill_id,
            f"{dec.current_score:.1f}",
            days_str,
            layer_change,
            cooldown,
            dec.reason[:60],
        )

    console.print(table)
    console.print(
        f"\n[dim]保护: [bold]{report.skipped_protected}[/bold] 个 (importance=10)；"
        f"使用 [bold]skill-manager forget-execute[/bold] 执行压缩[/dim]"
    )


@app.command(name="forget-execute")
def forget_execute(
    skill_id: Optional[str] = typer.Option(
        None, "--skill-id", "-s", help="指定技能 ID"
    ),
    target_layer: Optional[str] = typer.Option(
        None, "--layer", "-l", help="目标层级: compact/summary/mvsr"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="仅预览不执行"
    ),
) -> None:
    """执行技能遗忘/压缩."""
    from skill_manager.forgetting.engine import get_forgetting_engine
    from skill_manager.forgetting.models import CompressionLayer

    engine = get_forgetting_engine()

    if skill_id:
        dec = engine.analyze_skill(skill_id)
        if dec is None:
            console.print(f"[red]✗[/red] 未找到技能: {skill_id}")
            raise typer.Exit(code=1)
        if target_layer:
            try:
                dec.recommended_layer = CompressionLayer(target_layer)
                dec.should_compress = True
            except ValueError:
                console.print(
                    f"[red]✗[/red] 无效层级: {target_layer} "
                    f"(可选: compact/summary/mvsr)"
                )
                raise typer.Exit(code=1)
        decisions = [dec]
    else:
        report = engine.analyze_all()
        decisions = [d for d in report.candidates if d.should_compress]

    if not decisions:
        console.print("[yellow]无待执行的压缩操作[/yellow]")
        return

    if dry_run:
        console.print(f"[bold]干跑模式 — 将压缩 {len(decisions)} 个技能:[/bold]")
        for d in decisions:
            console.print(
                f"  • {d.skill_name or d.skill_id}: "
                f"{d.current_layer.value} → {d.recommended_layer.value}"
            )
        return

    records = engine.execute(decisions)
    changed_ids = {
        str(record.get("skill_id"))
        for record in records if record.get("skill_id")
    }
    if changed_ids:
        try:
            _publish_skill_ids(changed_ids, "cli-forget")
        except RuntimeError as exc:
            console.print(f"[red]✗[/red] 遗忘操作未发布: {exc}")
            raise typer.Exit(code=1)
    console.print(
        f"[green]✓[/green] 已压缩 [bold]{len(records)}[/bold] 个技能"
    )
    for r in records:
        console.print(
            f"  • {r.get('skill_id')}: "
            f"{r.get('from_layer')} → {r.get('to_layer')} (v{r.get('backup_version')})"
        )


@app.command(name="forget-restore")
def forget_restore(
    skill_id: str = typer.Argument(..., help="要恢复的技能 ID"),
    to_layer: str = typer.Option("full", "--to-layer", help="目标层级 (full, compact, summary, mvsr)"),
) -> None:
    """从版本历史恢复被压缩的技能."""
    from skill_manager.forgetting.engine import get_forgetting_engine
    from skill_manager.forgetting.models import CompressionLayer

    try:
        layer_enum = CompressionLayer(to_layer.lower())
    except ValueError:
        console.print(f"[red]✗[/red] 无效的层级: {to_layer}。允许的值: full, compact, summary, mvsr")
        raise typer.Exit(code=1)

    engine = get_forgetting_engine()
    restored = engine.restore(skill_id, to_layer=layer_enum)

    if restored is None:
        console.print(
            f"[red]✗[/red] 无法恢复 [bold]{skill_id}[/bold]: "
            f"未找到原始 instructions 备份"
        )
        raise typer.Exit(code=1)

    try:
        _publish_skill_ids({skill_id}, f"cli-forget-restore-{layer_enum.value}")
    except RuntimeError as exc:
        console.print(f"[red]✗[/red] 恢复未发布: {exc}")
        raise typer.Exit(code=1)

    console.print(
        f"[green]✓[/green] 已恢复 [bold]{skill_id}[/bold] 到 {layer_enum.value} 版"
    )


@app.command(name="forget-log")
def forget_log(
    skill_id: Optional[str] = typer.Argument(
        None, help="技能 ID（省略则显示全部）"
    ),
    limit: int = typer.Option(20, "--limit", "-n", help="显示最近 N 条"),
) -> None:
    """查看遗忘/压缩操作历史."""
    from skill_manager.forgetting.engine import get_forgetting_engine

    engine = get_forgetting_engine()
    records = engine.get_log(skill_id=skill_id, limit=limit)

    if not records:
        console.print("[yellow]无遗忘操作记录[/yellow]")
        return

    title = "遗忘审计日志" if skill_id is None else f"遗忘审计: {skill_id}"
    table = Table(title=title)
    table.add_column("时间", style="cyan")
    table.add_column("技能", no_wrap=True)
    table.add_column("操作", style="magenta")
    table.add_column("层级变化")
    table.add_column("备份版本", justify="right")

    for r in records:
        action_label = {
            "compress": "[yellow]压缩[/yellow]",
            "restore": "[green]恢复[/green]",
        }.get(r.get("action", ""), r.get("action", ""))

        table.add_row(
            r.get("timestamp", "")[:19],
            r.get("skill_id", ""),
            action_label,
            f"{r.get('from_layer', '')} → {r.get('to_layer', '')}",
            str(r.get("backup_version", "—")),
        )

    console.print(table)


@app.command(name="forget-preview")
def forget_preview(
    skill_id: str = typer.Argument(..., help="技能 ID"),
    layer: str = typer.Argument(..., help="目标层级: compact/summary/mvsr"),
) -> None:
    """预览指定技能压缩后的样子."""
    from skill_manager.forgetting.compressor import ProgressiveSummarizer
    from skill_manager.forgetting.models import CompressionLayer
    from skill_manager.skill.registry import get_skill_registry

    registry = get_skill_registry()
    skill = registry.get_by_id(skill_id)
    if skill is None:
        console.print(f"[red]✗[/red] 未找到技能: {skill_id}")
        raise typer.Exit(code=1)

    try:
        target = CompressionLayer(layer)
    except ValueError:
        console.print(
            f"[red]✗[/red] 无效层级: {layer} (可选: compact/summary/mvsr)"
        )
        raise typer.Exit(code=1)

    summarizer = ProgressiveSummarizer()
    preview = summarizer.preview(skill, target)
    console.print(preview)


# ============================================================
# Phase 2.5 命令：技能挖掘（从使用日志发现候选技能）
# ============================================================


@app.command(name="skill-miner")
def skill_miner_scan(
    days: int = typer.Option(30, "--days", "-d", help="统计最近 N 天"),
    min_freq: int = typer.Option(3, "--min-freq", "-m", help="最低出现次数阈值"),
    dry_run: bool = typer.Option(False, "--dry-run", help="仅预览不写入文件"),
) -> None:
    """扫描使用日志，发现高频技能候选."""
    from skill_manager.usage.skill_miner import get_skill_miner

    miner = get_skill_miner(days=days, min_freq=min_freq)
    candidates = miner.scan()

    if not candidates:
        console.print("[green]✓[/green] 未发现符合条件的技能候选")
        console.print(f"  扫描窗口: {days}天, 最低频率: {min_freq}次")
        return

    table = Table(title=f"技能候选 ({len(candidates)} 个) — {days}天内出现≥{min_freq}次")
    table.add_column("技能 ID", style="cyan", no_wrap=True)
    table.add_column("名称")
    table.add_column("频率", justify="right", style="green")
    table.add_column("状态")

    for c in candidates:
        freq = c.metadata.get("_sm_freq", "?")
        status = "✓ 已注册" if not str(c.instructions).startswith("[AUTO-MINED]") else "[yellow]新发现[/yellow]"
        table.add_row(c.id, c.name, str(freq), status)

    console.print(table)

    if dry_run:
        console.print("\n[dim]干跑模式 — 未写入文件[/dim]")
        return

    count = miner.persist(candidates)
    console.print(f"\n[green]✓[/green] 已写入 [bold]{count}[/bold] 个候选到 data/skills/_candidates/")
    console.print("[dim]候选技能标记: _sm_candidate=True, _sm_source=auto_mined[/dim]")


# ============================================================
# 全自动后台守护进程
# ============================================================


@app.command(name="daemon")
def daemon(
    similarity_interval: Optional[int] = typer.Option(
        None, "--similarity-interval", "-si",
        help="相似度扫描间隔（秒，默认3600）",
    ),
    optimize_interval: Optional[int] = typer.Option(
        None, "--optimize-interval", "-oi",
        help="优化间隔（秒，默认900）",
    ),
    forget_interval: Optional[int] = typer.Option(
        None, "--forget-interval", "-fi",
        help="遗忘扫描间隔（秒，默认86400=每天）",
    ),
    loop_sleep: int = typer.Option(
        60, "--loop-sleep", "-ls",
        help="主循环休眠间隔（秒，默认60）",
    ),
    skill_miner_interval: Optional[int] = typer.Option(
        None, "--skill-miner-interval", "-smi",
        help="技能挖掘间隔（秒，默认86400=每天）",
    ),
) -> None:
    """启动全自动后台守护进程（Ctrl+C 停止）.

    部署后无需任何手动操作，系统自动执行：
    - 相似度扫描 + 自动合并去重
    - 反馈入队 + 渐进指令优化
    - 遗忘分析 + 渐进压缩
    """
    import os

    if similarity_interval is not None:
        os.environ["SKILL_DAEMON_SIMILARITY_INTERVAL"] = str(similarity_interval)
    if optimize_interval is not None:
        os.environ["SKILL_DAEMON_OPTIMIZE_INTERVAL"] = str(optimize_interval)
    if forget_interval is not None:
        os.environ["SKILL_DAEMON_FORGET_INTERVAL"] = str(forget_interval)
    if loop_sleep:
        os.environ["SKILL_DAEMON_LOOP_SLEEP"] = str(loop_sleep)
    if skill_miner_interval is not None:
        os.environ["SKILL_DAEMON_SKILL_MINER_INTERVAL"] = str(skill_miner_interval)

    from skill_manager.scheduler import SkillDaemon

    console.print("[green]✓[/green] 守护进程已启动")
    console.print(f"  日志文件: [dim]data/daemon.log[/dim]")
    console.print(f"  相似度扫描: 每 {similarity_interval or 3600}s")
    console.print(f"  优化: 每 {optimize_interval or 900}s")
    console.print(f"  遗忘: 每 {forget_interval or 86400}s (每天)")
    console.print(f"  技能挖掘: 每 {skill_miner_interval or 86400}s (每天)")
    console.print("\n[dim]按 Ctrl+C 停止[/dim]\n")

    daemon_instance = SkillDaemon()
    daemon_instance.run()


# ============================================================
# P2 命令：参数暴露与可观测性
# ============================================================


@app.command(name="set-importance")
def set_importance(
    skill_id: str = typer.Argument(..., help="技能 ID"),
    value: int = typer.Argument(..., help="重要性评分 (0-10)"),
) -> None:
    """设置技能的手动重要性评分 (importance)."""
    from skill_manager.skill.registry import get_skill_registry
    from skill_manager.adapters.registry import get_adapter_registry

    if not 0 <= value <= 10:
        console.print("[red]✗[/red] 重要性评分必须在 0 到 10 之间")
        raise typer.Exit(code=1)

    registry = get_skill_registry()
    adapter_registry = get_adapter_registry()

    skill = registry.get_by_id(skill_id)
    if skill is None:
        console.print(f"[red]✗[/red] 未找到技能: {skill_id}")
        raise typer.Exit(code=1)

    skill.metadata["importance"] = value
    _persist_skill(skill, adapter_registry)
    console.print(f"[green]✓[/green] 已将技能 [bold]{skill_id}[/bold] 的重要性设置为 {value}")


@app.command(name="daemon-status")
def daemon_status() -> None:
    """查看后台守护进程健康状态."""
    from skill_manager.skill.registry import get_skill_registry
    from skill_manager.scheduler import get_daemon_status
    
    registry = get_skill_registry()
    status = get_daemon_status()
    
    table = Table(title="守护进程状态")
    table.add_column("指标", style="cyan")
    table.add_column("状态/值", style="green")

    table.add_row("注册技能数", str(len(registry)))
    table.add_row("进程状态", "Running" if status.get("is_running") else "[red]Stopped[/red]")
    table.add_row("上次相似度扫描", str(status.get("last_similarity_at", "Never")))
    table.add_row("上次优化操作", str(status.get("last_optimize_at", "Never")))
    table.add_row("上次遗忘扫描", str(status.get("last_forget_at", "Never")))
    table.add_row("A/B Fail-open 计数", str(status.get("ab_gate_fail_open_count", 0)))
    table.add_row("进化队列大小", str(status.get("evolution_queue_size", 0)))

    console.print(table)


@app.command(name="gui")
def gui(
    port: int = typer.Option(8501, "--port", "-p", help="Web 服务端口"),
    host: str = typer.Option("localhost", "--host", help="绑定地址"),
) -> None:
    """启动 Streamlit 图形界面（需 pip install -e ".[gui]"）.

    请从项目根目录运行，数据目录位于 ./data。
    """
    import subprocess
    import sys
    from pathlib import Path as _Path

    app_path = _Path(__file__).parent / "gui" / "app.py"

    try:
        import streamlit  # noqa: F401
    except ImportError:
        console.print("[red]✗[/red] 未安装 Streamlit，请先执行: [bold]pip install -e \".[gui]\"[/bold]")
        raise typer.Exit(code=1)

    console.print(f"[green]✓[/green] 启动 GUI: http://{host}:{port}")
    console.print("[dim]按 Ctrl+C 停止[/dim]")

    subprocess.run(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(app_path),
            "--server.port",
            str(port),
            "--server.address",
            host,
        ]
    )


def main() -> None:
    """CLI 入口."""
    app()


if __name__ == "__main__":
    main()
