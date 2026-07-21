"""ForgettingEngine + ProgressiveSummarizer 单元测试."""

from __future__ import annotations

from pathlib import Path

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.forgetting.compressor import ProgressiveSummarizer
from skill_manager.forgetting.models import CompressionLayer


def _make_skill(
    skill_id: str = "codex:test",
    name: str = "Test Skill",
    instructions: str = "",
    triggers: list[str] | None = None,
    importance: int = 5,
) -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        instructions=instructions,
        source_format=skill_id.split(":")[0],
        triggers=triggers or [],
        metadata={"importance": importance},
    )


class TestProgressiveSummarizer:
    def test_compress_compact_bolds_top(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(
            instructions="Deploy the app.\n\nRun tests.\n\n必须 verify.\n\nExtra notes.",
            triggers=["deploy", "verify"],
        )
        compressed = s.compress(skill, CompressionLayer.COMPACT)
        # top 40% 段落应被加粗
        assert "**" in compressed.instructions
        assert compressed.metadata["_sm_forget_layer"] == "compact"

    def test_compress_summary_highlights_constraints(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(
            instructions="Step one.\n\n必须 check.\n\n禁止 skip.\n\nExtra.",
            triggers=["check"],
        )
        compressed = s.compress(skill, CompressionLayer.SUMMARY)
        # 约束词应被高亮
        assert "⚠️" in compressed.instructions
        assert compressed.metadata["_sm_forget_layer"] == "summary"

    def test_compress_mvsr_includes_triggers(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(
            instructions="Deploy to vercel.\n\nRun the build.\n\n必须 verify.",
            triggers=["deploy", "build", "verify"],
        )
        compressed = s.compress(skill, CompressionLayer.MVSR, backup_version=3)
        assert "[摘要]" in compressed.instructions
        assert "[触发条件]" in compressed.instructions
        assert "deploy" in compressed.instructions
        assert "[备份]" in compressed.instructions
        assert "v3" in compressed.instructions

    def test_compress_mvsr_max_chars(self) -> None:
        s = ProgressiveSummarizer()
        long_instr = "x" * 800
        skill = _make_skill(instructions=long_instr)
        compressed = s.compress(skill, CompressionLayer.MVSR)
        assert len(compressed.instructions) <= 503  # 500 + "..." 截断

    def test_compress_preserves_original_backup(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(instructions="Original instructions.")
        compressed = s.compress(skill, CompressionLayer.COMPACT)
        assert "_sm_forget_original_instructions" in compressed.metadata
        assert compressed.metadata["_sm_forget_original_instructions"] == "Original instructions."

    def test_compress_empty_instructions(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(instructions="")
        compressed = s.compress(skill, CompressionLayer.COMPACT)
        assert compressed.metadata["_sm_forget_layer"] == "compact"

    def test_compress_full_restores_original(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(instructions="Original full text.")
        compressed = s.compress(skill, CompressionLayer.COMPACT)
        assert compressed.instructions != "Original full text."  # 已压缩

        restored = s.compress(compressed, CompressionLayer.FULL)
        assert restored.instructions == "Original full text."

    def test_preview_returns_text(self) -> None:
        s = ProgressiveSummarizer()
        skill = _make_skill(instructions="Some instructions here.")
        preview = s.preview(skill, CompressionLayer.COMPACT)
        assert "紧凑" in preview
        assert "Some instructions" in preview


class TestParagraphScoring:
    def test_trigger_keywords_scored_higher(self) -> None:
        s = ProgressiveSummarizer()
        paras = ["deploy the app", "hello world"]
        scored = s._score_paragraphs(paras, ["deploy"])
        # "deploy the app" should score higher
        assert scored[0][0] == 0  # index 0 has deploy keyword

    def test_constraint_words_scored(self) -> None:
        s = ProgressiveSummarizer()
        paras = ["必须 do this", "just a note"]
        scored = s._score_paragraphs(paras, [])
        assert scored[0][0] == 0  # 必须 boosts score

    def test_code_block_scored(self) -> None:
        s = ProgressiveSummarizer()
        paras = ["```\ncode\n```", "plain text"]
        scored = s._score_paragraphs(paras, [])
        assert scored[0][0] == 0  # code block scores higher
