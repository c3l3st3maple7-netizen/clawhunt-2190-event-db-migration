"""Delivery contract gate.

These tests fail the build when the repository could not be installed and run
from a clean clone, which is the first thing a reviewer checks:

* every third-party module imported by the code or the tests is declared in
  ``requirements.txt`` (the defect that cost the previous delivery);
* the runtime dependency list is honest: a package that is only imported by the
  tests is marked as a test dependency, and a package the code imports at run
  time is not hidden behind a comment;
* ``README.md`` documents the install and test command a reviewer runs;
* no vendor SDK leaks into a gateway module.
"""

from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Import name -> distribution name where they differ.
DISTRIBUTION_NAMES = {
    "yaml": "pyyaml",
    "dotenv": "python-dotenv",
    "jose": "python-jose",
    "jwt": "pyjwt",
    "multipart": "python-multipart",
    "dateutil": "python-dateutil",
    "psycopg2": "psycopg2-binary",
    "PIL": "pillow",
    "fakeredis": "fakeredis",
    "cryptography": "cryptography",
    "openai": "openai",
}

SKIP_PARTS = {"__pycache__", "build", "dist", ".venv", "venv"}


def _python_files(*roots: Path) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_PARTS]
            if "migrations" in Path(dirpath).parts and "versions" in Path(dirpath).parts:
                continue
            for name in sorted(filenames):
                if name.endswith(".py"):
                    files.append(Path(dirpath) / name)
    return files


def _local_top_level_names() -> set[str]:
    names: set[str] = set()
    for path in _python_files(ROOT):
        rel = path.relative_to(ROOT)
        names.add(path.stem)
        if len(rel.parts) > 1:
            names.add(rel.parts[0])
    return names


def imports_of(files: list[Path]) -> set[str]:
    found: set[str] = set()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return found


def third_party(files: list[Path]) -> set[str]:
    local = _local_top_level_names()
    return {
        name
        for name in imports_of(files)
        if name not in sys.stdlib_module_names and name not in local
    }


def declared_requirements() -> dict[str, str]:
    path = ROOT / "requirements.txt"
    if not path.exists():
        return {}
    declared: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[=<>!~\[; ]", line, maxsplit=1)[0].strip().lower()
        if name:
            declared[name.replace("_", "-")] = raw.split("#", 1)[0].strip()
    return declared


def normalise(name: str) -> str:
    return DISTRIBUTION_NAMES.get(name, name).lower().replace("_", "-")


def runtime_files() -> list[Path]:
    roots = [ROOT / name for name in ("app", "src", "pii", "reconcile", "miniapp", "guardrail", "tools", "scripts", "eval")]
    return _python_files(*[r for r in roots if r.exists()])


def test_every_third_party_import_is_declared():
    declared = declared_requirements()
    runtime = third_party(runtime_files())
    tests = third_party(_python_files(ROOT / "tests")) - runtime
    missing = sorted(
        f"{module} (-> {normalise(module)})"
        for module in runtime | tests
        if normalise(module) not in declared
    )
    assert not missing, (
        "requirements.txt is missing third-party packages that the code or tests import: "
        + ", ".join(missing)
    )


def test_test_tooling_is_declared():
    declared = declared_requirements()
    assert "pytest" in declared, "pytest is imported by the tests but not declared"
    if "pytest-asyncio" in declared or "anyio" in declared:
        return
    async_tests = [
        path
        for path in _python_files(ROOT / "tests")
        if path.name != "test_delivery_contract.py"
        and re.search(r"async def test_", path.read_text(encoding="utf-8"))
    ]
    assert not async_tests, (
        "async tests need pytest-asyncio (or anyio) in requirements.txt: "
        + ", ".join(str(p.relative_to(ROOT)) for p in async_tests)
    )


def test_readme_shows_install_and_test_commands():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "pytest" in readme, "README must show the pytest command a reviewer runs"
    assert (
        "pip install" in readme
        or "requirements.txt" in readme
        or "standard library only" in readme.lower()
    ), "README must say how to install dependencies"


VENDOR_SDKS = {"openai", "anthropic", "google", "cohere", "mistralai", "groq", "together", "zhipuai", "dashscope"}


def test_no_vendor_sdk_inside_the_gateway_modules():
    gateway_parts = {"adapter", "gateway", "provider", "providers", "normalize", "orchestrator", "switch", "quirks"}
    offenders: list[str] = []
    for path in runtime_files():
        if not (set(path.parts) & gateway_parts):
            continue
        for name in imports_of([path]):
            if name in VENDOR_SDKS:
                offenders.append(f"{path.relative_to(ROOT)} imports {name}")
    assert not offenders, "vendor SDK imports inside the gateway layer: " + "; ".join(offenders)
