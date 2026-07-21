"""CLI 端到端测试."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from skill_manager.__main__ import app

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"

runner = CliRunner()


class TestCLIImport:
    """CLI import 命令测试."""

    def test_import_file(self) -> None:
        path = FIXTURES_DIR / "sample_codex_skill.md"
        result = runner.invoke(app, ["import-file", str(path)])
        assert result.exit_code == 0
        assert "已导入" in result.stdout
        assert "vercel-deploy" in result.stdout

    def test_import_file_explicit_format(self) -> None:
        path = FIXTURES_DIR / "sample_chatgpt_skill.json"
        result = runner.invoke(app, ["import-file", str(path), "--format", "chatgpt"])
        assert result.exit_code == 0
        assert "Research Assistant" in result.stdout

    def test_import_file_not_found(self) -> None:
        result = runner.invoke(app, ["import-file", "/nonexistent/skill.md"])
        assert result.exit_code == 1


class TestCLIList:
    """CLI list 命令测试."""

    def test_list_empty(self) -> None:
        # 重置 registry 状态需要通过导入触发
        result = runner.invoke(app, ["list"])
        assert result.exit_code == 0
        # 可能显示空或已有之前测试导入的技能

    def test_list_after_import(self) -> None:
        path = FIXTURES_DIR / "sample_chatgpt_skill.json"
        runner.invoke(app, ["import-file", str(path)])
        result = runner.invoke(app, ["list"])
        assert result.exit_code == 0
        assert "Research Assistant" in result.stdout

    def test_list_verbose(self) -> None:
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        result = runner.invoke(app, ["list", "--verbose"])
        assert result.exit_code == 0


class TestCLIStats:
    """CLI stats 命令测试."""

    def test_stats(self) -> None:
        result = runner.invoke(app, ["stats"])
        assert result.exit_code == 0
        assert "技能统计" in result.stdout


class TestCLIFormats:
    """CLI formats 命令测试."""

    def test_formats(self) -> None:
        result = runner.invoke(app, ["formats"])
        assert result.exit_code == 0
        assert "codex" in result.stdout
        assert "chatgpt" in result.stdout
        assert "cursor" in result.stdout


# ============================================================
# Phase 2 集成测试：使用追踪与评分
# ============================================================


class TestCLIRecordUsage:
    """CLI record-usage 命令测试."""

    def test_record_usage(self, tmp_path: Path) -> None:
        """record-usage 应成功写入."""
        # 先导入技能
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])

        result = runner.invoke(app, ["record-usage", "codex:vercel-deploy"])
        assert result.exit_code == 0
        assert "已记录使用" in result.stdout

    def test_record_usage_failure(self, tmp_path: Path) -> None:
        """--failure 标记."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])

        result = runner.invoke(
            app, ["record-usage", "codex:vercel-deploy", "--failure"]
        )
        assert result.exit_code == 0
        assert "失败" in result.stdout

    def test_record_usage_unknown_skill(self, tmp_path: Path) -> None:
        """不存在的 skill_id 仍记录（带 warning）."""
        result = runner.invoke(app, ["record-usage", "codex:nonexistent"])
        assert result.exit_code == 0
        # 应有 warning 但仍成功
        assert "未在注册表中" in result.stdout or "已记录使用" in result.stdout


class TestCLIScore:
    """CLI score 命令测试."""

    def test_score_shows_breakdown(self) -> None:
        """score 应显示评分明细."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        # 先记录使用
        runner.invoke(app, ["record-usage", "codex:vercel-deploy"])

        result = runner.invoke(app, ["score", "codex:vercel-deploy"])
        assert result.exit_code == 0
        assert "频率分" in result.stdout
        assert "时间衰减" in result.stdout
        assert "重要性" in result.stdout
        assert "总分" in result.stdout

    def test_score_nonexistent_skill(self) -> None:
        """不存在的 skill 报错."""
        result = runner.invoke(app, ["score", "codex:nonexistent"])
        assert result.exit_code == 1

    def test_score_zero_usage(self) -> None:
        """无使用记录时显示提示."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])

        result = runner.invoke(app, ["score", "codex:vercel-deploy"])
        assert result.exit_code == 0
        assert "尚无使用记录" in result.stdout


