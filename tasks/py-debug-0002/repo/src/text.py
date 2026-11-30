def truncate(value: str, limit: int) -> str:
    return value[:limit]


def slugify(value: str) -> str:
    return value.lower().replace(" ", "-")


def word_count(value: str) -> int:
    return value.count(" ") + 1
