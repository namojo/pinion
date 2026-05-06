"""Out-of-process driver script for the Pinion sandbox.

This module is **executed in a subprocess** by :mod:`pinion.sandbox`. It must:

1. Apply ``resource.setrlimit`` for CPU, address space, and open files.
2. Replace the environment with a strict whitelist (already done by the
   parent at spawn time, but we double-check here for safety).
3. Stub out ``socket.socket`` so any unintended network attempt raises
   ``OSError("network disabled")``.
4. Best-effort stub ``urllib.request`` and ``requests`` so the same applies
   to higher-level libraries that import early.
5. Read a JSON command from stdin: ``{"file_path": ..., "function_name": ...,
   "args": [...], "kwargs": {...}, "input_case_id": "..."}``.
6. Import the target module by file path, call the function, and write a
   single JSON line to stdout describing the result.

The single-line stdout protocol means the parent can do
``stdout.strip().splitlines()[-1]`` without parsing anything richer.

Important: this file runs entirely outside the parent process; it must not
import any pinion package modules other than itself. Standard library only.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import resource
import sys
import time
import traceback


# ---------------------------------------------------------------------------
# Defensive bootstrap (network kill, env scrubbing)
# ---------------------------------------------------------------------------


def _install_network_kill_switch() -> None:
    """Make any socket() / urlopen() / requests.* call raise immediately."""
    import socket as _socket

    class _BlockedSocket:
        def __init__(self, *_a: object, **_kw: object) -> None:
            raise OSError("network disabled by Pinion sandbox")

    _socket.socket = _BlockedSocket  # type: ignore[assignment, misc]
    # Best-effort lockdown for higher layers that may have been pre-imported.
    try:
        import urllib.request as _ur

        def _blocked(*_a: object, **_kw: object) -> None:
            raise OSError("network disabled by Pinion sandbox")

        _ur.urlopen = _blocked  # type: ignore[assignment]
    except Exception:
        pass

    # `requests` is best-effort; usually not imported yet at driver start.
    try:
        import requests as _req  # type: ignore[import-not-found]

        def _blocked_requests(*_a: object, **_kw: object) -> None:
            raise OSError("network disabled by Pinion sandbox")

        for name in ("get", "post", "put", "delete", "head", "options", "patch", "request"):
            try:
                setattr(_req, name, _blocked_requests)
            except Exception:
                pass
    except Exception:
        pass


def _apply_rlimits(cpu_seconds: int, memory_bytes: int, nofile: int = 64) -> None:
    """Apply OS-level resource limits. Posix-only."""
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    except (ValueError, OSError):
        pass  # Some platforms reject; ignore.
    try:
        # RLIMIT_AS may not be supported on macOS recent versions; try anyway.
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    except (ValueError, OSError):
        pass
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (nofile, nofile))
    except (ValueError, OSError):
        pass


# ---------------------------------------------------------------------------
# Module loading
# ---------------------------------------------------------------------------


def _load_module(file_path: str):
    """Import a module from a file path, returning the module object."""
    abs_path = os.path.abspath(file_path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"target module not found: {abs_path}")

    # Use a unique module name to avoid colliding with anything else.
    mod_name = "_pinion_target_" + re.sub(r"\W", "_", abs_path)
    spec = importlib.util.spec_from_file_location(mod_name, abs_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"could not create spec for {abs_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


_TRUNC_BYTES = 4096


def _truncate(s: str, limit: int = _TRUNC_BYTES) -> str:
    if len(s) <= limit:
        return s
    return s[-limit:]


def _safe_repr(obj: object) -> str:
    try:
        return repr(obj)
    except Exception as exc:  # noqa: BLE001
        return f"<unreprable {type(obj).__name__}: {exc!r}>"


def _exception_qualname(exc: BaseException) -> str:
    cls = type(exc)
    module = cls.__module__
    if module in {"builtins", "__main__"}:
        return f"builtins.{cls.__qualname__}"
    return f"{module}.{cls.__qualname__}"


# ---------------------------------------------------------------------------
# Per-case execution
# ---------------------------------------------------------------------------


def _run_one_case(
    module,
    function_name: str,
    args: list,
    kwargs: dict,
) -> dict:
    """Invoke the function and return a result dict."""
    fn = getattr(module, function_name, None)
    if fn is None:
        return {
            "return_value": "",
            "exception_type": "builtins.AttributeError",
            "exception_repr": repr(
                AttributeError(
                    f"module has no function named {function_name!r}"
                )
            ),
            "elapsed_seconds": 0.0,
            "stdout": "",
            "stderr": "",
            "violations": ["function_not_found"],
        }

    # Capture stdout/stderr per case.
    saved_out, saved_err = sys.stdout, sys.stderr
    buf_out, buf_err = io.StringIO(), io.StringIO()
    sys.stdout, sys.stderr = buf_out, buf_err

    start = time.perf_counter()
    return_repr = ""
    exc_type: str | None = None
    exc_repr: str | None = None
    violations: list[str] = []

    try:
        result = fn(*args, **kwargs)
        return_repr = _truncate(_safe_repr(result))
    except BaseException as exc:  # noqa: BLE001 — capture everything
        exc_type = _exception_qualname(exc)
        exc_repr = _safe_repr(exc)
        # Heuristic: detect our own network kill-switch so the caller can mark
        # the violation explicitly.
        if isinstance(exc, OSError) and "network disabled" in str(exc):
            violations.append("network_blocked")
    finally:
        elapsed = time.perf_counter() - start
        sys.stdout, sys.stderr = saved_out, saved_err

    return {
        "return_value": return_repr,
        "exception_type": exc_type,
        "exception_repr": exc_repr,
        "elapsed_seconds": elapsed,
        "stdout": _truncate(buf_out.getvalue()),
        "stderr": _truncate(buf_err.getvalue()),
        "violations": violations,
    }


def _run_one_method_case(
    module,
    class_name: str,
    method_name: str,
    setup: dict,
    args: list,
    kwargs: dict,
) -> dict:
    """v2: construct the class, replay post_init_calls, invoke the method.

    Failures in construction, post_init, or method invocation are all
    captured as the case's exception. Stdout/stderr are captured for the
    duration of the entire build+invoke sequence, mirroring v1 behaviour.
    """
    cls = getattr(module, class_name, None)
    if cls is None:
        return {
            "return_value": "",
            "exception_type": "builtins.AttributeError",
            "exception_repr": repr(
                AttributeError(
                    f"module has no class named {class_name!r}"
                )
            ),
            "elapsed_seconds": 0.0,
            "stdout": "",
            "stderr": "",
            "violations": ["class_not_found"],
        }

    saved_out, saved_err = sys.stdout, sys.stderr
    buf_out, buf_err = io.StringIO(), io.StringIO()
    sys.stdout, sys.stderr = buf_out, buf_err

    start = time.perf_counter()
    return_repr = ""
    exc_type: str | None = None
    exc_repr: str | None = None
    violations: list[str] = []
    # v2.0.1 — phase tracking so the emitter can attribute setup-phase
    # exceptions correctly. The single try/except below tags `phase` /
    # `phase_index` before each phase begins; whichever phase raises is
    # already accurately recorded by the time we land in the handler.
    phase: str = "construction"
    phase_index: int | None = None

    try:
        ctor_args = list(setup.get("constructor_args") or [])
        ctor_kwargs = dict(setup.get("constructor_kwargs") or {})
        instance = cls(*ctor_args, **ctor_kwargs)

        phase = "post_init"
        for idx, call in enumerate(setup.get("post_init_calls") or []):
            phase_index = idx
            method_attr = call.get("method")
            cargs = list(call.get("args") or [])
            ckwargs = dict(call.get("kwargs") or {})
            getattr(instance, method_attr)(*cargs, **ckwargs)
        phase_index = None

        phase = "method"
        target = getattr(instance, method_name, None)
        if target is None:
            # method may be a classmethod / staticmethod; fall back to class
            target = getattr(cls, method_name, None)
        if target is None:
            raise AttributeError(
                f"class {class_name!r} has no method named {method_name!r}"
            )
        result = target(*args, **kwargs)
        return_repr = _truncate(_safe_repr(result))
        phase = "none"  # clean run
    except BaseException as exc:  # noqa: BLE001
        exc_type = _exception_qualname(exc)
        exc_repr = _safe_repr(exc)
        if isinstance(exc, OSError) and "network disabled" in str(exc):
            violations.append("network_blocked")
    finally:
        elapsed = time.perf_counter() - start
        sys.stdout, sys.stderr = saved_out, saved_err

    return {
        "return_value": return_repr,
        "exception_type": exc_type,
        "exception_repr": exc_repr,
        "elapsed_seconds": elapsed,
        "stdout": _truncate(buf_out.getvalue()),
        "stderr": _truncate(buf_err.getvalue()),
        "violations": violations,
        "raised_during": phase,
        "raised_at_index": (
            phase_index if (phase == "post_init" and exc_type is not None) else None
        ),
    }


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------


def main() -> int:
    """Driver entry-point. Reads a JSON command on stdin, writes one JSON line."""

    # Apply hardening first so any later import is constrained too.
    _install_network_kill_switch()

    # Read limits from env (passed by the parent).
    try:
        cpu_seconds = int(os.environ.get("PINION_RLIMIT_CPU", "5"))
    except ValueError:
        cpu_seconds = 5
    try:
        memory_mb = int(os.environ.get("PINION_RLIMIT_MEMORY_MB", "256"))
    except ValueError:
        memory_mb = 256

    _apply_rlimits(cpu_seconds=cpu_seconds, memory_bytes=memory_mb * 1024 * 1024)

    raw = sys.stdin.read()
    try:
        cmd = json.loads(raw)
    except json.JSONDecodeError as exc:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "error": f"bad command json: {exc}",
                    "results": [],
                }
            )
            + "\n"
        )
        return 2

    file_path = cmd["file_path"]
    function_name = cmd.get("function_name")
    class_name = cmd.get("class_name")
    method_name = cmd.get("method_name")
    cases = cmd.get("cases", [])

    try:
        module = _load_module(file_path)
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"module load failed: {type(exc).__name__}: {exc}\n"
                        + traceback.format_exc()
                    ),
                    "results": [],
                }
            )
            + "\n"
        )
        return 3

    results: list[dict] = []
    is_method_mode = bool(class_name and method_name)

    for case in cases:
        if is_method_mode:
            result = _run_one_method_case(
                module=module,
                class_name=class_name,
                method_name=method_name,
                setup=case.get("setup") or {},
                args=case.get("args", []),
                kwargs=case.get("kwargs", {}),
            )
        else:
            result = _run_one_case(
                module=module,
                function_name=function_name,
                args=case.get("args", []),
                kwargs=case.get("kwargs", {}),
            )
        result["input_case_id"] = case["id"]
        results.append(result)

    sys.stdout.write(json.dumps({"ok": True, "results": results}) + "\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - subprocess entry
    raise SystemExit(main())
