import pytest
from skill_manager.adapters.yaml_adapter import _split_frontmatter, AdapterParseError
from skill_manager.adapters.platforms import PlatformProfile

def test_split_frontmatter_crlf():
    # Windows CRLF format
    raw_content = "---\r\nname: test_skill\r\nversion: 1.0\r\n---\r\n\r\n# Body here"
    frontmatter, body = _split_frontmatter(raw_content)
    assert frontmatter["name"] == "test_skill"
    assert frontmatter["version"] == 1.0
    assert body == "# Body here"

def test_split_frontmatter_lf():
    # Unix LF format
    raw_content = "---\nname: test_skill\nversion: 1.0\n---\n\n# Body here"
    frontmatter, body = _split_frontmatter(raw_content)
    assert frontmatter["name"] == "test_skill"
    assert frontmatter["version"] == 1.0
    assert body == "# Body here"

def test_split_frontmatter_invalid():
    # Missing frontmatter
    raw_content = "# Body here\nNo frontmatter"
    with pytest.raises(AdapterParseError):
        _split_frontmatter(raw_content)
