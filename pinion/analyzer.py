"""Static profiler for the function under test.

This module is purely deterministic — it never invokes an LLM and never
executes target code. It builds a :class:`pinion.models.FunctionProfile`
from a source file + function name using only :mod:`ast` and the standard
library. See ``docs/SPEC.md`` §3.1 for the contract.

Public API:

    profile_function(file_path, function_name) -> FunctionProfile

The function expects v1's "pure-candidate" target shape: a top-level
``def`` (NOT ``async def``, NOT a method on a class). Anything else
raises :class:`pinion.exceptions.AnalyzerError` with a precise message,
following the SPEC §9 error mapping.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Any

from .exceptions import AnalyzerError
from .models import ArgSpec, ClassProfile, FunctionProfile

# ---------------------------------------------------------------------------
# Configuration: AST node classes counted as branches and impure prefixes
# ---------------------------------------------------------------------------

# SPEC §3.1: count of If, For, While, Try, With, BoolOp, IfExp, Match nodes
# inside the function body. We additionally count async variants and
# AST-level "ExceptHandler" so that a try/except cluster contributes one
# branch per handler (matching the user mission spec which lists try/except
# explicitly).
_BRANCH_NODE_TYPES: tuple[type[ast.AST], ...] = (
    ast.If,
    ast.IfExp,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.BoolOp,
    ast.Match,
)

# SPEC §1.4 / §3.1: dotted-name prefixes considered impure. If any
# called_externals entry starts with one of these (matching either the
# whole prefix or a `prefix.` segment), is_pure_candidate becomes False.
IMPURE_PREFIXES: frozenset[str] = frozenset(
    {
        "os",
        "sys",
        "socket",
        "requests",
        "urllib",
        "urllib2",
        "urllib3",
        "httpx",
        "http",
        "subprocess",
        "open",
        "sqlite3",
        "psycopg2",
        "pymysql",
        "redis",
        "pathlib",
        "pickle",
        "shutil",
        "tempfile",
        "io",
    }
)

# Whitelisted bare-builtin names also considered impure when called.
_IMPURE_BUILTINS: frozenset[str] = frozenset({"open", "input", "exec", "eval"})


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _read_source(file_path: Path) -> str:
    """Read the source file as UTF-8 text. Raise AnalyzerError on failure."""
    try:
        return file_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise AnalyzerError(f"file not found: {file_path}") from exc
    except OSError as exc:
        raise AnalyzerError(f"cannot read file {file_path}: {exc}") from exc


def _parse(source: str, file_path: Path) -> ast.Module:
    try:
        return ast.parse(source, filename=str(file_path))
    except SyntaxError as exc:
        raise AnalyzerError(
            f"parse error in {file_path}: {exc.msg} (line {exc.lineno})"
        ) from exc


def _find_function(
    tree: ast.Module, function_name: str, file_path: Path
) -> ast.FunctionDef:
    """Locate a top-level FunctionDef matching ``function_name``.

    v1 explicitly rejects:
      - async functions (``AsyncFunctionDef``) — reserved for v1.1
      - class methods (FunctionDef nested inside a ClassDef)
    Both raise AnalyzerError with the SPEC §9-prescribed message.
    """
    # Top-level scan first.
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name == function_name:
            raise AnalyzerError(
                f"not supported in v1: async function ({function_name})"
            )
        if isinstance(node, ast.FunctionDef) and node.name == function_name:
            return node

    # If not found at top level, see if it lives inside a class — we want a
    # specific error message in that case.
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for member in node.body:
                if (
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and member.name == function_name
                ):
                    raise AnalyzerError(
                        f"not supported in v1: class method "
                        f"({node.name}.{function_name})"
                    )

    raise AnalyzerError(f"function not found: {function_name}")


def _annotation_to_str(annotation: ast.AST | None) -> str | None:
    """Convert an annotation AST node to its string form, or None."""
    if annotation is None:
        return None
    try:
        return ast.unparse(annotation)
    except Exception:  # pragma: no cover - defensive
        return None


def _default_to_str(default: ast.AST | None) -> str | None:
    if default is None:
        return None
    try:
        return ast.unparse(default)
    except Exception:  # pragma: no cover
        return None


def _build_arg_specs(func: ast.FunctionDef) -> list[ArgSpec]:
    """Build the structured ArgSpec list from the function's arguments node."""
    args_node = func.args
    specs: list[ArgSpec] = []

    # Positional-only + regular positional args. defaults align to the tail
    # of (posonlyargs + args).
    pos_args: list[ast.arg] = list(args_node.posonlyargs) + list(args_node.args)
    n_pos = len(pos_args)
    n_pos_defaults = len(args_node.defaults)
    pos_default_offset = n_pos - n_pos_defaults

    for idx, arg in enumerate(pos_args):
        default_node: ast.AST | None = None
        if idx >= pos_default_offset:
            default_node = args_node.defaults[idx - pos_default_offset]
        specs.append(
            ArgSpec(
                name=arg.arg,
                annotation=_annotation_to_str(arg.annotation),
                default=_default_to_str(default_node),
                kind="positional",
            )
        )

    # *args
    if args_node.vararg is not None:
        specs.append(
            ArgSpec(
                name=args_node.vararg.arg,
                annotation=_annotation_to_str(args_node.vararg.annotation),
                default=None,
                kind="var_positional",
            )
        )

    # keyword-only args. kw_defaults aligns 1:1 with kwonlyargs (None for "no default").
    for arg, default_node in zip(args_node.kwonlyargs, args_node.kw_defaults):
        specs.append(
            ArgSpec(
                name=arg.arg,
                annotation=_annotation_to_str(arg.annotation),
                default=_default_to_str(default_node),
                kind="keyword",
            )
        )

    # **kwargs
    if args_node.kwarg is not None:
        specs.append(
            ArgSpec(
                name=args_node.kwarg.arg,
                annotation=_annotation_to_str(args_node.kwarg.annotation),
                default=None,
                kind="var_keyword",
            )
        )

    return specs


