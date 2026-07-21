"""QoderAdapter 测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.qoder import QoderAdapter

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def qoder_adapter() -> QoderAdapter:
    return QoderAdapter()


@pytest.fixture
def sample_content() -> str:
    return (FIXTURES_DIR / "sample_codex_skill.md").read_text(encoding="utf-8")


class TestQoderAdapter:
    def test_parse(self, qoder_adapter: QoderAdapter, sample_content: str) -> None:
        skill = qoder_adapter.parse(sample_content)
        assert skill.name == "vercel-deploy"
        assert skill.source_format == "qoder"

    def test_serialize_roundtrip(self, qoder_adapter: QoderAdapter, sample_content: str) -> None:
        skill = qoder_adapter.parse(sample_content)
        serialized = qoder_adapter.serialize(skill)
        restored = qoder_adapter.parse(serialized)
        assert restored.name == skill.name
