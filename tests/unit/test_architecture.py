"""Enforce the dependency rules in docs/ARCHITECTURE.md by reading every import.

domain          <- application <- infrastructure
                               <- interfaces (via bootstrap)
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "aegis"

FRAMEWORKS = {"streamlit", "fastapi", "sqlite3", "sqlalchemy", "psycopg", "pandas", "altair",
              "anthropic", "openai", "ollama", "langchain", "langgraph", "google"}

# layer -> (forbidden aegis layers, forbidden third-party/stdlib modules)
RULES = {
    "domain": ({"application", "infrastructure", "interfaces", "bootstrap"}, FRAMEWORKS),
    "application": ({"infrastructure", "interfaces", "bootstrap"}, FRAMEWORKS),
    "core": ({"domain", "application", "infrastructure", "interfaces", "bootstrap"}, FRAMEWORKS),
    "infrastructure": ({"interfaces", "bootstrap", "application"}, {"streamlit", "fastapi"}),
    "interfaces": ({"infrastructure"}, set()),
}


def imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def violations(layer: str) -> list[str]:
    forbidden_layers, forbidden_modules = RULES[layer]
    found = []
    for path in sorted((SRC / layer).rglob("*.py")):
        for name in imports_of(path):
            parts = name.split(".")
            crosses_layer = parts[0] == "aegis" and len(parts) > 1 and parts[1] in forbidden_layers
            if crosses_layer or parts[0] in forbidden_modules:
                found.append(f"{path.relative_to(SRC)} imports {name}")
    return found


@pytest.mark.parametrize("layer", sorted(RULES))
def test_layer_respects_dependency_rules(layer):
    assert (SRC / layer).is_dir()
    assert violations(layer) == []


def test_only_infrastructure_touches_sqlite():
    users = {str(p.relative_to(SRC)) for p in SRC.rglob("*.py") if "sqlite3" in imports_of(p)}
    assert users and all(u.startswith("infrastructure") for u in users)


def test_no_empty_placeholder_modules():
    """Every non-package module must contain code (docstring-only files are placeholders)."""
    empty = []
    for path in SRC.rglob("*.py"):
        if path.name == "__init__.py":
            continue
        body = [n for n in ast.parse(path.read_text(encoding="utf-8")).body
                if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        if not body:
            empty.append(str(path.relative_to(SRC)))
    assert empty == []
