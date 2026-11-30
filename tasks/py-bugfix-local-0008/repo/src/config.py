import os


def app_mode() -> str:
    return os.environ["APP_MODE"]


def debug_enabled() -> bool:
    return app_mode() == "debug"


def parse_bool(value: str) -> bool:
    return value == "true"


def parse_int(value: str) -> int:
    return int(value)
