from .lexer import Token


class ParseError(Exception):
    pass


class Node:
    def __init__(self, kind, value):
        self.kind = kind
        self.value = value


class Parser:
    def __init__(self):
        self.source = ""
        self.pos = 0

    def parse(self, source: str) -> Node:
        self.source = source
        self.pos = 0
        if not source or source[0] not in ('"', "'"):
            raise ParseError("expected string literal")
        token = self._scan_string(source[0])
        if self.pos != len(source):
            raise ParseError("unexpected trailing input")
        return Node("STRING", token.value)

    def _scan_string(self, quote: str) -> Token:
        start = self.pos
        self.pos += 1
        value = []
        while self.pos < len(self.source):
            ch = self.source[self.pos]
            if ch == "\\":
                self.pos += 1
                if self.pos >= len(self.source):
                    raise ParseError("unterminated escape")
                value.append(self.source[self.pos])
                self.pos += 1
                continue
            if ch in ('"', "'"):
                self.pos += 1
                return Token("STRING", "".join(value), start)
            value.append(ch)
            self.pos += 1
        raise ParseError("unterminated string")
