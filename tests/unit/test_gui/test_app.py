"""Streamlit GUI 入口回归测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

streamlit_testing = pytest.importorskip("streamlit.testing.v1")
AppTest = streamlit_testing.AppTest

APP_PATH = Path(__file__).resolve().parents[3] / "src" / "skill_manager" / "gui" / "app.py"


def test_app_starts_and_renders_overview() -> None:
    app = AppTest.from_file(APP_PATH)

    app.run(timeout=20)

    assert not app.exception
    assert any("技能运维总览" in block.value for block in app.markdown)
    assert len(app.metric) >= 4


@pytest.mark.parametrize(
    ("module_name", "page_title"),
    [
        ("overview", "技能运维总览"),
        ("skills", "技能资产库"),
        ("import_page", "接管 Agent Skills"),
        ("similarity", "相似度与合并"),
        ("optimize_forget", "优化与遗忘"),
    ],
)
def test_each_page_renders_without_exception(module_name: str, page_title: str) -> None:
    app = AppTest.from_string(
        f"from skill_manager.gui.pages import {module_name}\n{module_name}.render()\n"
    )

    app.run(timeout=20)

    assert not app.exception
    assert any(page_title in block.value for block in app.markdown)
