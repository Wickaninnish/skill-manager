"""TfidfIndex 单元测试."""

from __future__ import annotations

import pytest

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.tfidf import TfidfIndex


def _make_skill(
    skill_id: str,
    name: str = "Skill",
    description: str = "",
    instructions: str = "",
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


class TestTfidfIndexBasic:
    def test_empty_skills(self) -> None:
        index = TfidfIndex([])
        assert index.skill_count == 0
        assert index.build_pairs() == []

    def test_single_skill(self) -> None:
        index = TfidfIndex([_make_skill("codex:a")])
        assert index.skill_count == 1
        assert index.build_pairs() == []

    def test_two_identical_skills(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy App", instructions="deploy the app")
        s2 = _make_skill("codex:b", name="Deploy App", instructions="deploy the app")
        index = TfidfIndex([s1, s2])
        sim = index.compute_similarity("codex:a", "codex:b")
        assert sim == pytest.approx(1.0, abs=0.01)

    def test_two_different_skills(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy", instructions="deploy to vercel")
        s2 = _make_skill("codex:b", name="Research", instructions="find papers")
        index = TfidfIndex([s1, s2])
        sim = index.compute_similarity("codex:a", "codex:b")
        # 不同主题的技能相似度应低于完全相同
        assert sim < 1.0

    def test_self_similarity_is_one(self) -> None:
        s = _make_skill("codex:a", name="Test", instructions="test instructions")
        index = TfidfIndex([s])
        sim = index.compute_similarity("codex:a", "codex:a")
        assert sim == pytest.approx(1.0, abs=0.01)


class TestTfidfIndexCandidates:
    def test_find_candidates(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy Vercel App", instructions="deploy the application to vercel hosting platform")
        s2 = _make_skill("codex:b", name="Deploy Vercel Site", instructions="deploy static site to vercel edge network")
        s3 = _make_skill("codex:c", name="Research Papers", instructions="find and summarize academic papers about machine learning")
        index = TfidfIndex([s1, s2, s3])

        cands = index.find_candidates("codex:a", threshold=0.05)
        cand_ids = [c[0] for c in cands]
        assert "codex:b" in cand_ids
        assert "codex:c" not in cand_ids

    def test_find_candidates_sorted_desc(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy Vercel", instructions="deploy vercel app")
        s2 = _make_skill("codex:b", name="Deploy Vercel", instructions="deploy vercel app")
        s3 = _make_skill("codex:c", name="Deploy", instructions="deploy")
        index = TfidfIndex([s1, s2, s3])

        cands = index.find_candidates("codex:a", threshold=0.0)
        assert cands[0][0] == "codex:b"  # 最相似
        assert cands[0][1] > cands[1][1]  # 降序


class TestTfidfIndexBuildPairs:
    def test_build_pairs_threshold(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy Vercel", instructions="deploy to vercel")
        s2 = _make_skill("codex:b", name="Deploy Vercel", instructions="deploy to vercel")
        s3 = _make_skill("codex:c", name="Research", instructions="find papers")
        index = TfidfIndex([s1, s2, s3])

        pairs = index.build_pairs(threshold=0.5)
        assert len(pairs) == 1  # 仅 a-b 超过 0.5


class TestTfidfIndexLazy:
    def test_ensure_built_idempotent(self) -> None:
        index = TfidfIndex([_make_skill("codex:a")])
        index.ensure_built()
        index.ensure_built()  # 不应崩溃
        assert index.skill_count == 1
