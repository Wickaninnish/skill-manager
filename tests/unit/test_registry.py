"""AdapterRegistry 测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.registry import AdapterRegistry, get_adapter_registry
from skill_manager.skill.registry import SkillRegistry

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"


@pytest.fixture
def registry() -> AdapterRegistry:
    return AdapterRegistry()


class TestAdapterRegistry:
    """AdapterRegistry 测试."""

    def test_list_formats(self, registry: AdapterRegistry) -> None:
        formats = registry.list_formats()
        assert "codex" in formats
        assert "chatgpt" in formats
        assert "qoder" in formats
        assert "cursor" in formats
        assert "claude" in formats
        assert "copilot" in formats

    def test_get_valid_adapter(self, registry: AdapterRegistry) -> None:
        adapter = registry.get("chatgpt")
        assert adapter is not None

    def test_get_invalid_adapter_raises(self, registry: AdapterRegistry) -> None:
        with pytest.raises(KeyError):
            registry.get("nonexistent")

    def test_register_custom_adapter(self, registry: AdapterRegistry) -> None:
        # 注册一个已存在的适配器作为自定义
        adapter = registry.get("codex")
        registry.register("my-codex", adapter)
        assert "my-codex" in registry.list_formats()
        assert registry.get("my-codex") is adapter


class TestAdapterRegistryDetect:
    """格式自动检测测试."""

    def test_detect_codex_skill_md(self, registry: AdapterRegistry) -> None:
        content = (FIXTURES_DIR / "sample_codex_skill.md").read_text(encoding="utf-8")
        fmt = registry.detect_format(content, "/path/SKILL.md")
        assert fmt == "codex"

    def test_detect_chatgpt_json(self, registry: AdapterRegistry) -> None:
        content = (FIXTURES_DIR / "sample_chatgpt_skill.json").read_text(encoding="utf-8")
        fmt = registry.detect_format(content, "/path/gpt.json")
        assert fmt == "chatgpt"

    def test_detect_cursor_mdc(self, registry: AdapterRegistry) -> None:
        content = (FIXTURES_DIR / "sample_cursor_rule.mdc").read_text(encoding="utf-8")
        fmt = registry.detect_format(content, "/path/rules/python.mdc")
        assert fmt == "cursor"

    def test_detect_copilot_instructions(self, registry: AdapterRegistry) -> None:
        content = (FIXTURES_DIR / "sample_copilot_instruction.md").read_text(encoding="utf-8")
        fmt = registry.detect_format(content, "/path/copilot-instructions.md")
        assert fmt == "copilot"

    def test_detect_unknown_format_raises(self, registry: AdapterRegistry) -> None:
        with pytest.raises(ValueError, match="无法检测"):
            registry.detect_format("Just some random text", "/path/random.txt")

    def test_detect_chatgpt_json_no_extension(self, registry: AdapterRegistry) -> None:
        content = (FIXTURES_DIR / "sample_chatgpt_skill.json").read_text(encoding="utf-8")
        fmt = registry.detect_format(content, "")  # 无文件路径
        assert fmt == "chatgpt"


class TestAdapterRegistryParseFile:
    """文件解析测试."""

    def test_parse_file_auto_detect(self, registry: AdapterRegistry) -> None:
        path = FIXTURES_DIR / "sample_codex_skill.md"
        skill = registry.parse_file(path)
        assert skill.name == "vercel-deploy"

    def test_parse_file_explicit_format(self, registry: AdapterRegistry) -> None:
        path = FIXTURES_DIR / "sample_chatgpt_skill.json"
        skill = registry.parse_file(path, format_name="chatgpt")
        assert skill.name == "Research Assistant"

    def test_serialize_skill(self, registry: AdapterRegistry) -> None:
        path = FIXTURES_DIR / "sample_codex_skill.md"
        skill = registry.parse_file(path)
        serialized = registry.serialize_skill(skill, "codex")
        assert serialized.startswith("---")


class TestGlobalSingleton:
    """全局单例测试."""

    def test_get_adapter_registry_returns_same_instance(self) -> None:
        r1 = get_adapter_registry()
        r2 = get_adapter_registry()
        assert r1 is r2


def test_registry_replacing_id_does_not_duplicate_format_index() -> None:
    adapter_registry = AdapterRegistry()
    path = FIXTURES_DIR / "sample_codex_skill.md"
    first = adapter_registry.parse_file(path, format_name="codex")
    second = first.model_copy(deep=True)
    second.description = "updated"
    registry = SkillRegistry()

    registry.add_skill(first)
    registry.add_skill(second)

    assert registry.count() == 1
    assert registry.get_by_format("codex") == [second]