def _build_signature(func: ast.FunctionDef, args: list[ArgSpec]) -> str:
    """Reconstruct a human-readable signature string.

    Example: ``"def add(a: int, b: int = 0) -> int"``.
    """
    parts: list[str] = []
    saw_var_positional = False

    pos_only_count = len(func.args.posonlyargs)
    seen_positional = 0

    for spec in args:
        if spec.kind == "var_positional":
            saw_var_positional = True
            piece = f"*{spec.name}"
            if spec.annotation:
                piece += f": {spec.annotation}"
            parts.append(piece)
            continue

        if spec.kind == "var_keyword":
            piece = f"**{spec.name}"
            if spec.annotation:
                piece += f": {spec.annotation}"
            parts.append(piece)
            continue

        if spec.kind == "keyword":
            # A bare `*` separator is needed before keyword-only args ONLY
            # when there is no `*args`. Insert it lazily on the first such
            # encounter.
            if not saw_var_positional and not any(p == "*" for p in parts):
                parts.append("*")
                saw_var_positional = True

        # positional or keyword: name [: annotation] [= default]
        piece = spec.name
        if spec.annotation:
            piece += f": {spec.annotation}"
        if spec.default is not None:
            piece += f" = {spec.default}" if spec.annotation else f"={spec.default}"
        parts.append(piece)

        if spec.kind == "positional":
            seen_positional += 1
            if seen_positional == pos_only_count and pos_only_count > 0:
                parts.append("/")

    sig = f"def {func.name}({', '.join(parts)})"
    if func.returns is not None:
        ret = _annotation_to_str(func.returns)
        if ret:
            sig += f" -> {ret}"
    return sig


def _count_branches(func: ast.FunctionDef) -> int:
    """Walk the body and count branch-bearing AST nodes."""
    count = 0
    for child in ast.walk(func):
        if child is func:
            continue
        if isinstance(child, _BRANCH_NODE_TYPES):
            count += 1
    return count


def _dotted_name(node: ast.AST) -> str | None:
    """Best-effort dotted-name reconstruction for an ast.Call func node.

    - Name -> "name"
    - Attribute over Name -> "name.attr"
    - Attribute over Attribute -> "a.b.c"
    Returns None for dynamic call shapes (Subscript, Call, etc.).
    """
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        if parent is None:
            return None
        return f"{parent}.{node.attr}"
    return None


def _collect_called_externals(func: ast.FunctionDef) -> list[str]:
    """Collect dotted call targets in declaration order, deduplicated.

    A 'called external' is the textual target of any ``ast.Call`` whose
    func reduces to a dotted-name path (Name or Attribute chain).
    """
    seen: dict[str, None] = {}  # dict preserves insertion order, used as ordered set
    for child in ast.walk(func):
        if isinstance(child, ast.Call):
            name = _dotted_name(child.func)
            if name is not None and name not in seen:
                seen[name] = None
    return list(seen.keys())


def _is_impure(called_externals: list[str]) -> bool:
    """True if any external call hits the impure prefix set."""
    for name in called_externals:
        head = name.split(".", 1)[0]
        if head in IMPURE_PREFIXES:
            return True
        if name in _IMPURE_BUILTINS:
            return True
    return False


