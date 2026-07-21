"""CursorAdapter 测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.cursor import CursorAdapter

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def cursor_adapter() -> CursorAdapter:
    return CursorAdapter()


@pytest.fixture
def sample_content() -> str:
    return (FIXTURES_DIR / "sample_cursor_rule.mdc").read_text(encoding="utf-8")


class TestCursorAdapter:
    def test_parse_globs_as_triggers(self, cursor_adapter: CursorAdapter, sample_content: str) -> None:
        skill = cursor_adapter.parse(sample_content)
        assert skill.name == "python-style-guide"
        assert skill.source_format == "cursor"
        # globs 被解析为 triggers（逗号分隔）
        assert len(skill.triggers) >= 1

    def test_serialize_roundtrip(self, cursor_adapter: CursorAdapter, sample_content: str) -> None:
        skill = cursor_adapter.parse(sample_content)
        serialized = cursor_adapter.serialize(skill)
        restored = cursor_adapter.parse(serialized)
        assert restored.name == skill.name
