"""Scaffold and strict acyclic import-boundary tests for agent_doc_transforms."""

import ast
from pathlib import Path

import agent_doc_transforms

PKG_ROOT = Path(agent_doc_transforms.__file__).resolve().parent


def _collect_internal_imports(py_file: Path) -> set[str]:
    """Return all ``agent_doc_transforms.*`` module prefixes imported by py_file."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("agent_doc_transforms"):
                    found.add(alias.name)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("agent_doc_transforms")
        ):
            found.add(node.module)
    return found


def test_package_importable_and_py_typed_marker_present() -> None:
    assert agent_doc_transforms.__version__ == "0.1.0"
    assert (PKG_ROOT / "py.typed").is_file()


def test_strict_vertical_slice_import_boundaries() -> None:
    """Enforce ADR-0008: ir/ imports nothing; formats/<x>/ imports only ir/ and self."""
    for py_file in sorted(PKG_ROOT.rglob("*.py")):
        rel = py_file.relative_to(PKG_ROOT)
        imports = _collect_internal_imports(py_file)
        if rel.parts[0] == "ir":
            forbidden = {
                mod
                for mod in imports
                if not (
                    mod == "agent_doc_transforms.ir"
                    or mod.startswith("agent_doc_transforms.ir.")
                )
            }
            assert not forbidden, f"{rel} violated pure ir/ boundary: {forbidden}"
        elif rel.parts[0] == "formats" and len(rel.parts) >= 3:
            fmt_name = rel.parts[1]
            allowed_prefixes = (
                "agent_doc_transforms.ir",
                f"agent_doc_transforms.formats.{fmt_name}",
            )
            forbidden = {
                mod
                for mod in imports
                if not any(
                    mod == p or mod.startswith(f"{p}.") for p in allowed_prefixes
                )
            }
            assert not forbidden, (
                f"{rel} violated formats/{fmt_name}/ boundary: {forbidden}"
            )
