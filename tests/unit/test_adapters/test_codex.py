"""YamlFrontmatterAdapter (Codex) 测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.base import AdapterParseError
from skill_manager.adapters.platforms import PLATFORM_PROFILES
from skill_manager.adapters.yaml_adapter import YamlFrontmatterAdapter

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def codex_adapter() -> YamlFrontmatterAdapter:
    return YamlFrontmatterAdapter(PLATFORM_PROFILES["codex"])


@pytest.fixture
def sample_codex_content() -> str:
    path = FIXTURES_DIR / "sample_codex_skill.md"
    return path.read_text(encoding="utf-8")


class TestCodexAdapterParse:
    """Codex 适配器解析测试."""

    def test_parse_minimal_skill(self, codex_adapter: YamlFrontmatterAdapter) -> None:
        content = "---\nname: test-skill\ndescription: A test skill\n---\n\nDo something useful."
        skill = codex_adapter.parse(content)

        assert skill.name == "test-skill"
        assert skill.description == "A test skill"
        assert skill.instructions == "Do something useful."
        assert skill.source_format == "codex"
        assert skill.triggers == []

    def test_parse_full_skill(self, codex_adapter: YamlFrontmatterAdapter, sample_codex_content: str) -> None:
        skill = codex_adapter.parse(sample_codex_content, source_path="/test/SKILL.md")

        assert skill.name == "vercel-deploy"
        assert skill.description == "Deploy web projects to Vercel with automated CLI setup"
        assert "deploy" in skill.triggers
        assert "vercel" in skill.triggers
        assert "ship" in skill.triggers
        assert "Vercel Deploy" in skill.instructions
        assert skill.source_format == "codex"
        assert skill.source_path == "/test/SKILL.md"

    def test_parse_without_frontmatter_raises(self, codex_adapter: YamlFrontmatterAdapter) -> None:
        with pytest.raises(AdapterParseError):
            codex_adapter.parse("# Just markdown\n\nNo frontmatter here.")

    def test_parse_with_invalid_yaml_raises(self, codex_adapter: YamlFrontmatterAdapter) -> None:
        with pytest.raises(AdapterParseError):
            codex_adapter.parse("---\n{{ invalid yaml!!!\n---\n\nBody.")


class TestCodexAdapterSerialize:
    """Codex 适配器序列化测试."""

    def test_serialize_roundtrip(self, codex_adapter: YamlFrontmatterAdapter, sample_codex_content: str) -> None:
        """验证 parse → serialize → parse 往返幂等."""
        skill = codex_adapter.parse(sample_codex_content)
        serialized = codex_adapter.serialize(skill)
        restored = codex_adapter.parse(serialized)

        assert restored.name == skill.name
        assert restored.description == skill.description
        assert restored.triggers == skill.triggers

    def test_serialize_produces_valid_yaml_frontmatter(self, codex_adapter: YamlFrontmatterAdapter, sample_codex_content: str) -> None:
        skill = codex_adapter.parse(sample_codex_content)
        serialized = codex_adapter.serialize(skill)

        assert serialized.startswith("---")
        # 不应抛出异常
        codex_adapter.parse(serialized)


class TestCodexAdapterDetect:
    """Codex 适配器格式检测测试."""

    def test_detect_valid_skill_md(self) -> None:
        assert YamlFrontmatterAdapter.detect("---\nname: test\n---\n\nBody.")

    def test_detect_plain_markdown(self) -> None:
        assert not YamlFrontmatterAdapter.detect("# Just a heading")

    def test_detect_empty_content(self) -> None:
        assert not YamlFrontmatterAdapter.detect("")
