"""GUI 服务层单元测试.

服务层不依赖 streamlit / pandas，可直接测试。
通过 monkeypatch.chdir + 重置引擎单例，将数据目录隔离到临时工作区。
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SAMPLE_ID = "codex:vercel-deploy"

# (模块, 单例全局变量名) — 测试前后需重置，避免读到真实 data/ 目录
_SINGLETONS = [
    ("skill_manager.skill.registry", "_registry_instance"),
    ("skill_manager.adapters.registry", "_registry_instance"),
    ("skill_manager.usage.tracker", "_usage_tracker_instance"),
    ("skill_manager.usage.scorer", "_scoring_engine_instance"),
    ("skill_manager.usage.engine", "_evolution_engine_instance"),
    ("skill_manager.usage.collector", "_collector_instance"),
    ("skill_manager.similarity.detector", "_detector_instance"),
    ("skill_manager.merge_optimize.optimizer", "_optimizer_instance"),
    ("skill_manager.merge_optimize.merger", "_merge_engine_instance"),
    ("skill_manager.forgetting.engine", "_engine_instance"),
]


def _reset_singletons() -> None:
    for mod_name, attr in _SINGLETONS:
        mod = importlib.import_module(mod_name)
        if hasattr(mod, attr):
            setattr(mod, attr, None)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "data" / "skills").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    _reset_singletons()
    yield tmp_path
    _reset_singletons()


def _import_sample():
    from skill_manager.gui import services as svc

    content = (FIXTURES / "sample_codex_skill.md").read_bytes()
    return svc.import_uploaded("SKILL.md", content)


def test_import_persists_and_lists(workspace):
    from skill_manager.gui import services as svc

    res = _import_sample()
    assert res["ok"], res.get("error")
    assert res["skill_id"] == SAMPLE_ID

    # 已落盘到 data/skills
    persisted = list((workspace / "data" / "skills").glob("*.md"))
    assert persisted, "技能应被序列化到 data/skills"

    rows = svc.list_skills()
    assert any(r["ID"] == SAMPLE_ID for r in rows)


def test_ranking_contains_imported(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    ranking = svc.ranking(limit=10)
    assert any(r["ID"] == SAMPLE_ID for r in ranking)


def test_overview_stats(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    stats = svc.overview_stats()
    assert stats["total"] >= 1
    assert "codex" in stats["by_format"]


def test_export_roundtrip(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    out = svc.export_skill(SAMPLE_ID, "codex")
    assert out["ok"], out.get("error")
    assert "vercel-deploy" in out["content"]


def test_export_unknown_format(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    out = svc.export_skill(SAMPLE_ID, "nonexistent-format")
    assert not out["ok"]
    assert out["error"]


def test_set_importance_persists(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    res = svc.set_importance(SAMPLE_ID, 9)
    assert res["ok"]

    detail = svc.skill_detail(SAMPLE_ID)
    assert detail is not None
    assert detail["score"]["importance"] == 9


def test_set_importance_out_of_range(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    res = svc.set_importance(SAMPLE_ID, 99)
    assert not res["ok"]


def test_similarity_scan_returns_report(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    report = svc.run_similarity_scan(threshold=0.5, top_n=10)
    assert hasattr(report, "pairs")
    assert hasattr(report, "total_skills")
    assert isinstance(svc.pairs_to_rows(report), list)
    assert isinstance(svc.suggestions_to_rows(report), list)


def test_forget_analyze_structure(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    result = svc.run_forget_analyze()
    assert {"rows", "total_skills", "skipped_protected"} <= set(result)
    assert isinstance(result["rows"], list)


def test_skill_detail_missing(workspace):
    from skill_manager.gui import services as svc

    assert svc.skill_detail("codex:does-not-exist") is None


def test_preview_has_no_side_effect_and_confirm_is_idempotent(workspace):
    from skill_manager.gui import services as svc

    content = (FIXTURES / "sample_codex_skill.md").read_bytes()
    preview = svc.preview_uploaded([("SKILL.md", content)], platform="codex")

    assert preview[0]["status"] == "新增"
    assert not list((workspace / "data" / "skills").glob("*.md"))
    assert not (workspace / "data" / "usage" / "usage_log.jsonl").exists()

    result = svc.import_previewed(preview)
    assert result["added"] == 1
    second = svc.preview_uploaded([("SKILL.md", content)], platform="codex")
    assert second[0]["status"] == "已管理"
    repeated = svc.import_previewed(second)
    assert repeated["skipped"] == 1
    assert svc.overview_stats()["total"] == 1
    assert not (workspace / "data" / "usage" / "usage_log.jsonl").exists()


def test_standard_scan_uses_location_platform_and_ignores_plain_markdown(workspace):
    from skill_manager.gui import services as svc

    project = workspace / "project"
    claude_dir = project / ".claude" / "skills" / "example"
    qoder_dir = project / ".qoder" / "skills" / "example"
    claude_dir.mkdir(parents=True)
    qoder_dir.mkdir(parents=True)
    raw = (FIXTURES / "sample_codex_skill.md").read_text(encoding="utf-8")
    (claude_dir / "SKILL.md").write_text(raw.replace("vercel-deploy", "claude-one"), encoding="utf-8")
    (qoder_dir / "SKILL.md").write_text(raw.replace("vercel-deploy", "qoder-one"), encoding="utf-8")
    (project / ".claude" / "skills" / "README.md").write_text("ordinary", encoding="utf-8")

    rows = svc.discover_standard_skills(home=workspace / "home", project=project)
    ids = {row["skill_id"] for row in rows}
    assert "claude:claude-one" in ids
    assert "qoder:qoder-one" in ids
    assert all(not row["path"].endswith("README.md") for row in rows)
    assert svc.overview_stats()["total"] == 0


def test_local_directory_is_adopted_in_place_without_copy_or_backup(workspace):
    from skill_manager.gui import services as svc

    root = workspace / ".codex" / "skills"
    source = root / "vercel-deploy" / "SKILL.md"
    source.parent.mkdir(parents=True)
    original = (FIXTURES / "sample_codex_skill.md").read_bytes()
    source.write_bytes(original)

    preview = svc.preview_directory(str(root), platform="codex")
    result = svc.import_previewed(preview)

    assert result["ok"]
    assert result["managed_root"] == str(root.resolve())
    assert result["backup_root"] == str(root.parent / "skills_backup")
    assert source.read_bytes() == original
    assert not (root.parent / "skills_backup").exists()
    assert not list((workspace / "data" / "skills").glob("*"))
    assert svc.overview_stats()["total"] == 1


def test_detach_managed_root_preserves_platform_files(workspace):
    from skill_manager.gui import services as svc

    root = workspace / ".codex" / "skills"
    source = root / "vercel-deploy" / "SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_bytes((FIXTURES / "sample_codex_skill.md").read_bytes())
    svc.import_previewed(svc.preview_directory(str(root), platform="codex"))

    result = svc.clear_managed_skills()

    assert result["detached"] == 1
    assert result["deleted"] == 0
    assert source.exists()
    assert svc.overview_stats()["total"] == 0


def test_clear_managed_skills_preserves_logs_and_versions(workspace):
    from skill_manager.gui import services as svc

    _import_sample()
    usage = workspace / "data" / "usage" / "usage_log.jsonl"
    version = workspace / "data" / "versions" / "audit.json"
    usage.parent.mkdir(parents=True, exist_ok=True)
    version.parent.mkdir(parents=True, exist_ok=True)
    usage.write_text('{"skill_id":"codex:vercel-deploy"}\n', encoding="utf-8")
    version.write_text("history", encoding="utf-8")
    cache = workspace / "data" / "similarity" / "embeddings.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({SAMPLE_ID: {"embedding": []}}), encoding="utf-8")

    result = svc.clear_managed_skills()

    assert result["deleted"] == 1
    assert result["cache_cleared"] == 1
    assert svc.overview_stats()["total"] == 0
    assert usage.exists()
    assert version.read_text(encoding="utf-8") == "history"
    assert json.loads(cache.read_text(encoding="utf-8")) == {}
