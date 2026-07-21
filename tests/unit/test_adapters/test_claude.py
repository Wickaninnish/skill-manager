"""ClaudeAdapter 测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.claude import ClaudeAdapter

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def claude_adapter() -> ClaudeAdapter:
    return ClaudeAdapter()


@pytest.fixture
def sample_content() -> str:
    return (FIXTURES_DIR / "sample_claude_skill.md").read_text(encoding="utf-8")


class TestClaudeAdapter:
    def test_parse(self, claude_adapter: ClaudeAdapter, sample_content: str) -> None:
        skill = claude_adapter.parse(sample_content)
        assert skill.name == "code-review"
        assert skill.source_format == "claude"
        assert "review" in skill.triggers

    def test_serialize_roundtrip(self, claude_adapter: ClaudeAdapter, sample_content: str) -> None:
        skill = claude_adapter.parse(sample_content)
        serialized = claude_adapter.serialize(skill)
        restored = claude_adapter.parse(serialized)
        assert restored.name == skill.name
