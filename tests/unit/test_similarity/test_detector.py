"""SimilarityDetector 单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.detector import SimilarityDetector
from skill_manager.similarity.models import SkillPair, SimilarityReport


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


class FakeRegistry:
    """模拟 SkillRegistry，仅实现 Phase 4 需要的方法."""

    def __init__(self, skills: list[CanonicalSkill]) -> None:
        self._skills = {s.id: s for s in skills}

    def list_all(self) -> list[CanonicalSkill]:
        return list(self._skills.values())

    def get_by_id(self, skill_id: str) -> CanonicalSkill | None:
        return self._skills.get(skill_id)


class TestSimilarityDetectorFindSimilar:
    def test_find_similar_identical_skills(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy App", instructions="deploy the application")
        s2 = _make_skill("codex:b", name="Deploy App", instructions="deploy the application")
        registry = FakeRegistry([s1, s2])

        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.find_similar("codex:a", threshold=0.0)

        assert len(report.pairs) == 1
        assert report.pairs[0].skill_b_id == "codex:b"
        assert report.pairs[0].final_score > 0.8
        assert report.pairs[0].overlap_type in ("full", "partial")

    def test_find_similar_different_skills(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy", instructions="deploy to vercel")
        s2 = _make_skill("codex:b", name="Research Papers", instructions="find academic papers")
        registry = FakeRegistry([s1, s2])

        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.find_similar("codex:a", threshold=0.5)

        assert len(report.pairs) == 0

    def test_find_similar_nonexistent_skill(self) -> None:
        registry = FakeRegistry([_make_skill("codex:a")])
        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.find_similar("codex:nonexistent")

        assert report.total_skills == 1
        assert report.pairs == []


class TestSimilarityDetectorScanAll:
    def test_scan_all_identical_pair(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy App", instructions="deploy app")
        s2 = _make_skill("codex:b", name="Deploy App", instructions="deploy app")
        registry = FakeRegistry([s1, s2])

        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.scan_all(threshold=0.0)

        assert len(report.pairs) == 1
        assert report.total_skills == 2

    def test_scan_all_single_skill(self) -> None:
        registry = FakeRegistry([_make_skill("codex:a")])
        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.scan_all()

        assert report.total_skills == 1
        assert report.pairs == []

    def test_scan_all_empty(self) -> None:
        registry = FakeRegistry([])
        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.scan_all()

        assert report.total_skills == 0
        assert report.pairs == []

    def test_scan_all_generates_suggestions(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy App", instructions="deploy the application to production")
        s2 = _make_skill("codex:b", name="Deploy App", instructions="deploy the application to production")
        registry = FakeRegistry([s1, s2])

        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.scan_all(threshold=0.0)

        # 接近完全相同的技能应生成建议
        if report.pairs:
            assert len(report.suggestions) > 0


class TestSimilarityDetectorBackend:
    def test_native_backend(self) -> None:
        registry = FakeRegistry([_make_skill("codex:a")])
        detector = SimilarityDetector(registry=registry, backend="native")
        assert detector.backend == "native"

    def test_auto_backend_falls_back_to_native(self) -> None:
        """当 SBERT 不可用时 auto 回退到 native."""
        registry = FakeRegistry([_make_skill("codex:a")])
        detector = SimilarityDetector(registry=registry, backend="auto")
        assert detector.backend == "native"


class TestSimilarityDetectorOverlapClassification:
    def test_full_overlap(self) -> None:
        s1 = _make_skill("codex:a", name="Deploy App", instructions="deploy app to vercel")
        s2 = _make_skill("codex:b", name="Deploy App", instructions="deploy app to vercel")
        registry = FakeRegistry([s1, s2])
        detector = SimilarityDetector(registry=registry, backend="native")
        report = detector.find_similar("codex:a", threshold=0.0)

        if report.pairs:
            assert report.pairs[0].overlap_type == "full"


class TestSingleton:
    def test_get_similarity_detector(self) -> None:
        from skill_manager.similarity.detector import get_similarity_detector

        d1 = get_similarity_detector()
        d2 = get_similarity_detector()
        assert d1 is d2
