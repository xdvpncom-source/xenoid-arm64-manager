"""Patch only terminal handoff admission in the reviewed live controller."""
import ast
import hashlib
from pathlib import Path
import textwrap

CONTROLLER = "93546bba1c6eb513d543de0955f25640a27560df3937343b1417988990c9cac1"
BEFORE_METHOD = "d42e0777a5d3f7f7da6eb0d42da4b0a1cb40b775ba35e0b0ac9d3470bd5af76c"
METHOD = "_terminal_successor_handoff"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def method(tree):
    matches = [node for node in ast.walk(tree)
               if isinstance(node, ast.FunctionDef) and node.name == METHOD]
    if len(matches) != 1:
        raise RuntimeError("handoff_method_ambiguous")
    return matches[0]


def render(raw, replacement=None):
    if sha(raw) != CONTROLLER:
        raise RuntimeError("unsupported_controller")
    old_tree = ast.parse(raw)
    old = method(old_tree)
    lines = raw.splitlines(keepends=True)
    before = b"".join(lines[old.lineno - 1:old.end_lineno])
    if sha(before) != BEFORE_METHOD:
        raise RuntimeError("handoff_method_changed")
    if replacement is None:
        replacement = Path(__file__).with_name("controller.py").read_bytes()
    tree = ast.parse(replacement)
    updated = method(tree)
    if (len(tree.body) != 2 or not isinstance(tree.body[0], ast.Expr)
            or not isinstance(tree.body[0].value, ast.Constant)
            or not isinstance(tree.body[0].value.value, str)
            or tree.body[1] is not updated
            or ast.dump(updated.args) != ast.dump(old.args)
            or updated.decorator_list):
        raise RuntimeError("invalid_handoff_replacement")
    replacement_lines = replacement.decode().splitlines(keepends=True)
    body = "".join(replacement_lines[updated.lineno - 1:updated.end_lineno])
    after = textwrap.indent(body, " " * old.col_offset).encode()
    candidate = b"".join(lines[:old.lineno - 1]) + after + b"".join(lines[old.end_lineno:])
    compile(candidate, "device_scripts.py", "exec")
    after_tree = ast.parse(candidate)
    after_method = method(after_tree)
    after_method.body = old.body
    if ast.dump(after_tree, include_attributes=False) != ast.dump(old_tree, include_attributes=False):
        raise RuntimeError("unrelated_controller_change")
    if candidate.replace(after, before, 1) != raw:
        raise RuntimeError("handoff_inverse_failed")
    return candidate
