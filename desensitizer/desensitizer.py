"""Public entry point: sanitize restricted names and literals.

Pipeline:
    source -> lexer -> parser -> scope resolver
           -> name interference graph -> exact minimum coloring
           -> collision-free placeholder names -> rewrite -> re-parse
           -> binding/structure/shadow/leak verification

Restricted *names*: every binding (let/fun parameter) carrying that name is
secret.  Bindings of the same name never coexist (the inner one shadows the
outer), so they form one equivalence class and always get the same
placeholder.  Two different names share a placeholder exactly when their
scopes never overlap.

Restricted *literals*: string literals whose un-escaped content is listed are
replaced by quoted placeholder strings.  Each distinct secret literal gets
its own placeholder.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from . import ast
from .coloring import chromatic_number
from .lexer import tokenize
from .parser import parse_tokens
from .printer import Printer
from .resolver import Resolver, resolve


class DesensitizeError(ValueError):
    """Raised for bad input, unresolvable restricted names or failed checks."""


@dataclass
class DesensitizationResult:
    text: str                                  # sanitized, re-parseable text
    name_placeholders: Dict[str, str]          # restricted name -> placeholder
    literal_placeholders: Dict[str, str]       # secret literal -> placeholder
    min_name_placeholders: int                 # chromatic number (names)
    min_total_placeholders: int                # names + distinct literals
    binding_placeholders: Dict[int, str]       # binding id -> placeholder
    interference_edges: List[Tuple[str, str]]
    coloring: Dict[str, int]                   # restricted name -> color id
    free_variables: List[str]
    verify_report: Dict[str, object] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Planning helpers
# ---------------------------------------------------------------------------

def _collect_identifiers(source: str) -> Set[str]:
    return {
        t.text for t in tokenize(source)
        if t.kind in ("IDENT", "LET", "IN", "FUN")
    }


def _choose_placeholders(
    used: Set[str], count: int, base: str = "PLACEHOLDER"
) -> List[str]:
    """Pick ``count`` collision-free placeholder identifiers."""
    chosen: List[str] = []
    k = 1
    while len(chosen) < count:
        candidate = base if k == 1 else f"{base}_{k}"
        if candidate not in used:
            used.add(candidate)
            chosen.append(candidate)
        k += 1
    return chosen


def _build_name_graph(
    resolver: Resolver, restricted_names: Set[str]
) -> Tuple[List[str], List[Tuple[str, str]]]:
    nodes = sorted(
        {
            b.name
            for b in resolver.bindings.values()
            if b.name in restricted_names
        }
    )
    node_set = set(nodes)
    edges: Set[Tuple[str, str]] = set()
    for edge in resolver.edges:
        a, b = tuple(edge)
        na = resolver.bindings[a].name
        nb = resolver.bindings[b].name
        if na in node_set and nb in node_set and na != nb:
            edges.add(tuple(sorted((na, nb))))
    return nodes, sorted(edges)


def _build_plan(
    source: str,
    restricted_names: Sequence[str],
    restricted_literals: Sequence[str],
) -> Tuple[ast.Node, Resolver, DesensitizationResult, Dict[int, str],
           Dict[int, str], Set[str], Set[str]]:
    restricted_name_set = set(restricted_names)
    restricted_literal_set = set(restricted_literals)
    duplicate_literals = len(restricted_literal_set) != len(restricted_literals)
    if duplicate_literals:
        raise DesensitizeError("restricted_literals contains duplicates")
    duplicate_names = len(restricted_name_set) != len(restricted_names)
    if duplicate_names:
        raise DesensitizeError("restricted_names contains duplicates")

    tokens = tokenize(source)
    tree = parse_tokens(tokens)
    resolver = resolve(tree)

    # A restricted name used as a free variable has no definition to rename;
    # the requirement states restricted names are *definitions*, so reject.
    free_names = sorted({name for _, name in resolver.free})
    leaked_free = sorted(restricted_name_set & set(free_names))
    if leaked_free:
        raise DesensitizeError(
            f"restricted name(s) used without an enclosing definition: "
            f"{', '.join(leaked_free)}"
        )

    nodes, edges = _build_name_graph(resolver, restricted_name_set)
    k, coloring = chromatic_number(nodes, edges)

    used_idents = _collect_identifiers(source)
    # Reserve all color placeholders up-front so literal placeholders and
    # name placeholders cannot collide with each other either.
    name_pool = _choose_placeholders(used_idents, max(k, 1))
    name_placeholders = {
        name: name_pool[coloring[name]] for name in nodes
    }

    # Map every restricted binding id to its placeholder.
    binding_placeholders: Dict[int, str] = {}
    for bid, binding in resolver.bindings.items():
        if binding.name in restricted_name_set:
            binding_placeholders[bid] = name_placeholders[binding.name]

    # Restricted string literals -> distinct quoted placeholders.
    seen_literals: Dict[str, str] = {}
    literal_placeholders: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.String) and node.raw in restricted_literal_set:
            secret = node.raw
            if secret not in seen_literals:
                ident = _choose_placeholders(used_idents, 1,
                                             base="SECRET_LITERAL")[0]
                seen_literals[secret] = ident
                literal_placeholders[secret] = ident
    string_placeholder: Dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.String) and node.raw in seen_literals:
            string_placeholder[id(node)] = seen_literals[node.raw]

    free_vars = sorted({name for _, name in resolver.free})
    result = DesensitizationResult(
        text="",
        name_placeholders=name_placeholders,
        literal_placeholders=dict(literal_placeholders),
        min_name_placeholders=k,
        min_total_placeholders=k + len(literal_placeholders),
        binding_placeholders=binding_placeholders,
        interference_edges=edges,
        coloring=coloring,
        free_variables=free_vars,
    )
    return (tree, resolver, result, binding_placeholders,
            string_placeholder, restricted_name_set, restricted_literal_set)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def _structural_check(
    a: ast.Node,
    b: ast.Node,
    resolver_a: Resolver,
    resolver_b: Resolver,
    restricted_name_set: Set[str],
    binding_map: Dict[int, int],
    path: Tuple = (),
) -> None:
    if type(a) is not type(b):
        raise DesensitizeError(
            f"structure mismatch at {path}: {type(a).__name__} vs "
            f"{type(b).__name__}"
        )
    if len(a.children) != len(b.children):
        raise DesensitizeError(f"child count mismatch at {path}")

    if isinstance(a, ast.Number):
        if a.value != b.value:
            raise DesensitizeError(f"number changed at {path}")
        return
    if isinstance(a, ast.String):
        return  # content equality is covered by the binding/leak checks
    if isinstance(a, ast.Variable):
        if a.binding is None and b.binding is None:
            if a.name != b.name:
                raise DesensitizeError(
                    f"free variable renamed at {path}: {a.name!r} -> {b.name!r}"
                )
            return
        if a.binding is None or b.binding is None:
            raise DesensitizeError(f"binding/free status changed at {path}")
        if binding_map[a.binding] != b.binding:
            raise DesensitizeError(
                f"variable at {path} rebound to a different definition"
            )
        return
    if isinstance(a, ast.Let):
        if a.binding_id is None or b.binding_id is None:
            raise DesensitizeError("missing let binding id")
        if binding_map[a.binding_id] != b.binding_id:
            raise DesensitizeError(f"let binding mismatch at {path}")
        original_name = resolver_a.bindings[a.binding_id].name
        if original_name in restricted_name_set:
            if b.name == original_name:
                raise DesensitizeError(
                    f"restricted name {original_name!r} survived at {path}"
                )
        elif b.name != original_name:
            raise DesensitizeError(
                f"public definition renamed at {path}: "
                f"{original_name!r} -> {b.name!r}"
            )
    elif isinstance(a, ast.Fun):
        if a.binding_id is None or b.binding_id is None:
            raise DesensitizeError("missing fun binding id")
        if binding_map[a.binding_id] != b.binding_id:
            raise DesensitizeError(f"fun binding mismatch at {path}")
        original_name = resolver_a.bindings[a.binding_id].name
        if original_name in restricted_name_set:
            if b.param == original_name:
                raise DesensitizeError(
                    f"restricted name {original_name!r} survived at {path}"
                )
        elif b.param != original_name:
            raise DesensitizeError(
                f"public parameter renamed at {path}: "
                f"{original_name!r} -> {b.param!r}"
            )

    for idx, (ca, cb) in enumerate(zip(a.children, b.children)):
        _structural_check(
            ca, cb, resolver_a, resolver_b, restricted_name_set,
            binding_map, path + (idx,),
        )


def _verify(
    source: str,
    sanitized: str,
    tree: ast.Node,
    resolver: Resolver,
    plan: DesensitizationResult,
    restricted_name_set: Set[str],
    restricted_literal_set: Set[str],
    string_placeholder: Dict[int, str],
) -> Dict[str, object]:
    # 1. Re-parse the generated text and re-resolve its bindings.
    reparsed = parse_tokens(tokenize(sanitized))
    resolver_b = resolve(reparsed)

    # 2. Definition-site correspondence, keyed by structural path.
    sites_a = {b.path: b for b in resolver.bindings.values()}
    sites_b = {b.path: b for b in resolver_b.bindings.values()}
    if set(sites_a) != set(sites_b):
        raise DesensitizeError("definition sites differ after re-parse")
    binding_map: Dict[int, int] = {}
    for path, ba in sites_a.items():
        binding_map[ba.bid] = sites_b[path].bid

    # 3. Shape, binding, public-name and residual-secret checks.
    _structural_check(
        tree, reparsed, resolver, resolver_b,
        restricted_name_set, binding_map,
    )

    # 4. Shadowing structure must be preserved one-to-one.
    shadows_a = {
        tuple(sorted((binding_map[outer], binding_map[inner])))
        for inner, outer in resolver.shadow_pairs
    }
    shadows_b = {
        tuple(sorted(pair)) for pair in resolver_b.shadow_pairs
    }
    if shadows_a != shadows_b:
        raise DesensitizeError("shadowing structure changed")

    # 5. Same original name -> same placeholder at every definition site.
    name_to_replacement: Dict[str, str] = {}
    for bid, binding in resolver.bindings.items():
        if binding.name not in restricted_name_set:
            continue
        replacement = resolver_b.bindings[binding_map[bid]].name
        previous = name_to_replacement.setdefault(binding.name, replacement)
        if previous != replacement:
            raise DesensitizeError(
                f"bindings of {binding.name!r} received different placeholders"
            )

    # 6. All public references keep their original identifier.
    for ref in resolver.refs:
        if ref.binding is None:
            continue  # free variable, checked structurally
        original = resolver.bindings[ref.binding].name
        if original in restricted_name_set:
            continue
        new_path = _path_of(tree, ref.node)
        if new_path is None:  # pragma: no cover - defensive
            raise DesensitizeError("reference node not found in tree")
        new_node = _node_at_path(reparsed, new_path)
        if not isinstance(new_node, ast.Variable) or new_node.name != original:
            raise DesensitizeError(
                f"public reference to {original!r} was altered"
            )

    # 7. Leak checks on the *generated text*.  Names are compared against
    # identifier tokens (so a name inside an unrelated string is not a
    # binding leak); string literals are compared token-by-token against
    # their un-escaped content, which is exact and avoids false positives
    # when a secret happens to be a substring of a public string.
    out_tokens = tokenize(sanitized)
    idents = {t.text for t in out_tokens if t.kind == "IDENT"}
    for secret in restricted_name_set:
        if secret in idents:
            raise DesensitizeError(
                f"restricted name {secret!r} leaked into output"
            )
    string_raws = {t.raw for t in out_tokens if t.kind == "STRING"}
    for secret in restricted_literal_set:
        if secret in string_raws:
            raise DesensitizeError(
                "restricted literal leaked into output"
            )

    # 8. Every promised literal replacement actually happened.
    replaced_literals = {
        node.raw for node in ast.walk(tree)
        if isinstance(node, ast.String) and id(node) in string_placeholder
    }
    unused_literals = sorted(restricted_literal_set - replaced_literals)
    restricted_names_present = {
        b.name for b in resolver.bindings.values()
        if b.name in restricted_name_set
    }
    unused_names = sorted(restricted_name_set - restricted_names_present)

    return {
        "reparsed_ok": True,
        "bindings": len(resolver.bindings),
        "references": len([r for r in resolver.refs if r.binding is not None]),
        "free_variables": plan.free_variables,
        "shadow_pairs": len(resolver.shadow_pairs),
        "restricted_names_unused": unused_names,
        "restricted_literals_unused": unused_literals,
        "name_placeholder_count": plan.min_name_placeholders,
        "literal_placeholder_count": len(plan.literal_placeholders),
    }


def _path_of(root: ast.Node, target: ast.Node) -> Tuple:
    """Structural child-index path from root to target (identity based)."""
    if root is target:
        return ()
    for idx, child in enumerate(root.children):
        sub = _path_of(child, target)
        if sub is not None:
            return (idx,) + sub
    return None


def _node_at_path(root: ast.Node, path: Tuple) -> ast.Node:
    node = root
    for idx in path:
        node = node.children[idx]
    return node


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def desensitize(
    source: str,
    restricted_names: Optional[Sequence[str]] = None,
    restricted_literals: Optional[Sequence[str]] = None,
) -> DesensitizationResult:
    """Sanitize ``source`` and return a fully verified result.

    Raises :class:`DesensitizeError` if the input cannot be parsed, a
    restricted name is an undefined free variable, or any verification
    check fails.
    """
    restricted_names = list(restricted_names or [])
    restricted_literals = list(restricted_literals or [])

    (tree, resolver, plan, binding_placeholders,
     string_placeholder, name_set, literal_set) = _build_plan(
        source, restricted_names, restricted_literals
    )

    printer = Printer(binding_placeholders, string_placeholder)
    sanitized = printer.render(tree)

    plan.text = sanitized
    plan.verify_report = _verify(
        source, sanitized, tree, resolver, plan,
        name_set, literal_set, string_placeholder,
    )
    return plan


def verify_output(
    source: str,
    sanitized: str,
    restricted_names: Optional[Sequence[str]] = None,
    restricted_literals: Optional[Sequence[str]] = None,
) -> Dict[str, object]:
    """Re-parse ``sanitized`` and verify it against ``source``.

    Useful for checking externally stored/tampered output.  Raises
    :class:`DesensitizeError` on any discrepancy.
    """
    restricted_names = list(restricted_names or [])
    restricted_literals = list(restricted_literals or [])
    (tree, resolver, plan, _bp, string_placeholder,
     name_set, literal_set) = _build_plan(
        source, restricted_names, restricted_literals
    )
    return _verify(
        source, sanitized, tree, resolver, plan,
        name_set, literal_set, string_placeholder,
    )