def _function_source(func: ast.FunctionDef, full_source: str) -> str:
    """Return the function's source. Prefer ast.get_source_segment for
    fidelity; fall back to ast.unparse if get_source_segment is unavailable."""
    seg = ast.get_source_segment(full_source, func, padded=False)
    if seg:
        return seg
    return ast.unparse(func)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _docstring(func: ast.FunctionDef) -> str | None:
    return ast.get_docstring(func, clean=False)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def profile_function(file_path: Any, function_name: str) -> FunctionProfile:
    """Build a :class:`FunctionProfile` for ``function_name`` defined in ``file_path``.

    Per SPEC §3.1, ``file_path`` is documented as a string but we accept any
    path-like object (str, :class:`pathlib.Path`) for caller convenience. The
    profile's ``file_path`` field is always populated with an absolute string.

    Raises:
        AnalyzerError: file not found, parse error, function not found, or
            the function is rejected (class method / async).
    """
    path = Path(file_path).expanduser().resolve()
    source_text = _read_source(path)
    tree = _parse(source_text, path)
    func = _find_function(tree, function_name, path)

    args = _build_arg_specs(func)
    signature = _build_signature(func, args)

    type_hints: dict[str, str] = {}
    for spec in args:
        if spec.annotation is not None:
            type_hints[spec.name] = spec.annotation
    if func.returns is not None:
        ret = _annotation_to_str(func.returns)
        if ret is not None:
            type_hints["return"] = ret

    branch_count = _count_branches(func)
    called = _collect_called_externals(func)
    impure = _is_impure(called)
    src = _function_source(func, source_text)
    src_hash = _sha256_hex(src)

    return FunctionProfile(
        name=function_name,
        file_path=str(path),
        signature=signature,
        type_hints=type_hints,
        docstring=_docstring(func),
        source=src,
        args=args,
        branch_count=branch_count,
        called_externals=called,
        is_pure_candidate=not impure,
        source_hash=src_hash,
    )


# ---------------------------------------------------------------------------
# v2: Class profiling
# ---------------------------------------------------------------------------


def list_top_level_functions(file_path: Any) -> list[str]:
    """List public top-level function names defined in ``file_path``.

    Used by CLI / MCP module mode (v1) and by v2 ``--class`` walkers when
    the class lookup is delegated externally. Names beginning with an
    underscore are filtered out.
    """
    path = Path(file_path).expanduser().resolve()
    source = _read_source(path)
    tree = _parse(source, path)
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                names.append(node.name)
    return names


def list_class_methods(file_path: Any, class_name: str) -> list[str]:
    """Return public method names defined directly in ``class_name``.

    Excludes dunder methods and underscore-prefixed names. Inherited
    methods are not included (we look only at this class body)."""
    path = Path(file_path).expanduser().resolve()
    source = _read_source(path)
    tree = _parse(source, path)
    cls = _find_class(tree, class_name)
    names: list[str] = []
    for member in cls.body:
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if member.name.startswith("_"):
                continue
            names.append(member.name)
    return names


def _find_class(tree: ast.Module, class_name: str) -> ast.ClassDef:
    """Locate a top-level ClassDef matching ``class_name``."""
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return node
    raise AnalyzerError(f"class not found: {class_name}")


def _decorator_name(dec: ast.AST) -> str | None:
    """Reduce a decorator AST to a dotted name. Returns None for calls
    with arguments where we keep the bare name as well (e.g. dataclass())."""
    if isinstance(dec, ast.Call):
        return _dotted_name(dec.func)
    return _dotted_name(dec)


def _is_dataclass_decorated(cls: ast.ClassDef) -> bool:
    for dec in cls.decorator_list:
        name = _decorator_name(dec)
        if name in {"dataclass", "dataclasses.dataclass"}:
            return True
    return False


def _is_pydantic_subclass(cls: ast.ClassDef) -> bool:
    """Heuristic: True iff any base reduces to a name ending in ``BaseModel``.

    This catches `BaseModel`, `pydantic.BaseModel`, and project-local
    ``CommonBaseModel`` subclasses. The judgement is deliberately
    conservative — it informs prompt phrasing only, not a refusal.
    """
    for base in cls.bases:
        name = _dotted_name(base)
        if not name:
            continue
        tail = name.rsplit(".", 1)[-1]
        if tail == "BaseModel":
            return True
    return False


