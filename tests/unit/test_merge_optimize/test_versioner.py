import json
import tempfile
from pathlib import Path
from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.merge_optimize.versioner import VersionManager, _SM_VERSION_KEY, _SM_PARENT_KEY

def test_archive_creates_version_record():
    with tempfile.TemporaryDirectory() as tmpdir:
        vm = VersionManager(history_dir=tmpdir)
        skill = CanonicalSkill(
            id="test:1",
            format="canonical",
            metadata={},
            instructions="Original instructions",
            triggers=[],
            description=""
        )
        
        # Test archive
        new_ver = vm.archive(skill, reason="test_archive")
        assert new_ver == 1
        assert skill.metadata[_SM_VERSION_KEY] == 1
        
        # Verify JSONL file content
        history_path = Path(tmpdir) / "versions.jsonl"
        assert history_path.exists()
        with open(history_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
            assert len(lines) == 1
            record = json.loads(lines[0])
            assert record["version_num"] == 1
            assert record["skill_id"] == "test:1"
            assert record["reason"] == "test_archive"
            assert "snapshot_json" in record

def test_get_history_and_rollback():
    with tempfile.TemporaryDirectory() as tmpdir:
        vm = VersionManager(history_dir=tmpdir)
        skill = CanonicalSkill(
            id="test:2",
            format="canonical",
            metadata={},
            instructions="V1",
            triggers=[],
            description=""
        )
        
        # Archive V1
        v1 = vm.archive(skill, reason="v1")
        
        # Modify and Archive V2
        skill.instructions = "V2"
        v2 = vm.archive(skill, reason="v2", parent_version=v1)
        
        # Test history length
        history = vm.get_history("test:2")
        assert len(history) == 2
        assert history[0].version_num == 2
        assert history[1].version_num == 1
        
        # Test rollback to V1
        rolled_back = vm.rollback("test:2", to_version=v1)
        assert rolled_back is not None
        assert rolled_back.instructions == "V1"
        assert rolled_back.metadata[_SM_VERSION_KEY] == 1
