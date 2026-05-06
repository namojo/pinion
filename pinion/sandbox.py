"""Process-level isolation for executing one or more InputCases.

Spawns a single subprocess that runs :mod:`pinion._sandbox_driver` and
processes all cases in sequence (one process per ``execute()`` call, not one
per case — far cheaper for typical workloads).

Hardening applied at spawn time:

* Environment scrubbed to a small whitelist (``PATH``, ``HOME``, ``LANG``,
  ``LC_ALL``, ``TMPDIR``, ``PYTHONPATH``).
* Working directory set to a fresh ``tempfile.TemporaryDirectory``.
* A ``sitecustomize.py`` is dropped in that directory (pre-pended to
  ``PYTHONPATH``) so ``socket``/``urllib``/``requests`` are kill-switched at
  import time, before user code can touch them.
* Limits passed via env vars consumed by the driver
  (``PINION_RLIMIT_CPU``, ``PINION_RLIMIT_MEMORY_MB``).
* Wall-clock timeout enforced by ``subprocess.communicate(timeout=...)``.

Failure modes (per SPEC §10):

* Wall-clock exceeded -> raise :class:`SandboxTimeout` with one
  ``BehaviorCapture(sandbox_violations=["timeout"])`` per remaining case if
  the parent wants to keep the partial result. The current implementation
  raises so the engine can decide.
* Driver exits with non-zero before producing JSON -> raise
  :class:`SandboxCrash`.
* Driver writes JSON but for a specific case the function blew up -> NOT a
  sandbox failure; the per-case ``BehaviorCapture`` carries the exception.

This is *not* a security boundary against malicious code; see SPEC §10.1.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .exceptions import SandboxCrash, SandboxError, SandboxTimeout
from .models import BehaviorCapture, InputCase

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_ENV_WHITELIST = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "PYTHONPATH",
)

_SITECUSTOMIZE_BODY = '''\
"""Pinion sandbox sitecustomize — auto-injected.

