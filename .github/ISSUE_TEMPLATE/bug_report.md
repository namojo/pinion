---
name: Bug report
about: Something Pinion did that it shouldn't have, or didn't do that it should have
title: "[bug] "
labels: bug
assignees: ''
---

## What happened

<!-- Short, plain-language description of the problem. -->

## Steps to reproduce

```bash
# Minimal command(s) that reproduce the issue.
# Include the target function/module, the LLM provider, and any flags used.
```

If the input file is small, paste it here:

```python
# legacy_module.py — the function under test
```

## What you expected

<!-- What should have happened instead. -->

## What actually happened

<!-- Paste the full CLI output, including the full traceback if there was an error. -->

## Environment

- Pinion version: <!-- `pinion --version` -->
- Python: <!-- `python --version` -->
- OS: <!-- macOS / Linux / Windows + version -->
- LLM provider + model: <!-- e.g. anthropic / claude-sonnet-4-5 -->
- MCP client (if applicable): <!-- Claude Code, Cursor, ... -->

## Generated test file

If Pinion produced a pytest file, paste the relevant excerpt (or attach the whole file). Especially helpful when behaviour was pinned incorrectly.

## Anything else

<!-- Workarounds you tried, similar issues, hunches about the cause, etc. -->
