"""Render an AST back to source text after renaming.

The printer parenthesizes generously so that the sanitized text parses back
to exactly the same tree shape.  A node gets parentheses whenever its own
precedence is lower than the position it appears in.

Precedence (low to high): let/fun < add < call/primary.
"""

from __future__ import annotations

from typing import Dict, Optional

from . import ast


def escape_string(raw: str) -> str:
    out = ['"']
    for ch in raw:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


class Printer:
    def __init__(
        self,
        binding_name: Dict[int, str],
        string_placeholder: Dict[int, str],
    ) -> None:
        # binding id -> replacement identifier (restricted bindings only)
        self.binding_name = binding_name
        # id() of String node -> replacement raw string
        self.string_placeholder = string_placeholder

    def render(self, node: ast.Node) -> str:
        return self._render(node, context=0)

    # context: 0 = top/body position, 1 = operand of '+', 2 = call argument
    def _render(self, node: ast.Node, context: int) -> str:
        if isinstance(node, ast.Number):
            return node.value

        if isinstance(node, ast.String):
            replacement = self.string_placeholder.get(id(node))
            raw = replacement if replacement is not None else node.raw
            return escape_string(raw)

        if isinstance(node, ast.Variable):
            if node.binding is not None and node.binding in self.binding_name:
                return self.binding_name[node.binding]
            return node.name

        if isinstance(node, ast.Let):
            text = (
                f"let {self._binding_ident(node.binding_id, node.name)} = "
                f"{self._render(node.rhs, 0)} in {self._render(node.body, 0)}"
            )
            return f"({text})" if context > 0 else text

        if isinstance(node, ast.Fun):
            text = (
                f"fun {self._binding_ident(node.binding_id, node.param)} -> "
                f"{self._render(node.body, 0)}"
            )
            return f"({text})" if context > 0 else text

        if isinstance(node, ast.Call):
            callee = self._render(node.callee, 2)
            arg = self._render(node.arg, 2)
            text = f"{callee}({arg})"
            return f"({text})" if context > 1 else text

        if isinstance(node, ast.Add):
            text = (
                f"{self._render(node.left, 1)} + "
                f"{self._render(node.right, 1)}"
            )
            return f"({text})" if context > 0 else text

        raise ValueError(f"unknown node {type(node)!r}")  # pragma: no cover

    def _binding_ident(self, bid: Optional[int], original: str) -> str:
        assert bid is not None
        return self.binding_name.get(bid, original)
