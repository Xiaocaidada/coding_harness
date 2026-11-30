from .text import truncate


def preview(value: str, limit: int = 20) -> str:
    return truncate(value, limit - 1)
