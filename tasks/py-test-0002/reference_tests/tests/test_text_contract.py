from src.text import slugify, truncate, word_count


def test_truncate_contract():
    assert truncate("abcdef", 3) == "abc"


def test_slugify_contract():
    assert slugify("Hello World") == "hello-world"


def test_word_count_contract():
    assert word_count("a b") == 2
