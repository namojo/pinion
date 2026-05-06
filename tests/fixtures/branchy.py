"""Function with several branches and a documented exception path."""


def classify(n: int) -> str:
    """Classify ``n`` into a coarse bucket.

    Raises:
        ValueError: when ``n`` is None.
    """
    if n is None:
        raise ValueError("n must not be None")
    if n < 0:
        return "negative"
    elif n == 0:
        return "zero"
    elif n < 10:
        return "small"
    else:
        return "large"
