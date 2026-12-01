"""type_resolver -- global overload resolution for parameterized queries.

Public API overview
-------------------
Types
    :class:`Scalar`, :class:`Array`, :class:`Var`, :func:`parse_type`

Expressions
    :class:`Placeholder`, :class:`TypedLiteral`, :class:`NullLiteral`,
    :class:`Call`, :func:`call`, :func:`literal`, :data:`NULL`

Conversion graph
    :class:`ConversionGraph`, :class:`ConversionEdge`, :class:`ConversionPath`

Signatures
    :class:`Signature`

Resolution
    :class:`TypeSystem`, :class:`TypeResolver`, :class:`ResolutionResult`,
    :class:`Resolution`, :class:`CallResolution`,
    :class:`ConversionInsertion`, :class:`ResolutionStatus`,
    :func:`resolve_expression`,
    :func:`greedy_resolve_by_subtrees`

Errors
    :class:`TypeResolverError`, :class:`GraphError`,
    :class:`SignatureDefinitionError`, :class:`QueryShapeError`,
    :class:`NoFeasibleSignatureError`, :class:`AmbiguousResolutionError`,
    :class:`GreedySharedParameterConflict`

Typical usage::

    from type_resolver import (
        TypeSystem, ConversionGraph, Signature, TypeResolver,
        Placeholder, Call, ResolutionStatus,
    )

    system = TypeSystem([Scalar("int"), Scalar("float")], array_depth=1)
    graph = ConversionGraph([("int", "float", 1)])
    sigs = [Signature.parse("f", ["T"], "T", sig_id="f-id")]
    result = TypeResolver(system, graph, sigs).resolve(Call("f", [Placeholder("p")]))
    print(result.status, result.best_cost, result.solutions)
"""

from .errors import (
    AmbiguousResolutionError,
    GreedySharedParameterConflict,
    GraphError,
    NoFeasibleSignatureError,
    QueryShapeError,
    SignatureDefinitionError,
    TypeResolverError,
)
from .expressions import (
    NULL,
    Call,
    Expr,
    NullLiteral,
    Placeholder,
    TypedLiteral,
    call,
    collect_placeholders,
    iter_call_occurrences,
    literal,
    walk,
)
from .graph import ConversionEdge, ConversionGraph, ConversionPath
from .resolver import (
    CallResolution,
    ConversionInsertion,
    Resolution,
    ResolutionResult,
    ResolutionStatus,
    TypeResolver,
    TypeSystem,
    greedy_resolve_by_subtrees,
    resolve_expression,
)
from .signatures import Signature
from .types import Array, Scalar, Type, Var, array_depth, parse_type, substitute, type_key, type_vars

__version__ = "1.0.0"

__all__ = [
    # types
    "Type",
    "Scalar",
    "Array",
    "Var",
    "parse_type",
    "substitute",
    "type_key",
    "type_vars",
    "array_depth",
    # expressions
    "Expr",
    "Placeholder",
    "TypedLiteral",
    "NullLiteral",
    "Call",
    "call",
    "literal",
    "NULL",
    "walk",
    "collect_placeholders",
    "iter_call_occurrences",
    # graph
    "ConversionGraph",
    "ConversionEdge",
    "ConversionPath",
    # signatures
    "Signature",
    # resolver
    "TypeSystem",
    "TypeResolver",
    "ResolutionResult",
    "Resolution",
    "CallResolution",
    "ConversionInsertion",
    "ResolutionStatus",
    "resolve_expression",
    "greedy_resolve_by_subtrees",
    # errors
    "TypeResolverError",
    "GraphError",
    "SignatureDefinitionError",
    "QueryShapeError",
    "NoFeasibleSignatureError",
    "AmbiguousResolutionError",
    "GreedySharedParameterConflict",
    "__version__",
]
