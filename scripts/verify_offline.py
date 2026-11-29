#!/usr/bin/env python3
"""Zero-dependency offline verification script for syntax, evals, hygiene, and pure-stdlib checks.

Runs cleanly on bare Python 3.11+ without third-party dependencies so both CI
and air-gapped developer machines can verify core repository integrity.
"""

from __future__ import annotations

import ast
import json
import py_compile
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Guard against accidental hardcoded secrets or non-public internal strings
_FORBIDDEN_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Google API Key literal", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Internal corp URL", re.compile(r"corp\.google\.com|googleplex\.com|/google/src/")),
]


def verify_python_syntax_and_docstrings() -> int:
    py_files = sorted(ROOT.rglob("*.py"))
    checked = 0
    for path in py_files:
        if ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        py_compile.compile(str(path), doraise=True)
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        # Ensure all public tool functions in trip_tools.py have comprehensive docstrings
        if path.name == "trip_tools.py":
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                    doc = ast.get_docstring(node) or ""
                    if node.name != "get_tool_json_schemas":
                        assert len(doc) >= 120, f"Tool '{node.name}' docstring is too short ({len(doc)} chars)"
                        assert "Args:" in doc and "Returns:" in doc, (
                            f"Tool '{node.name}' docstring must document Args and Returns"
                        )
        # Ensure no bare print() calls exist inside family_trip_planner package
        if "family_trip_planner" in path.parts:
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "print"
                ):
                    raise AssertionError(
                        f"Bare print() found in {path.relative_to(ROOT)}:{node.lineno}; use structured JSON logging."
                    )
        checked += 1
    return checked


def verify_json_eval_files() -> int:
    eval_files = [
        ROOT / "evals" / "eval_config.json",
        ROOT / "evals" / "family_trip_golden.evalset.json",
        ROOT / "evals" / "golden_dataset.json",
    ]
    for path in eval_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict), f"{path.name} must be a JSON object"
    return len(eval_files)


def verify_terraform_files() -> int:
    tf_files = sorted((ROOT / "infra" / "terraform").glob("*.tf"))
    assert len(tf_files) >= 6, "Expected modular Terraform files in infra/terraform/"
    for path in tf_files:
        text = path.read_text(encoding="utf-8")
        assert text.count("{") == text.count("}"), f"Unbalanced braces in {path.name}"
    return len(tf_files)


def verify_public_repo_hygiene() -> int:
    scanned = 0
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or ".git" in path.parts or "__pycache__" in path.parts:
            continue
        if path.name == "verify_offline.py":
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for label, pattern in _FORBIDDEN_SECRET_PATTERNS:
            if pattern.search(content):
                raise AssertionError(f"Hygiene violation ({label}) in {path.relative_to(ROOT)}")
        scanned += 1
    return scanned


def main() -> int:
    py_count = verify_python_syntax_and_docstrings()
    eval_count = verify_json_eval_files()
    tf_count = verify_terraform_files()
    scanned = verify_public_repo_hygiene()
    sys.stdout.write(
        f"OFFLINE VERIFICATION PASSED: "
        f"{py_count} Python files compiled & checked (zero bare print()), "
        f"{eval_count} JSON eval files valid, "
        f"{tf_count} Terraform files balanced, "
        f"{scanned} files passed public-repo secret/hygiene scan.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
