from src.formatting import preview


def test_preview_basic():
    assert preview("abc", 5) == "abc"
