"""CopilotAdapter 测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.copilot import CopilotAdapter

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def copilot_adapter() -> CopilotAdapter:
    return CopilotAdapter()


@pytest.fixture
def sample_content() -> str:
    return (FIXTURES_DIR / "sample_copilot_instruction.md").read_text(encoding="utf-8")


class TestCopilotAdapter:
    def test_parse_applyto_as_triggers(self, copilot_adapter: CopilotAdapter, sample_content: str) -> None:
        skill = copilot_adapter.parse(sample_content)
        assert skill.name == "copilot-api-design"
        assert skill.source_format == "copilot"
        # applyTo 被解析为 triggers
        assert len(skill.triggers) >= 1

    def test_serialize_roundtrip(self, copilot_adapter: CopilotAdapter, sample_content: str) -> None:
        skill = copilot_adapter.parse(sample_content)
        serialized = copilot_adapter.serialize(skill)
        restored = copilot_adapter.parse(serialized)
        assert restored.name == skill.name
