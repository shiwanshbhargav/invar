"""AST parser for extracting target functions, types, preconditions, and invariants."""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path
from typing import Any

import yaml

from invar.models import FunctionSpec, ParameterSpec

_SECTION_HEADER_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 _-]*):\s*$")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*)$")


def load_yaml_spec(spec_path: str | Path) -> dict[str, dict[str, list[str]]]:
    """Load function preconditions and invariants from a YAML specification file."""
    path = Path(spec_path)
    if not path.exists():
        raise FileNotFoundError(f"Spec file not found: {path}")

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid YAML spec format in {path}: expected a mapping.")

    func_map = raw.get("functions", raw)
    if not isinstance(func_map, dict):
        raise ValueError(f"Invalid 'functions' mapping in {path}.")

    normalized: dict[str, dict[str, list[str]]] = {}
    for fn_name, entry in func_map.items():
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid spec entry for '{fn_name}' in {path}.")
        pre = _coerce_str_list(entry.get("preconditions", []), f"{fn_name}.preconditions")
        inv = _coerce_str_list(entry.get("invariants", []), f"{fn_name}.invariants")
        normalized[str(fn_name)] = {"preconditions": pre, "invariants": inv}
    return normalized


def _coerce_str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"Spec field '{field_name}' must be a list of strings.")
    return [item.strip() for item in value if item.strip()]


def extract_docstring_sections(docstring: str | None) -> tuple[list[str], list[str]]:
    """Extract Preconditions and Invariants bullet lists from a Python docstring."""
    if not docstring:
        return [], []

    cleaned = inspect.cleandoc(docstring)
    sections: dict[str, list[str]] = {"preconditions": [], "invariants": []}
    active_section: str | None = None

    for line in cleaned.splitlines():
        header_match = _SECTION_HEADER_RE.match(line)
        if header_match:
            header = header_match.group(1).strip().lower()
            if header in sections:
                active_section = header
            else:
                active_section = None
            continue

        if active_section is None:
            continue

        stripped = line.strip()
        if not stripped:
            continue

        bullet_match = _BULLET_PREFIX_RE.match(line)
        if bullet_match:
            item = bullet_match.group(1).strip()
            if item:
                sections[active_section].append(item)
        elif sections[active_section]:
            sections[active_section][-1] = f"{sections[active_section][-1]} {stripped}"
        else:
            sections[active_section].append(stripped)

    return sections["preconditions"], sections["invariants"]


def _extract_params(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ParameterSpec]:
    all_args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    params: list[ParameterSpec] = []
    for arg in all_args:
        annotation = ast.unparse(arg.annotation) if arg.annotation is not None else None
        params.append(ParameterSpec(name=arg.arg, annotation=annotation))
    if node.args.vararg is not None:
        ann = ast.unparse(node.args.vararg.annotation) if node.args.vararg.annotation else None
        params.append(ParameterSpec(name=f"*{node.args.vararg.arg}", annotation=ann))
    if node.args.kwarg is not None:
        ann = ast.unparse(node.args.kwarg.annotation) if node.args.kwarg.annotation else None
        params.append(ParameterSpec(name=f"**{node.args.kwarg.arg}", annotation=ann))
    return params


def _extract_source_segment(source: str, node: ast.AST) -> str:
    segment = ast.get_source_segment(source, node)
    if segment is not None:
        return segment
    return ast.unparse(node)


def parse_source(
    source: str,
    *,
    file_path: str | None = None,
    func_name: str | None = None,
    spec_data: dict[str, dict[str, list[str]]] | None = None,
    require_invariants: bool = True,
) -> list[FunctionSpec]:
    """Parse Python source code and return FunctionSpec targets for verification."""
    tree = ast.parse(source)
    specs_by_func = spec_data or {}

    top_level_funcs = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]

    if func_name is not None:
        matches = [node for node in top_level_funcs if node.name == func_name]
        if not matches:
            available = ", ".join(fn.name for fn in top_level_funcs) or "none"
            raise ValueError(
                f"Function '{func_name}' not found (available top-level functions: {available})."
            )
        candidates = matches
    else:
        candidates = top_level_funcs

    extracted: list[FunctionSpec] = []
    for node in candidates:
        doc_pre, doc_inv = extract_docstring_sections(ast.get_docstring(node))
        yaml_entry = specs_by_func.get(node.name, {})
        preconditions = (
            yaml_entry["preconditions"]
            if yaml_entry.get("preconditions")
            else doc_pre
        )
        invariants = (
            yaml_entry["invariants"]
            if yaml_entry.get("invariants")
            else doc_inv
        )

        if not invariants and require_invariants:
            if func_name is not None:
                raise ValueError(
                    f"Function '{node.name}' has no invariants defined in its docstring or --spec file."
                )
            continue

        extracted.append(
            FunctionSpec(
                name=node.name,
                file_path=file_path,
                source=_extract_source_segment(source, node),
                params=_extract_params(node),
                return_type=ast.unparse(node.returns) if node.returns else None,
                preconditions=preconditions,
                invariants=invariants,
                lineno=node.lineno,
            )
        )

    if not extracted:
        raise ValueError(
            "No functions with 'Invariants:' docstrings or matching --spec entries were found."
        )

    return extracted


def parse_file(
    file_path: str | Path,
    *,
    func_name: str | None = None,
    spec_path: str | Path | None = None,
) -> list[FunctionSpec]:
    """Parse a Python source file and extract verifiable function specifications."""
    path = Path(file_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Target Python file not found: {path}")

    source = path.read_text(encoding="utf-8")
    spec_data = load_yaml_spec(spec_path) if spec_path is not None else None
    return parse_source(
        source,
        file_path=str(path),
        func_name=func_name,
        spec_data=spec_data,
    )
