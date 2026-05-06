"""Top-level async function — analyzer must refuse it as v1-out-of-scope."""


async def fetch_thing(x: int) -> int:
    return x + 1
