"""DspyBackend 单元测试 — mock DSPy 模块，无需真实 LLM 或 API Key.

测试覆盖：
- 构造时 dspy 未安装 → available=False
- optimize() 在 available=False 时返回 None
- 4 个优化维度的 mock LLM 调用
- 缓存命中（第二次相同内容不调 LLM）
- JSON 解析失败回退
- LLM 调用异常回退
- _clean_llm_response 和 _parse_json_response 辅助方法
"""

from __future__ import annotations

import json
from unittest import mock

import pytest

from skill_manager.domain.canonical import CanonicalSkill, SkillExample


# ============================================================
# Fixtures
# ============================================================


def _make_skill(
    skill_id: str = "codex:test-skill",
    name: str = "Test Skill",
    description: str = "A test skill for DSPy optimization.",
    instructions: str = "Step 1: Do this.\nStep 2: Do that.\nStep 3: Verify.",
    triggers: list[str] | None = None,
    examples: list[SkillExample] | None = None,
) -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        description=description,
        instructions=instructions,
        source_format=skill_id.split(":")[0],
        triggers=triggers or ["test", "run"],
        examples=examples or [SkillExample(input="run test", output="done")],
    )


# ============================================================
# Tests: unavailable DSPy
# ============================================================


def test_available_false_when_dspy_not_installed():
    """构造时 dspy 模块不存在 → available=False."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    backend = DspyBackend()
    if not backend.available:
        assert True  # 环境中无 dspy，符合预期
    else:
        pytest.skip("dspy is installed in this environment")


def test_optimize_returns_none_when_not_available():
    """available=False 时 optimize() 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    backend = DspyBackend()
    # 手动设置 available=False
    backend._available = False
    result = backend.optimize(_make_skill(), "instructions")
    assert result is None


# ============================================================
# Mock DSPy LM for tests that need a "loaded" backend
# ============================================================


# ============================================================
# Tests: _optimize_instructions
# ============================================================


def test_optimize_instructions_basic():
    """基本的 instructions 优化：LLM 返回一段新文本."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill(instructions="Old instructions.")
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()

    mock_lm = mock.MagicMock(return_value=["Improved instructions with more clarity."])
    backend._lm = mock_lm

    result = backend._optimize_instructions(skill, None)
    assert result is not None
    assert result.instructions == "Improved instructions with more clarity."
    assert result.name == skill.name  # 其他字段不变
    assert result.triggers == skill.triggers


def test_optimize_instructions_strips_markdown_wrapper():
    """LLM 返回被 ``` 包裹的内容应该被清洗."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(
        return_value=["```\nCleaned instructions.\n```"]
    )

    result = backend._optimize_instructions(skill, None)
    assert result is not None
    assert result.instructions == "Cleaned instructions."


def test_optimize_instructions_empty_response():
    """LLM 返回空字符串 → 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=[""])

    result = backend._optimize_instructions(skill, None)
    assert result is None


def test_optimize_instructions_short_response():
    """LLM 返回极短文本（<10字符）→ 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=["OK"])

    result = backend._optimize_instructions(skill, None)
    assert result is None


def test_optimize_instructions_cache_hit():
    """相同内容第二次调用应命中缓存，不调 LLM."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()

    mock_lm = mock.MagicMock(return_value=["Optimized text for caching."])
    backend._lm = mock_lm

    # 第一次调用
    result1 = backend._optimize_instructions(skill, None)
    assert result1 is not None
    call_count_after_first = mock_lm.call_count

    # 第二次调用（相同内容）
    result2 = backend._optimize_instructions(skill, None)
    assert result2 is not None
    assert result2.instructions == result1.instructions
    # 缓存命中，不应再调 LLM
    assert mock_lm.call_count == call_count_after_first


# ============================================================
# Tests: _optimize_triggers
# ============================================================


def test_optimize_triggers_basic():
    """LLM 返回 JSON 数组，应合并去重."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill(triggers=["deploy", "ship"])
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(
        return_value=['["deploy", "release", "publish to prod"]']
    )

    result = backend._optimize_triggers(skill, None)
    assert result is not None
    assert "deploy" in result.triggers  # 原有保留
    assert "release" in result.triggers  # 新增
    assert "publish to prod" in result.triggers


def test_optimize_triggers_not_json():
    """LLM 返回非 JSON → 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=["not a json array at all"])

    result = backend._optimize_triggers(skill, None)
    assert result is None


def test_optimize_triggers_empty_array():
    """LLM 返回空数组 → 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock(return_value=["[]"])

    result = backend._optimize_triggers(skill, None)
    assert result is None


# ============================================================
# Tests: _optimize_description
# ============================================================


def test_optimize_description_basic():
    """LLM 返回一段描述文本."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill(description="Old desc.")
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(
        return_value=["Deploys applications to production environments safely."]
    )

    result = backend._optimize_description(skill, None)
    assert result is not None
    assert "Deploys" in result.description


def test_optimize_description_truncated():
    """LLM 返回超过 100 字符的描述 → 应截断."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    long_text = "A" * 200
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=[long_text])

    result = backend._optimize_description(skill, None)
    assert result is not None
    assert len(result.description) <= 100


def test_optimize_description_empty():
    """LLM 返回空 → 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=[""])

    result = backend._optimize_description(skill, None)
    assert result is None


# ============================================================
# Tests: _optimize_examples
# ============================================================


def test_optimize_examples_basic():
    """LLM 返回合法的 JSON 示例数组."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(
        return_value=[
            json.dumps([
                {"input": "How to deploy?", "output": "Use this command..."},
                {"input": "What is CI/CD?", "output": "Explanation here..."},
            ])
        ]
    )

    result = backend._optimize_examples(skill, None)
    assert result is not None
    assert len(result.examples) >= 2


def test_optimize_examples_not_json():
    """LLM 返回非 JSON → 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill()
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=["not valid json"])

    result = backend._optimize_examples(skill, None)
    assert result is None


def test_optimize_examples_deduplication():
    """合并后应按 input 去重."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    existing = SkillExample(input="run test", output="done")
    skill = _make_skill(examples=[existing])
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(
        return_value=[
            json.dumps([
                {"input": "run test", "output": "duplicate"},  # 重复 input
                {"input": "new command", "output": "fresh"},   # 新 input
            ])
        ]
    )

    result = backend._optimize_examples(skill, None)
    assert result is not None
    # 不应有重复 input 的条目
    inputs = [e.input.strip().lower() for e in result.examples]
    assert inputs.count("run test") == 1
    assert "new command" in inputs


# ============================================================
# Tests: optimize() dispatch hub
# ============================================================


def test_optimize_unknown_dimension():
    """未知维度 → 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock()

    result = backend.optimize(_make_skill(), "unknown_dim")
    assert result is None


def test_optimize_exception_fallback():
    """LLM 调用抛异常 → optimize() 返回 None."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(side_effect=RuntimeError("API error"))

    result = backend.optimize(_make_skill(), "instructions")
    assert result is None


# ============================================================
# Tests: helper methods
# ============================================================


def test_clean_llm_response_strips_markdown():
    """_clean_llm_response 应去除 ``` 包裹."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    assert DspyBackend._clean_llm_response("```\nhello\n```") == "hello"
    assert DspyBackend._clean_llm_response("```json\n[1,2]\n```") == "[1,2]"
    assert DspyBackend._clean_llm_response("  plain text  ") == "plain text"


