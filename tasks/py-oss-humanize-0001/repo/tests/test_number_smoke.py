from humanize.number import intcomma


def test_intcomma_small_value():
    assert intcomma(100) == "100"
