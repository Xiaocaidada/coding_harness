class Token:
    def __init__(self, kind, value, start):
        self.kind = kind
        self.value = value
        self.start = start


def tokenize(source: str) -> list[Token]:
    if not source or source[0] not in ('"', "'"):
        raise ValueError("expected string literal")
    quote = source[0]
    end = source.find(quote, 1)
    if end == -1:
        raise ValueError("unterminated string")
    return [Token("STRING", source[1:end], 0)]
