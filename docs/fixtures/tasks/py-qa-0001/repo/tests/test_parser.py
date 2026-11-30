from src.parser import Parser


def test_existing():
    assert Parser().parse('"ok"').value == "ok"
