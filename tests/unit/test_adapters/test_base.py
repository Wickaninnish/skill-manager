"""适配器接口测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.adapters.base import (
    AdapterError,
    AdapterParseError,
    AdapterSerializeError,
    SkillAdapter,
)
from skill_manager.domain.canonical import CanonicalSkill


class TestAdapterExceptions:
    """自定义异常测试."""

    def test_adapter_error_is_exception(self) -> None:
        with pytest.raises(AdapterError):
            raise AdapterError("test")

    def test_adapter_parse_error_inherits(self) -> None:
        err = AdapterParseError("parse failed")
        assert isinstance(err, AdapterError)

    def test_adapter_serialize_error_inherits(self) -> None:
        err = AdapterSerializeError("serialize failed")
        assert isinstance(err, AdapterError)


class TestSkillAdapterABC:
    """SkillAdapter 抽象基类契约测试."""

    def test_cannot_instantiate_directly(self) -> None:
        with pytest.raises(TypeError):
            SkillAdapter()  # type: ignore[abstract]

    def test_concrete_subclass_must_implement_parse(self) -> None:
        class IncompleteAdapter(SkillAdapter):
            def serialize(self, skill: CanonicalSkill) -> str:
                return ""

        with pytest.raises(TypeError):
            IncompleteAdapter()  # type: ignore[abstract]

    def test_concrete_subclass_must_implement_serialize(self) -> None:
        class IncompleteAdapter(SkillAdapter):
            def parse(self, raw: str, source_path: str = "") -> CanonicalSkill:
                raise NotImplementedError

        with pytest.raises(TypeError):
            IncompleteAdapter()  # type: ignore[abstract]

    def test_valid_concrete_subclass(self) -> None:
        class CompleteAdapter(SkillAdapter):
            def parse(self, raw: str, source_path: str = "") -> CanonicalSkill:
                return CanonicalSkill(
                    id="test:skill",
                    name="Test",
                    instructions=raw,
                    source_format="test",
                )

            def serialize(self, skill: CanonicalSkill) -> str:
                return skill.instructions

        adapter = CompleteAdapter()
        skill = adapter.parse("hello world")
        assert skill.instructions == "hello world"
        assert adapter.serialize(skill) == "hello world"

    def test_detect_default_returns_false(self) -> None:
        assert SkillAdapter.detect("any content", "any/path.md") is False

    def test_on_skill_used_records_to_tracker(self, tmp_path: Path) -> None:
        """on_skill_used 应自动写入 usage_log.jsonl."""
        import os

        os.environ["SKILL_USAGE_LOG_DIR"] = str(tmp_path)

        class AnyAdapter(SkillAdapter):
            def parse(self, raw: str, source_path: str = "") -> CanonicalSkill:
                raise NotImplementedError

            def serialize(self, skill: CanonicalSkill) -> str:
                raise NotImplementedError

        adapter = AnyAdapter()
        # 不应抛出异常
        adapter.on_skill_used("skill-1", "correction")

        # 验证日志文件已写入
        log_file = tmp_path / "usage_log.jsonl"
        assert log_file.exists(), f"usage_log.jsonl 未创建于 {tmp_path}"
        content = log_file.read_text(encoding="utf-8")
        assert "skill-1" in content
        assert "correction" in content