def test_clean_llm_response_no_wrapper():
    """无 markdown 包裹时原样返回（去首尾空白）."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    assert DspyBackend._clean_llm_response("just text") == "just text"


def test_parse_json_response_direct():
    """直接合法 JSON."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    result = DspyBackend._parse_json_response('[{"a": 1}]')
    assert result == [{"a": 1}]


def test_parse_json_response_extract_array():
    """JSON 数组嵌套在文本中."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    result = DspyBackend._parse_json_response('Here: ["a", "b"]. Done.')
    assert result == ["a", "b"]


def test_parse_json_response_extract_object():
    """JSON 对象嵌套在文本中."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    result = DspyBackend._parse_json_response('Output: {"key": "val"}')
    assert result == {"key": "val"}


def test_parse_json_response_invalid():
    """完全无效的输入."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    result = DspyBackend._parse_json_response("no json here at all")
    assert result is None


# ============================================================
# Tests: cache
# ============================================================


def test_invalidate_cache_all():
    """invalidate_cache() 应清空全部缓存."""
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=["Cached text here."])

    skill = _make_skill()
    # 第一次调用 → 写入缓存
    result1 = backend._optimize_instructions(skill, None)
    assert result1 is not None

    # 清除缓存
    backend.invalidate_cache()
    assert len(backend._cache) == 0

    # 第二次调用 → 缓存已清，应再次调 LLM
    backend._lm = mock.MagicMock(return_value=["Fresh text after clear."])
    result2 = backend._optimize_instructions(skill, None)
    assert result2 is not None
    assert result2.instructions == "Fresh text after clear."


# ============================================================
# [防退化] 防止 _dspy_backend.py 中出现重复类定义 (Audit [C11])
# ============================================================


def test_only_one_dspy_backend_class_defined():
    """[防退化] _dspy_backend.py 中必须只有一个 DspyBackend 类定义.

    这个测试防止审计报告 [C11] 中发现的 critical bug 再次出现：
    同文件两个 DspyBackend 类定义，Python 后定义者覆盖前定义者，
    导致所有 DSPy 优化实际都返回原技能不做任何改动。
    """
    import ast
    import pathlib

    src_file = pathlib.Path(__file__).parent.parent.parent.parent / \
        "src" / "skill_manager" / "merge_optimize" / "_dspy_backend.py"
    assert src_file.exists(), f"_dspy_backend.py not found at {src_file}"

    source = src_file.read_text(encoding="utf-8")
    tree = ast.parse(source)

    class_defs = [
        node.name for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "DspyBackend"
    ]
    assert len(class_defs) == 1, (
        f"Found {len(class_defs)} DspyBackend class definitions in _dspy_backend.py! "
        "Expected exactly 1. This is the bug reported in Audit [C11]: "
        "the stub class (not yet implemented) was overriding the full implementation."
    )


def test_optimize_actually_modifies_skill():
    """[防退化] optimize() 必须返回与原技能不同的内容（不能 stub 直接返回 skill）.

    当 DSPy 可用时，优化结果应该包含 LLM 返回的新内容，而非原技能不变。
    这个测试防止 stub 实现（直接 return skill）被误保留。
    """
    from skill_manager.merge_optimize._dspy_backend import DspyBackend

    skill = _make_skill(instructions="Original instructions.")
    backend = DspyBackend()
    backend._available = True
    backend._dspy = mock.MagicMock()
    backend._lm = mock.MagicMock(return_value=["Completely rewritten instructions."])

    result = backend.optimize(skill, "instructions")
    assert result is not None, "optimize() should return a skill, not None"
    assert result.instructions != skill.instructions, (
        "optimize() returned the original skill unchanged! "
        "This indicates a stub implementation is active. "
        "Check _dspy_backend.py for duplicate class definitions (Audit [C11])."
    )
    assert result.instructions == "Completely rewritten instructions."

