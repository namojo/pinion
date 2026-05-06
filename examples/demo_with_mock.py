"""Pinion mock-LLM demo runner.

Runs one full characterization cycle on ``examples/demo_legacy.slugify``
using a deterministic in-memory fake LLM (no network, no API key).

Outputs:

* prints the synthesized InputCases to stdout (id + category + rationale)
* prints the captured behaviors (return_value or exception_type)
* prints a coverage summary
* writes the emitted pytest file to ``examples/test_slugify_pinned.py``
* invokes ``python -m pytest`` on that file and asserts it passes

Run with::

    python3 examples/demo_with_mock.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from pinion import engine  # noqa: E402


# ---------------------------------------------------------------------------
# Canned LLM responses (one per round)
# ---------------------------------------------------------------------------


_SLUGIFY_CASES = {
    "cases": [
        {
            "id": "normal_simple",
            "args": ["Hello World"],
            "kwargs": {},
            "rationale": "ordinary alphanumeric input with one space",
            "expected_category": "normal",
        },
        {
            "id": "normal_punctuation",
            "args": ["Hello, World!  Foo--Bar"],
            "kwargs": {},
            "rationale": "punctuation and double-hyphen collapse path",
            "expected_category": "normal",
        },
        {
            "id": "normal_unicode_letters",
            "args": ["Café Crème"],
            "kwargs": {},
            "rationale": "unicode letters fall outside [A-Za-z0-9] and become hyphens",
            "expected_category": "normal",
        },
        {
            "id": "boundary_empty",
            "args": [""],
            "kwargs": {},
            "rationale": "empty string short-circuit branch",
            "expected_category": "boundary",
        },
        {
            "id": "boundary_whitespace_only",
            "args": ["   \t  "],
            "kwargs": {},
            "rationale": "whitespace-only triggers the empty-stripped branch",
            "expected_category": "boundary",
        },
        {
            "id": "boundary_only_punctuation",
            "args": ["!!!---???"],
            "kwargs": {},
            "rationale": "only non-word characters collapse to empty after strip-hyphens",
            "expected_category": "boundary",
        },
        {
            "id": "exception_non_string_int",
            "args": [123],
            "kwargs": {},
            "rationale": "non-string triggers TypeError",
            "expected_category": "exception",
        },
        {
            "id": "exception_non_string_none",
            "args": [None],
            "kwargs": {},
            "rationale": "None also triggers TypeError",
            "expected_category": "exception",
        },
    ]
}


class CannedLLM:
    """Returns predetermined JSON payloads on each call. No network."""

    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self._payloads = list(payloads)
        self.calls = 0

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls += 1
        if not self._payloads:
            return json.dumps({"cases": []})
        return json.dumps(self._payloads.pop(0))

    def health_check(self) -> dict[str, Any]:
        return {"ok": True, "provider": "canned-mock", "model": "fake-1"}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    examples = REPO_ROOT / "examples"
    target = examples / "demo_legacy.py"
    out_path = examples / "test_slugify_pinned.py"

    print(f"[demo] target: {target}")
    print(f"[demo] function: slugify")
    print(f"[demo] LLM: in-memory canned mock (no network)")
    print()

    fake = CannedLLM([_SLUGIFY_CASES])

    result = engine.characterize(
        file_path=str(target),
        function_name="slugify",
        max_cases=8,
        coverage_threshold=0.6,
        max_rounds=1,
        output_path=str(out_path),
        llm_client=fake,
    )

    # ---- Synthesized inputs --------------------------------------------------
    print("[demo] synthesized input cases:")
    for case in result.input_cases:
        print(f"  - {case.id:<32} [{case.expected_category:<9}] {case.rationale}")

    # ---- Captured behavior --------------------------------------------------
    print()
    print("[demo] captured behaviors:")
    for cap in result.captures:
        if cap.exception_type:
            shown = f"{cap.exception_type} {cap.exception_repr}"
        else:
            shown = cap.return_value
        print(f"  - {cap.input_case_id:<32} -> {shown}")

    # ---- Coverage -----------------------------------------------------------
    cov = result.coverage
    line_pct = (cov.lines_covered / cov.lines_total) if cov.lines_total else 0.0
    branch_pct = (
        (cov.branches_covered / cov.branches_total) if cov.branches_total else 0.0
    )
    print()
    print(
        f"[demo] coverage: line {line_pct:.0%} ({cov.lines_covered}/{cov.lines_total}), "
        f"branch {branch_pct:.0%} ({cov.branches_covered}/{cov.branches_total}), "
        f"sufficient={cov.is_sufficient}"
    )
    if cov.missing_lines or cov.missing_branches:
        print(
            f"[demo] gaps: missing_lines={cov.missing_lines}, "
            f"missing_branches={cov.missing_branches}"
        )

    print()
    print(f"[demo] pytest file written to: {out_path}")
    print(f"[demo] LLM round count: {result.llm_rounds}")
    print(f"[demo] elapsed: {result.elapsed_seconds:.3f}s")

    # ---- Run the synthesized pytest file ------------------------------------
    print()
    print("[demo] running synthesized pytest file...")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(out_path),
            "-v",
            "--no-header",
            "-p",
            "no:cacheprovider",
        ],
        capture_output=True,
        text=True,
        cwd=str(examples),
        timeout=60,
        check=False,
    )
    print(proc.stdout)
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        print(f"[demo] pytest FAILED (rc={proc.returncode})", file=sys.stderr)
        return proc.returncode

    print("[demo] OK — synthesized tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
