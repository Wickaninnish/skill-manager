import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock
from skill_manager.usage.skill_miner import SkillMiner, _SkillCandidate

def test_skill_candidate_creation():
    cand = _SkillCandidate(
        skill_id="test:1",
        count=5,
        first_seen_at=100.0,
        last_seen_at=200.0
    )
    assert cand.skill_id == "test:1"
    assert cand.count == 5
    assert cand.first_seen_at == 100.0
    assert cand.last_seen_at == 200.0

def test_skill_miner_init():
    mock_tracker = MagicMock()
    mock_registry = MagicMock()
    
    with tempfile.TemporaryDirectory() as tmpdir:
        miner = SkillMiner(
            tracker=mock_tracker,
            registry=mock_registry,
            output_dir=tmpdir,
            days=15,
            min_freq=2
        )
        assert miner._days == 15
        assert miner._min_freq == 2
        assert str(miner._output_dir) == tmpdir

def test_scan_log_empty():
    mock_tracker = MagicMock()
    # Mocking log path
    mock_tracker._log_path = Path("nonexistent_path.jsonl")
    mock_registry = MagicMock()
    
    with tempfile.TemporaryDirectory() as tmpdir:
        miner = SkillMiner(
            tracker=mock_tracker,
            registry=mock_registry,
            output_dir=tmpdir
        )
        # Should return empty list safely
        candidates = miner._scan_log()
        assert candidates == {}
