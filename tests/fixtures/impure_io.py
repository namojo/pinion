"""Impure function — opens a file. Used to exercise impure-detection."""

import os


def read_first_line(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.readline()
    return os.path.basename(path) + ":" + text