def _check_class_refusal(cls: ast.ClassDef) -> None:
    """Apply v2 honesty rules: refuse ABCs, metaclass-heavy, init_subclass.

    Raises :class:`AnalyzerError` with a precise message when the class
    is not safe for v2.0 method characterization.
    """
    # Metaclass via class kwargs (`class Foo(metaclass=Meta): ...`).
    for kw in cls.keywords:
        if kw.arg == "metaclass":
            raise AnalyzerError(
                f"not supported in v2.0: class {cls.name!r} uses a custom "
                f"metaclass; metaclass-heavy classes are out of scope."
            )

    # ABC inheritance — refuse if any base reduces to a name ending in 'ABC'
    # (covers abc.ABC, abc.ABCMeta-derived bases, common project conventions).
    for base in cls.bases:
        name = _dotted_name(base)
        if not name:
            continue
        tail = name.rsplit(".", 1)[-1]
        if tail in {"ABC", "ABCMeta"}:
            raise AnalyzerError(
                f"not supported in v2.0: class {cls.name!r} is an abstract "
                f"base class (inherits {name})."
            )

    # __new__ / __init_subclass__ overrides: warn-and-refuse by default.
    for member in cls.body:
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if member.name in {"__new__", "__init_subclass__"}:
                raise AnalyzerError(
                    f"not supported in v2.0: class {cls.name!r} overrides "
                    f"{member.name!r}; metaclass-heavy classes are out of scope."
                )


def _build_init_arg_specs(init_fn: ast.FunctionDef | None) -> list[ArgSpec]:
    """Like :func:`_build_arg_specs` but skips the implicit ``self`` slot."""
    if init_fn is None:
        return []
    specs = _build_arg_specs(init_fn)
    # Drop the leading 'self' positional, which is always present for
    # instance __init__ definitions in source.
    if specs and specs[0].name == "self" and specs[0].kind == "positional":
        return specs[1:]
    return specs


def _synth_init_from_attributes(
    instance_attributes: dict[str, str],
    cls: ast.ClassDef,
) -> tuple[str, list[ArgSpec]]:
    """Synthesise an __init__ signature for dataclass / pydantic models that
    don't define one explicitly. Mirrors how dataclass / pydantic generate
    constructors: each annotated attribute becomes a keyword argument with
    its assignment-side default (if present).
    """
    defaults: dict[str, str] = {}
    for member in cls.body:
        if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
            if member.value is not None:
                rendered = _default_to_str(member.value)
                if rendered is not None:
                    defaults[member.target.id] = rendered

    specs: list[ArgSpec] = []
    for name, annotation in instance_attributes.items():
        specs.append(
            ArgSpec(
                name=name,
                annotation=annotation,
                default=defaults.get(name),
                kind="keyword",
            )
        )

    pieces: list[str] = []
    for spec in specs:
        piece = spec.name
        if spec.annotation:
            piece += f": {spec.annotation}"
        if spec.default is not None:
            piece += f" = {spec.default}" if spec.annotation else f"={spec.default}"
        pieces.append(piece)
    if pieces:
        signature = f"def __init__(self, *, {', '.join(pieces)})"
    else:
        signature = "def __init__(self)"
    return signature, specs


def _collect_instance_attributes(cls: ast.ClassDef) -> dict[str, str]:
    """Collect class-level ``name: Annotation`` pairs in declaration order.

    Plain assignments (no annotation) are skipped because we cannot reliably
    type-tag them without running the class body.
    """
    out: dict[str, str] = {}
    for member in cls.body:
        if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
            ann = _annotation_to_str(member.annotation)
            if ann is not None:
                out[member.target.id] = ann
    return out


def _find_init_method(cls: ast.ClassDef) -> ast.FunctionDef | None:
    for member in cls.body:
        if (
            isinstance(member, ast.FunctionDef)
            and member.name == "__init__"
        ):
            return member
    return None


def _classify_decorator_kind(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
) -> str:
    """Return one of 'method', 'classmethod', 'staticmethod' for the
    given method definition by inspecting decorators."""
    for dec in func.decorator_list:
        name = _decorator_name(dec)
        if name == "classmethod":
            return "classmethod"
        if name == "staticmethod":
            return "staticmethod"
    return "method"


