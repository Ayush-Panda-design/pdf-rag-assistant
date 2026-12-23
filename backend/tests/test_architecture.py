"""Enforces the layer rules so the architecture cannot drift silently."""

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "app"

# package -> app packages it may import (its own package is always allowed).
ALLOWED: dict[str, set[str]] = {
    "core": set(),
    "prompt": set(),
    "db": {"core"},
    "llm": {"core"},
    "rag": {"core"},
    "storage": {"core"},
    "jobs": {"core"},
    "workflow": {"core"},
    "drafting": {"core"},
    "identity": {"core", "services"},
    "repositories": {"core", "db", "rag", "jobs", "workflow"},
    "schemas": {"core"},
    "services": {
        "core",
        "llm",
        "rag",
        "storage",
        "jobs",
        "workflow",
        "repositories",
        "prompt",
        "schemas",
        "drafting",
    },
    "api": {"core", "services", "schemas"},
}


def _layer(path: Path) -> str:
    relative = path.relative_to(SRC)
    return relative.parts[0] if len(relative.parts) > 1 else relative.stem


def _imported_layers(tree: ast.AST) -> set[str]:
    layers: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        for name in names:
            parts = name.split(".")
            if parts[0] == "app" and len(parts) > 1:
                layers.add(parts[1])
    return layers


def test_layers_only_import_what_they_are_allowed_to() -> None:
    violations: list[str] = []
    for path in SRC.rglob("*.py"):
        layer = _layer(path)
        if layer not in ALLOWED:  # main.py is the composition root and may import anything
            continue
        imported = _imported_layers(ast.parse(path.read_text(encoding="utf-8")))
        illegal = imported - ALLOWED[layer] - {layer}
        if illegal:
            violations.append(f"{path.relative_to(SRC)} imports {sorted(illegal)}")
    assert not violations, "\n".join(violations)


_FORBIDDEN_LITERALS = [
    re.compile(r"https?://"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\b(?:gemini|claude|sarvam|embeddinggemma)-[0-9a-z.\-]+", re.IGNORECASE),
]


def test_no_hardcoded_hosts_keys_or_model_names_in_application_code() -> None:
    hits: list[str] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for pattern in _FORBIDDEN_LITERALS:
                    if pattern.search(node.value):
                        hits.append(f"{path.relative_to(SRC)}:{node.lineno} {pattern.pattern}")
    assert not hits, "\n".join(hits)