Disables network and a small set of high-level IO modules at import time,
before any user code in the target file can run.
"""
import builtins as _b


def _block_socket() -> None:
    try:
        import socket as _s
    except Exception:
        return

    class _BlockedSocket:
        def __init__(self, *a, **kw):
            raise OSError("network disabled by Pinion sandbox")

    _s.socket = _BlockedSocket  # type: ignore[assignment, misc]


def _block_urllib() -> None:
    try:
        import urllib.request as _ur
    except Exception:
        return

    def _blocked(*a, **kw):
        raise OSError("network disabled by Pinion sandbox")

    _ur.urlopen = _blocked  # type: ignore[assignment]


def _block_requests() -> None:
    try:
        import requests as _r  # type: ignore[import-not-found]
    except Exception:
        return

    def _blocked(*a, **kw):
        raise OSError("network disabled by Pinion sandbox")

    for _n in ("get", "post", "put", "delete", "head", "options", "patch", "request"):
        try:
            setattr(_r, _n, _blocked)
        except Exception:
            pass


_block_socket()
_block_urllib()
_block_requests()
'''


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def execute(
    file_path: str | Path,
    function_name: str,
    cases: list[InputCase],
    timeout_seconds: float = 5.0,
    memory_mb: int = 256,
    mock_io: bool = True,
    work_dir: str | Path | None = None,
) -> list[BehaviorCapture]:
    """Run all ``cases`` against ``function_name`` defined in ``file_path``.

    All cases are processed by a single subprocess (the driver) for speed;
    this is acceptable because each case is a separate function call, not a
    separate Python interpreter, and the function is supposed to be pure.

    Args:
        file_path: Path to the .py file containing ``function_name``.
        function_name: Top-level function name to invoke.
        cases: Inputs to run, in order.
        timeout_seconds: Wall-clock budget for the *entire* batch (not per
            case). The driver does not currently chunk this further; if you
            need per-case timeouts run :func:`execute` once per case.
        memory_mb: RLIMIT_AS in MiB. Posix-only.
        mock_io: When True (default) drop a ``sitecustomize.py`` that
            kill-switches ``socket``/``urllib``/``requests`` before user
            code imports.
        work_dir: Optional pre-existing working directory. If None, a
            ``tempfile.mkdtemp()`` is used and cleaned up afterward.

    Returns:
        List of :class:`BehaviorCapture`, one per case, in input order.

    Raises:
        SandboxTimeout: wall-clock exceeded.
        SandboxCrash:   driver exited non-zero before emitting JSON.
        SandboxError:   any other unexpected sandbox-level failure.
    """

    if not cases:
        return []

    file_path = str(Path(file_path).resolve())

    cleanup_dir = work_dir is None
    work_dir_path = Path(work_dir) if work_dir is not None else Path(tempfile.mkdtemp(prefix="pinion-sbx-"))

    try:
        if mock_io:
            (work_dir_path / "sitecustomize.py").write_text(_SITECUSTOMIZE_BODY)

        env = _build_sandbox_env(
            mock_io=mock_io,
            work_dir=work_dir_path,
            memory_mb=memory_mb,
            timeout_seconds=timeout_seconds,
        )

        cmd_payload = {
            "file_path": file_path,
            "function_name": function_name,
            "cases": [
                {
                    "id": c.id,
                    "args": list(c.args),
                    "kwargs": dict(c.kwargs),
                }
                for c in cases
            ],
        }

        cmd_argv = [sys.executable, "-I", "-m", "pinion._sandbox_driver"]
        # Note: -I is "isolated" — it ignores user site-packages and
        # PYTHONHOME/PYTHONPATH. We set PYTHONPATH ourselves via env to
        # smuggle the work_dir's sitecustomize back in. -I forces isolated
        # mode but PYTHONPATH from env *is still respected* under -I... no,
        # actually -I implies -E which strips PYTHONPATH. Drop -I and use
        # -s instead, which only ignores user site.
        cmd_argv = [sys.executable, "-s", "-m", "pinion._sandbox_driver"]

        start = time.perf_counter()

        try:
            proc = subprocess.run(  # noqa: S603 — controlled argv
                cmd_argv,
                input=json.dumps(cmd_payload),
                capture_output=True,
                text=True,
                cwd=str(work_dir_path),
                env=env,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxTimeout(
                f"sandbox exceeded wall-clock timeout of {timeout_seconds}s",
                hint="Increase PINION_SANDBOX_TIMEOUT or pick smaller inputs.",
            ) from exc

        elapsed = time.perf_counter() - start

        if proc.returncode != 0 and not proc.stdout.strip():
            raise SandboxCrash(
                f"sandbox driver crashed (rc={proc.returncode}): "
                f"{proc.stderr.strip()[-1000:]}",
                hint="Inspect stderr above for a Python traceback.",
            )

        captures = _parse_driver_output(
            stdout=proc.stdout,
            stderr=proc.stderr,
            returncode=proc.returncode,
            cases=cases,
            total_elapsed=elapsed,
        )
        return captures

    finally:
        if cleanup_dir and work_dir_path.exists():
            shutil.rmtree(work_dir_path, ignore_errors=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_sandbox_env(
    mock_io: bool,
    work_dir: Path,
    memory_mb: int,
    timeout_seconds: float,
) -> dict[str, str]:
    """Construct the env dict for the sandbox subprocess."""
    env: dict[str, str] = {}
    for name in _ENV_WHITELIST:
        if name in os.environ:
            env[name] = os.environ[name]

    env.setdefault("PATH", "/usr/bin:/bin:/usr/local/bin")
    env.setdefault("HOME", str(Path.home()))
    env.setdefault("LANG", "C.UTF-8")

    # Pre-pend work_dir to PYTHONPATH so its sitecustomize.py loads first.
    pp_parts = []
    if mock_io:
        pp_parts.append(str(work_dir))

    # We must keep the parent's PYTHONPATH fragments that contain pinion (so
    # the driver module is importable inside the subprocess). Easiest: use
    # the running interpreter's sys.path directly.
    pp_parts.extend(p for p in sys.path if p)

    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(pp_parts))

    # Limits forwarded to the driver.
    env["PINION_RLIMIT_CPU"] = str(max(1, int(timeout_seconds) + 1))
    env["PINION_RLIMIT_MEMORY_MB"] = str(memory_mb)

    return env


def _parse_driver_output(
    stdout: str,
    stderr: str,
    returncode: int,
    cases: list[InputCase],
    total_elapsed: float,
) -> list[BehaviorCapture]:
    """Decode the driver's JSON line into a list of BehaviorCapture."""
    line = stdout.strip().splitlines()[-1] if stdout.strip() else ""
    if not line:
        raise SandboxCrash(
            f"sandbox driver produced no output (rc={returncode}). "
            f"stderr tail: {stderr.strip()[-1000:]}",
            hint="Inspect stderr; the driver may have died during import.",
        )

    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        raise SandboxCrash(
            f"could not decode driver output: {exc}. line={line!r}",
            hint="Stderr may contain hints; the driver output corrupted JSON.",
        ) from exc

    if not payload.get("ok"):
        raise SandboxError(
            f"sandbox driver reported error: {payload.get('error', '<no detail>')}",
            hint="The target module may have failed to import.",
        )

    raw_results = payload.get("results", [])
    by_id = {r["input_case_id"]: r for r in raw_results}

    captures: list[BehaviorCapture] = []
    for case in cases:
        r = by_id.get(case.id)
        if r is None:
            captures.append(
                BehaviorCapture(
                    input_case_id=case.id,
                    returncode=returncode,
                    sandbox_violations=["missing_result"],
                    elapsed_seconds=0.0,
                )
            )
            continue
        captures.append(
            BehaviorCapture(
                input_case_id=case.id,
                returncode=returncode,
                stdout=r.get("stdout", "") or "",
                stderr=r.get("stderr", "") or "",
                return_value=r.get("return_value", "") or "",
                exception_type=r.get("exception_type"),
                exception_repr=r.get("exception_repr"),
                elapsed_seconds=float(r.get("elapsed_seconds", 0.0)),
                sandbox_violations=list(r.get("violations", []) or []),
                # v2.0.1 — phase tracking. v1 driver does not emit these
                # keys; the model defaults preserve "none"/None.
                raised_during=r.get("raised_during", "none"),
                raised_at_index=r.get("raised_at_index"),
            )
        )

    return captures


