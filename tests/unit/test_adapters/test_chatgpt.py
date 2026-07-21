"""ChatGPTAdapter 测试."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_manager.adapters.base import AdapterParseError
from skill_manager.adapters.chatgpt_adapter import ChatGPTAdapter

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def chatgpt_adapter() -> ChatGPTAdapter:
    return ChatGPTAdapter()


@pytest.fixture
def sample_chatgpt_content() -> str:
    path = FIXTURES_DIR / "sample_chatgpt_skill.json"
    return path.read_text(encoding="utf-8")


class TestChatGPTAdapterParse:
    """ChatGPT 适配器解析测试."""

    def test_parse_minimal_gpt(self, chatgpt_adapter: ChatGPTAdapter) -> None:
        content = json.dumps({
            "name": "My GPT",
            "instructions": "Be helpful.",
        })
        skill = chatgpt_adapter.parse(content)
        assert skill.name == "My GPT"
        assert skill.instructions == "Be helpful."
        assert skill.description == ""
        assert skill.source_format == "chatgpt"
        assert skill.triggers == []
        assert skill.examples == []
        assert skill.resources == []

    def test_parse_full_gpt(self, chatgpt_adapter: ChatGPTAdapter, sample_chatgpt_content: str) -> None:
        skill = chatgpt_adapter.parse(sample_chatgpt_content, source_path="/test/gpt.json")

        assert skill.name == "Research Assistant"
        assert "research assistant" in skill.description.lower()
        assert "research assistant" in skill.instructions.lower()
        assert len(skill.examples) == 3
        assert skill.examples[0].input.startswith("Find recent papers")
        assert len(skill.resources) == 2
        assert "uploads/ml_papers_2025.pdf" in skill.resources
        assert skill.source_format == "chatgpt"
        assert skill.source_path == "/test/gpt.json"
        assert skill.metadata["capabilities"] == {
            "code_interpreter": True,
            "web_browsing": True,
            "dalle": False,
        }

    def test_parse_without_name_uses_filename(self, chatgpt_adapter: ChatGPTAdapter) -> None:
        content = json.dumps({"instructions": "Be helpful."})
        skill = chatgpt_adapter.parse(content, source_path="/path/to/my-gpt.json")
        assert skill.name == "my-gpt"

    def test_parse_invalid_json_raises(self, chatgpt_adapter: ChatGPTAdapter) -> None:
        with pytest.raises(AdapterParseError):
            chatgpt_adapter.parse("{ invalid json }")

    def test_parse_non_object_raises(self, chatgpt_adapter: ChatGPTAdapter) -> None:
        with pytest.raises(AdapterParseError):
            chatgpt_adapter.parse("[1, 2, 3]")

    def test_parse_empty_instructions_warns(self, chatgpt_adapter: ChatGPTAdapter, caplog: pytest.LogCaptureFixture) -> None:
        import logging
        caplog.set_level(logging.WARNING)
        content = json.dumps({"name": "Empty GPT"})
        skill = chatgpt_adapter.parse(content)
        assert skill.instructions == ""
        assert any("instructions 为空" in record.message for record in caplog.records)


class TestChatGPTAdapterSerialize:
    """ChatGPT 适配器序列化测试."""

    def test_serialize_roundtrip(self, chatgpt_adapter: ChatGPTAdapter, sample_chatgpt_content: str) -> None:
        """验证 parse → serialize → parse 往返."""
        skill = chatgpt_adapter.parse(sample_chatgpt_content)
        serialized = chatgpt_adapter.serialize(skill)
        restored = chatgpt_adapter.parse(serialized)

        assert restored.name == skill.name
        assert restored.description == skill.description
        assert restored.instructions == skill.instructions
        assert len(restored.examples) == len(skill.examples)
        assert restored.resources == skill.resources

    def test_serialize_produces_valid_json(self, chatgpt_adapter: ChatGPTAdapter, sample_chatgpt_content: str) -> None:
        skill = chatgpt_adapter.parse(sample_chatgpt_content)
        serialized = chatgpt_adapter.serialize(skill)

        data = json.loads(serialized)
        assert data["name"] == "Research Assistant"
        assert "instructions" in data
        assert "conversation_starters" in data


class TestChatGPTAdapterDetect:
    """ChatGPT 适配器格式检测测试."""

    def test_detect_valid_gpt_json(self) -> None:
        content = json.dumps({"name": "Test", "instructions": "Be helpful."})
        assert ChatGPTAdapter.detect(content)

    def test_detect_json_without_instructions(self) -> None:
        content = json.dumps({"name": "Test", "description": "Just a desc"})
        assert not ChatGPTAdapter.detect(content)

    def test_detect_yaml_frontmatter(self) -> None:
        """不应将 SKILL.md 误判为 ChatGPT JSON."""
        content = "---\nname: test\n---\n\nBody."
        assert not ChatGPTAdapter.detect(content)

    def test_detect_plain_text(self) -> None:
        assert not ChatGPTAdapter.detect("Just some plain text.")

    def test_detect_empty_content(self) -> None:
        assert not ChatGPTAdapter.detect("")
