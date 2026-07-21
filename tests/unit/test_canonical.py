"""CanonicalSkill 数据模型测试."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from skill_manager.domain.canonical import CanonicalSkill, SkillExample, SkillManifest


class TestSkillExample:
    """SkillExample 模型测试."""

    def test_minimal_example(self) -> None:
        ex = SkillExample(input="hello")
        assert ex.input == "hello"
        assert ex.output == ""

    def test_full_example(self) -> None:
        ex = SkillExample(input="greet user", output="Hello, how can I help?")
        assert ex.input == "greet user"
        assert ex.output == "Hello, how can I help?"

    def test_missing_input_raises(self) -> None:
        with pytest.raises(ValidationError):
            SkillExample()  # type: ignore[call-arg]


class TestCanonicalSkill:
    """CanonicalSkill 模型测试."""

    def test_minimal_skill(self) -> None:
        skill = CanonicalSkill(
            id="codex:test-skill",
            name="Test Skill",
            instructions="Do something useful.",
            source_format="codex",
        )
        assert skill.id == "codex:test-skill"
        assert skill.name == "Test Skill"
        assert skill.description == ""
        assert skill.triggers == []
        assert skill.instructions == "Do something useful."
        assert skill.examples == []
        assert skill.resources == []
        assert skill.source_format == "codex"
        assert skill.source_path == ""
        assert skill.format_version == "1.0"
        assert skill.metadata == {}

    def test_full_skill(self) -> None:
        skill = CanonicalSkill(
            id="qoder:vercel-deploy",
            name="Vercel Deploy",
            description="Deploy web projects to Vercel",
            triggers=["deploy", "vercel", "ship"],
            instructions="Run `vercel deploy` and handle OAuth login.",
            examples=[
                SkillExample(input="deploy my app", output="Deploying to Vercel...")
            ],
            resources=["scripts/deploy.sh"],
            source_format="qoder",
            source_path="/home/user/.qoder/skills/vercel-deploy/SKILL.md",
            metadata={"priority": "high"},
        )
        assert len(skill.examples) == 1
        assert skill.examples[0].input == "deploy my app"
        assert skill.metadata["priority"] == "high"

    def test_missing_required_fields_raises(self) -> None:
        with pytest.raises(ValidationError):
            CanonicalSkill(name="Missing id and instructions")  # type: ignore[call-arg]

    def test_serialize_deserialize_roundtrip(self) -> None:
        """验证 model_dump → model_validate 往返."""
        skill = CanonicalSkill(
            id="claude:code-review",
            name="Code Review",
            instructions="Review code for bugs.",
            source_format="claude",
        )
        data = skill.model_dump()
        restored = CanonicalSkill.model_validate(data)
        assert restored == skill

    def test_json_roundtrip(self) -> None:
        """验证 model_dump_json → model_validate_json 往返."""
        skill = CanonicalSkill(
            id="cursor:python-style",
            name="Python Style",
            instructions="Follow PEP 8.",
            source_format="cursor",
            triggers=["*.py"],
        )
        json_str = skill.model_dump_json()
        restored = CanonicalSkill.model_validate_json(json_str)
        assert restored == skill

    def test_default_factories_are_independent(self) -> None:
        """验证 default_factory 产出的可变默认值是独立的."""
        s1 = CanonicalSkill(
            id="a:a", name="A", instructions="A", source_format="a"
        )
        s2 = CanonicalSkill(
            id="b:b", name="B", instructions="B", source_format="b"
        )
        s1.triggers.append("t1")
        s1.examples.append(SkillExample(input="e1"))
        s1.resources.append("r1")
        s1.metadata["key"] = "val"

        assert s2.triggers == []
        assert s2.examples == []
        assert s2.resources == []
        assert s2.metadata == {}


class TestSkillManifest:
    """SkillManifest 模型测试."""

    def test_manifest(self) -> None:
        skills = [
            CanonicalSkill(
                id="a:a", name="A", instructions="A", source_format="a"
            ),
            CanonicalSkill(
                id="b:b", name="B", instructions="B", source_format="b"
            ),
        ]
        manifest = SkillManifest(skills=skills)
        assert len(manifest.skills) == 2
        assert manifest.version == "1.0"
