"""GUI presentation helper tests."""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit")

from skill_manager.gui.ui import status_badge


def test_status_badge_escapes_dynamic_text() -> None:
    markup = status_badge('<script>alert("x")</script>', "danger")

    assert "<script>" not in markup
    assert "&lt;script&gt;" in markup
    assert "sm-badge--danger" in markup


def test_status_badge_falls_back_for_unknown_tone() -> None:
    markup = status_badge("ready", "unexpected")  # type: ignore[arg-type]

    assert "sm-badge--neutral" in markup
