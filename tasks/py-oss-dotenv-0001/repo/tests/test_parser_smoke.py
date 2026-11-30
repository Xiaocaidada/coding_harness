from io import StringIO

from dotenv.parser import parse_stream


def test_plain_binding():
    bindings = list(parse_stream(StringIO("a=b\n")))
    assert bindings[0].key == "a"
    assert bindings[0].value == "b"
