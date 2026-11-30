from src.lexer import tokenize


def test_tokenize_string():
    tokens = tokenize('"ok"')
    assert len(tokens) == 1
    assert tokens[0].kind == "STRING"
    assert tokens[0].value == "ok"