def profile_class(file_path: Any, class_name: str) -> ClassProfile:
    """Build a :class:`ClassProfile` for ``class_name`` defined in ``file_path``.

    Refuses ABCs, metaclass-heavy classes, and classes overriding
    ``__new__`` / ``__init_subclass__``. Returns a profile that the v2
    synthesizer / sandbox use to construct instances.
    """
    path = Path(file_path).expanduser().resolve()
    source_text = _read_source(path)
    tree = _parse(source_text, path)
    cls = _find_class(tree, class_name)

    _check_class_refusal(cls)

    is_dc = _is_dataclass_decorated(cls)
    is_pyd = _is_pydantic_subclass(cls)
    base_classes: list[str] = []
    for base in cls.bases:
        n = _dotted_name(base)
        if n is not None:
            base_classes.append(n)

    instance_attributes = _collect_instance_attributes(cls)
    init_fn = _find_init_method(cls)

    if init_fn is not None:
        init_signature_args = _build_init_arg_specs(init_fn)
        # Render signature without the synthetic self.
        sig = _build_signature(init_fn, _build_arg_specs(init_fn))
        # Replace the bare function name (always __init__) — already correct.
        init_signature = sig
        # Pure-init heuristic: same impure-prefix gate as functions.
        called = _collect_called_externals(init_fn)
        can_construct_safely = not _is_impure(called)
    else:
        # Dataclass or pydantic-style class without explicit __init__: synth.
        init_signature, init_signature_args = _synth_init_from_attributes(
            instance_attributes, cls
        )
        can_construct_safely = True

    return ClassProfile(
        name=class_name,
        init_signature=init_signature,
        init_args=init_signature_args,
        instance_attributes=instance_attributes,
        base_classes=base_classes,
        is_dataclass=is_dc,
        is_pydantic=is_pyd,
        can_construct_safely=can_construct_safely,
    )


def _build_method_function_profile(
    cls: ast.ClassDef,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    file_path: str,
    full_source: str,
    class_profile: ClassProfile,
) -> FunctionProfile:
    """Build a FunctionProfile from a method node (drops self/cls if any)."""
    if isinstance(method, ast.AsyncFunctionDef):
        raise AnalyzerError(
            f"not supported in v2.0: async method "
            f"({cls.name}.{method.name})"
        )

    bound_kind = _classify_decorator_kind(method)

    raw_args = _build_arg_specs(method)
    if bound_kind == "method" and raw_args and raw_args[0].name == "self":
        public_args = raw_args[1:]
    elif bound_kind == "classmethod" and raw_args and raw_args[0].name == "cls":
        public_args = raw_args[1:]
    else:
        public_args = raw_args

    # Build a signature that reflects the method as the LLM/caller will call
    # it: drop the leading self/cls slot.
    visible_args = public_args
    sig = _build_signature(method, visible_args)
    # Replace the function name slot in `def NAME(...)` — _build_signature uses
    # method.name already so the rendered string is correct.

    type_hints: dict[str, str] = {}
    for spec in visible_args:
        if spec.annotation is not None:
            type_hints[spec.name] = spec.annotation
    if method.returns is not None:
        ret = _annotation_to_str(method.returns)
        if ret is not None:
            type_hints["return"] = ret

    branch_count = _count_branches(method)
    called = _collect_called_externals(method)
    impure = _is_impure(called)
    src = _function_source(method, full_source)
    src_hash = _sha256_hex(src)

    return FunctionProfile(
        name=method.name,
        file_path=file_path,
        signature=sig,
        type_hints=type_hints,
        docstring=_docstring(method),
        source=src,
        args=visible_args,
        branch_count=branch_count,
        called_externals=called,
        is_pure_candidate=not impure,
        source_hash=src_hash,
        class_context=class_profile,
        bound_kind=bound_kind,  # type: ignore[arg-type]
    )


def profile_method(
    file_path: Any, class_name: str, method_name: str
) -> FunctionProfile:
    """Build a :class:`FunctionProfile` for a class method.

    Behaviour mirrors :func:`profile_function` but:
      - the target lives inside a class
      - the returned profile carries a populated ``class_context``
      - ``bound_kind`` is set from decorators (default ``"method"``)
      - ``self`` / ``cls`` slots are dropped from ``args`` and ``type_hints``

    Refuses async methods (deferred to v2.1) and inherits the class-level
    refusal rules from :func:`profile_class`.
    """
    path = Path(file_path).expanduser().resolve()
    source_text = _read_source(path)
    tree = _parse(source_text, path)
    cls = _find_class(tree, class_name)
    _check_class_refusal(cls)

    method: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for member in cls.body:
        if (
            isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
            and member.name == method_name
        ):
            method = member
            break
    if method is None:
        raise AnalyzerError(
            f"method not found: {class_name}.{method_name}"
        )

    class_profile = profile_class(path, class_name)

    return _build_method_function_profile(
        cls=cls,
        method=method,
        file_path=str(path),
        full_source=source_text,
        class_profile=class_profile,
    )


__all__ = [
    "profile_function",
    "profile_class",
    "profile_method",
    "list_top_level_functions",
    "list_class_methods",
    "IMPURE_PREFIXES",
]
