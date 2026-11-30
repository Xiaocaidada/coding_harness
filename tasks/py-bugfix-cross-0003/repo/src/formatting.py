from .stats import mean


def summarize(values):
    return f"mean={mean(values):.1f}"