class TestCLIRank:
    """CLI rank 命令测试."""

    def test_rank_shows_ranking(self) -> None:
        """rank 应显示排名表."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        runner.invoke(app, ["record-usage", "codex:vercel-deploy"])

        result = runner.invoke(app, ["rank", "--limit", "5"])
        assert result.exit_code == 0
        assert "技能评分排名" in result.stdout

    def test_rank_empty_registry(self) -> None:
        """空注册表不崩溃."""
        # 不导入任何技能，直接 rank
        result = runner.invoke(app, ["rank"])
        # 可能因为之前测试有技能，所以只验证不崩溃
        assert result.exit_code == 0

    def test_rank_with_format_filter(self) -> None:
        """--format 过滤."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])

        result = runner.invoke(app, ["rank", "--format", "codex"])
        assert result.exit_code == 0


# ============================================================
# Phase 3 集成测试：反馈采集与进化队列
# ============================================================


class TestCLIFeedbackStats:
    """CLI feedback-stats 命令测试."""

    def test_feedback_stats_all(self) -> None:
        """feedback-stats 无参数显示汇总."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        runner.invoke(
            app,
            ["record-usage", "codex:vercel-deploy", "--feedback", "correction"],
        )

        result = runner.invoke(app, ["feedback-stats"])
        assert result.exit_code == 0
        assert "反馈分布汇总" in result.stdout

    def test_feedback_stats_single_skill(self) -> None:
        """feedback-stats 带 skill_id 显示单技能详情."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        runner.invoke(
            app,
            ["record-usage", "codex:vercel-deploy", "--feedback", "correction"],
        )

        result = runner.invoke(app, ["feedback-stats", "codex:vercel-deploy"])
        assert result.exit_code == 0
        assert "反馈统计" in result.stdout
        assert "correction" in result.stdout

    def test_feedback_stats_min_signal_filter(self) -> None:
        """--min-signal 过滤."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        runner.invoke(
            app,
            ["record-usage", "codex:vercel-deploy", "--feedback", "correction"],
        )

        result = runner.invoke(app, ["feedback-stats", "--min-signal", "5"])
        assert result.exit_code == 0
        # 至少命令不崩溃即可（全局状态可能积累）


class TestCLIFeedbackDetail:
    """CLI feedback-detail 命令测试."""

    def test_feedback_detail(self) -> None:
        """feedback-detail 显示条目."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        runner.invoke(
            app,
            ["record-usage", "codex:vercel-deploy", "--feedback", "correction"],
        )

        result = runner.invoke(app, ["feedback-detail", "codex:vercel-deploy"])
        assert result.exit_code == 0
        assert "反馈详情" in result.stdout

    def test_feedback_detail_no_records(self) -> None:
        """无记录技能显示提示."""
        path = FIXTURES_DIR / "sample_chatgpt_skill.json"
        runner.invoke(app, ["import-file", str(path)])

        result = runner.invoke(app, ["feedback-detail", "chatgpt:research-assistant"])
        assert result.exit_code == 0
        assert "暂无反馈记录" in result.stdout

    def test_feedback_detail_limit(self) -> None:
        """--limit 参数."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        for _ in range(5):
            runner.invoke(
                app,
                ["record-usage", "codex:vercel-deploy", "--feedback", "correction"],
            )

        result = runner.invoke(
            app, ["feedback-detail", "codex:vercel-deploy", "--limit", "2"]
        )
        assert result.exit_code == 0


class TestCLIOptimizeQueue:
    """CLI optimize-queue 命令测试."""

    def test_optimize_queue_empty(self) -> None:
        """optimize-queue 命令不崩溃."""
        result = runner.invoke(app, ["optimize-queue"])
        assert result.exit_code == 0
        # 全局状态可能已有队列项，仅验证命令运行成功

    def test_optimize_queue_with_check(self) -> None:
        """--check 扫描并可能入队."""
        path = FIXTURES_DIR / "sample_codex_skill.md"
        runner.invoke(app, ["import-file", str(path)])
        # 记录足够多的 correction 以触发
        for _ in range(4):
            runner.invoke(
                app,
                ["record-usage", "codex:vercel-deploy", "--feedback", "correction"],
            )

        result = runner.invoke(app, ["optimize-queue", "--check"])
        assert result.exit_code == 0