# ---------------------------------------------------------------------------
# v2: method execution
# ---------------------------------------------------------------------------


def execute_method(
    file_path: str | Path,
    class_name: str,
    method_name: str,
    cases: list[InputCase],
    timeout_seconds: float = 5.0,
    memory_mb: int = 256,
    mock_io: bool = True,
    work_dir: str | Path | None = None,
) -> list[BehaviorCapture]:
    """Run all ``cases`` against ``class_name.method_name`` defined in
    ``file_path``.

    Each case must carry a populated :class:`pinion.models.MethodSetup`
    (``InputCase.setup``). The driver constructs an instance per case,
    replays each ``post_init_calls`` entry, and then invokes the target
    method with the case's ``args`` / ``kwargs``.

    Behaviour mirrors :func:`execute` but the driver is dispatched in
    method mode by virtue of ``class_name`` + ``method_name`` being set.
    """
    if not cases:
        return []

    file_path = str(Path(file_path).resolve())

    cleanup_dir = work_dir is None
    work_dir_path = (
        Path(work_dir)
        if work_dir is not None
        else Path(tempfile.mkdtemp(prefix="pinion-sbx-"))
    )

    try:
        if mock_io:
            (work_dir_path / "sitecustomize.py").write_text(_SITECUSTOMIZE_BODY)

        env = _build_sandbox_env(
            mock_io=mock_io,
            work_dir=work_dir_path,
            memory_mb=memory_mb,
            timeout_seconds=timeout_seconds,
        )

        cmd_payload = {
            "file_path": file_path,
            "class_name": class_name,
            "method_name": method_name,
            "cases": [
                {
                    "id": c.id,
                    "args": list(c.args),
                    "kwargs": dict(c.kwargs),
                    "setup": (
                        c.setup.model_dump() if c.setup is not None else {
                            "constructor_args": [],
                            "constructor_kwargs": {},
                            "post_init_calls": [],
                        }
                    ),
                }
                for c in cases
            ],
        }

        cmd_argv = [sys.executable, "-s", "-m", "pinion._sandbox_driver"]
        start = time.perf_counter()
        try:
            proc = subprocess.run(  # noqa: S603 — controlled argv
                cmd_argv,
                input=json.dumps(cmd_payload),
                capture_output=True,
                text=True,
                cwd=str(work_dir_path),
                env=env,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxTimeout(
                f"sandbox exceeded wall-clock timeout of {timeout_seconds}s",
                hint="Increase PINION_SANDBOX_TIMEOUT or pick smaller inputs.",
            ) from exc

        elapsed = time.perf_counter() - start

        if proc.returncode != 0 and not proc.stdout.strip():
            raise SandboxCrash(
                f"sandbox driver crashed (rc={proc.returncode}): "
                f"{proc.stderr.strip()[-1000:]}",
                hint="Inspect stderr above for a Python traceback.",
            )

        captures = _parse_driver_output(
            stdout=proc.stdout,
            stderr=proc.stderr,
            returncode=proc.returncode,
            cases=cases,
            total_elapsed=elapsed,
        )
        return captures

    finally:
        if cleanup_dir and work_dir_path.exists():
            shutil.rmtree(work_dir_path, ignore_errors=True)


__all__ = ["execute", "execute_method"]
