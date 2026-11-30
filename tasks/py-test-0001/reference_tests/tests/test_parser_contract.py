from src.parser import Parser


def test_nested_quotes():
    assert Parser().parse("\"a 'b' c\"").value == "a 'b' c"


def test_single_outer_nested_double():
    assert Parser().parse("'a \"b\" c'").value == 'a "b" c'


def test_escaped_quotes():
    assert Parser().parse("\"a \\\"b\\\" c\"").value == 'a "b" c'


def test_plain_value():
    assert Parser().parse('"ok"').value == "ok"
