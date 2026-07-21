"""集成测试: Loader + Registry 端到端测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_manager.skill.loader import SkillLoader
from skill_manager.skill.registry import SkillRegistry

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"


class TestLoaderRegistryIntegration:
    """Loader + Registry 集成测试."""

    def test_load_file_and_register(self) -> None:
        loader = SkillLoader()
        registry = SkillRegistry(loader=loader)

        path = FIXTURES_DIR / "sample_codex_skill.md"
        skill = loader.load_file(str(path))
        registry.add_skill(skill)

        assert registry.count() == 1
        assert registry.get_by_id(skill.id) is not None
        assert registry.get_by_name("vercel-deploy") is not None

    def test_search(self) -> None:
        loader = SkillLoader()
        registry = SkillRegistry(loader=loader)

        # 加载多个格式的技能
        for fixture in [
            "sample_codex_skill.md",
            "sample_chatgpt_skill.json",
            "sample_claude_skill.md",
        ]:
            path = FIXTURES_DIR / fixture
            skill = loader.load_file(str(path))
            registry.add_skill(skill)

        # 搜索 "review"
        results = registry.search("review")
        assert len(results) >= 1
        names = [s.name for s in results]
        assert "code-review" in names

        # 搜索 "vercel"
        results = registry.search("vercel")
        assert len(results) >= 1
        assert results[0].name == "vercel-deploy"

    def test_stats(self) -> None:
        loader = SkillLoader()
        registry = SkillRegistry(loader=loader)

        path = FIXTURES_DIR / "sample_codex_skill.md"
        skill = loader.load_file(str(path))
        registry.add_skill(skill)

        path = FIXTURES_DIR / "sample_chatgpt_skill.json"
        skill = loader.load_file(str(path))
        registry.add_skill(skill)

        stats = registry.stats()
        assert stats["total"] == 2
        assert isinstance(stats["by_format"], dict)
        assert "codex" in stats["by_format"]
        assert "chatgpt" in stats["by_format"]

    def test_mtime_cache(self, tmp_path: Path) -> None:
        """测试 mtime 缓存机制."""
        import time

        loader = SkillLoader()

        # 复制 fixture 到临时目录
        src = FIXTURES_DIR / "sample_codex_skill.md"
        dst = tmp_path / "test_skill.md"
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

        # 首次加载 — 缓存未命中
        skill1 = loader.load_file(str(dst))
        assert skill1.name == "vercel-deploy"

        # 再次加载 — 缓存命中（返回同一对象）
        skill2 = loader.load_file(str(dst))
        assert skill2 is skill1  # 同一对象（缓存命中）

        # 修改文件 — 缓存失效
        time.sleep(0.1)  # 确保 mtime 变化
        dst.write_text("---\nname: modified-skill\n---\n\nNew content.", encoding="utf-8")
        skill3 = loader.load_file(str(dst))
        assert skill3.name == "modified-skill"
        assert skill3 is not skill1  # 新对象

    def test_load_dir_mixed_formats(self, tmp_path: Path) -> None:
        """测试从混合格式目录加载."""
        loader = SkillLoader()

        # 复制多个 fixture 到临时目录
        fixtures = [
            ("sample_codex_skill.md", "codex-skill.md"),
            ("sample_chatgpt_skill.json", "gpt-skill.json"),
            ("sample_cursor_rule.mdc", "python.mdc"),
        ]
        for src_name, dst_name in fixtures:
            src = FIXTURES_DIR / src_name
            dst = tmp_path / dst_name
            dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

        # 添加一个非技能文件
        (tmp_path / "readme.txt").write_text("Just a readme", encoding="utf-8")

        skills = loader.load_dir(str(tmp_path))
        assert len(skills) == 3  # 3 个技能 + 1 个跳过

    def test_loader_invalidate_cache(self, tmp_path: Path) -> None:
        """测试缓存清除."""
        loader = SkillLoader()

        src = FIXTURES_DIR / "sample_codex_skill.md"
        dst = tmp_path / "test.md"
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

        skill = loader.load_file(str(dst))
        assert skill is not None

        # 清除特定文件缓存 — 缓存已清，is_modified 返回 True（无缓存状态）
        loader.invalidate_cache(str(dst))
        assert loader.is_modified(str(dst)) is True  # 无缓存视为已修改

        # 重新加载后 is_modified 应返回 False
        loader.load_file(str(dst))
        assert loader.is_modified(str(dst)) is False
