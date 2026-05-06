"""Allow ``python -m pinion`` to invoke the CLI."""

from __future__ import annotations

from .cli import app


def main() -> None:
    app()


if __name__ == "__main__":
    main()
