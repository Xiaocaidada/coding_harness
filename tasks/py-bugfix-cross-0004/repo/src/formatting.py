from .stats import median


def summarize_median(values):
    return f"median={median(values):.1f}"
