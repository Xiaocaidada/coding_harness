from src.text import slugify, truncate, word_count


def test_truncate_basic():
    assert truncate("abc", 5) == "abc"


def test_slugify_basic():
    assert slugify("hello world") == "hello-world"


def test_word_count_basic():
    assert word_count("a b c") == 3
