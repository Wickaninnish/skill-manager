"""text_processor 单元测试."""

from __future__ import annotations

import pytest

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.text_processor import (
    content_hash,
    extract_key_phrases,
    extract_skill_text,
    jaccard_similarity,
    tokenize,
)


def _make_skill(
    skill_id: str = "codex:test",
    name: str = "Test Skill",
    description: str = "A test skill",
    instructions: str = "Do something useful.",
    triggers: list[str] | None = None,
) -> CanonicalSkill:
    return CanonicalSkill(
        id=skill_id,
        name=name,
        description=description,
        instructions=instructions,
        source_format=skill_id.split(":")[0],
        triggers=triggers or [],
    )


class TestExtractSkillText:
    def test_weighted_name_repeats(self) -> None:
        skill = _make_skill(name="Deploy")
        text = extract_skill_text(skill)
        assert text.count("Deploy") == 3

    def test_weighted_description_repeats(self) -> None:
        skill = _make_skill(description="Deploy apps")
        text = extract_skill_text(skill)
        assert text.count("Deploy apps") == 2

    def test_triggers_included(self) -> None:
        skill = _make_skill(triggers=["deploy", "ship"])
        text = extract_skill_text(skill)
        assert "deploy ship" in text

    def test_instructions_truncated(self) -> None:
        long_instr = "x" * 1000
        skill = _make_skill(instructions=long_instr)
        text = extract_skill_text(skill)
        assert "x" * 500 in text
        assert "x" * 501 not in text

    def test_empty_skill(self) -> None:
        skill = _make_skill(name="", description="", instructions="")
        text = extract_skill_text(skill)
        assert text.strip() == ""


class TestTokenize:
    def test_bigram_chinese(self) -> None:
        result = tokenize("部署应用", n=2)
        assert "部署" in result
        assert "署应" in result
        assert "应用" in result

    def test_bigram_english(self) -> None:
        result = tokenize("hello world", n=2)
        assert "he" in result
        assert "el" in result
        assert "ll" in result

    def test_text_shorter_than_n(self) -> None:
        result = tokenize("ab", n=3)
        assert result == ["ab"]

    def test_empty_text(self) -> None:
        assert tokenize("", n=2) == []
        assert tokenize("  ", n=2) == []

    def test_n_zero(self) -> None:
        assert tokenize("hello", n=0) == []


class TestExtractKeyPhrases:
    def test_stop_words_filtered(self) -> None:
        result = extract_key_phrases("the quick deploy the brown fox")
        assert "the" not in result
        assert "deploy" in result
        assert "quick" in result

    def test_min_length_filter(self) -> None:
        result = extract_key_phrases("a b cd ef", min_len=2)
        assert "a" not in result
        assert "b" not in result
        assert "cd" in result

    def test_empty_text(self) -> None:
        assert extract_key_phrases("") == set()


class TestContentHash:
    def test_deterministic(self) -> None:
        skill1 = _make_skill()
        skill2 = _make_skill()
        assert content_hash(skill1) == content_hash(skill2)

    def test_different_content_different_hash(self) -> None:
        skill1 = _make_skill(name="A")
        skill2 = _make_skill(name="B")
        assert content_hash(skill1) != content_hash(skill2)

    def test_hash_is_hex_string(self) -> None:
        h = content_hash(_make_skill())
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)


class TestJaccardSimilarity:
    def test_identical(self) -> None:
        assert jaccard_similarity({"a", "b"}, {"a", "b"}) == 1.0

    def test_disjoint(self) -> None:
        assert jaccard_similarity({"a"}, {"b"}) == 0.0

    def test_partial(self) -> None:
        result = jaccard_similarity({"a", "b"}, {"b", "c"})
        assert result == pytest.approx(1 / 3)

    def test_both_empty(self) -> None:
        assert jaccard_similarity(set(), set()) == 1.0

    def test_one_empty(self) -> None:
        assert jaccard_similarity({"a"}, set()) == 0.0
