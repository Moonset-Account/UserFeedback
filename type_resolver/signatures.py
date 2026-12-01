"""Function signatures with one repeatable type variable.

A signature describes an overload of a named function, e.g.::

    Signature.parse("array_contains", ["T[]", "T"], "bool", var="T",
                    sig_id="contains-array")

Here ``T`` occurs inside the array constructor (``T[]``) and outside it
(the scalar parameter); resolution must instantiate the *same* concrete type
for every occurrence.  Concrete signatures without variables
(``combine(int, float) -> text``) are supported as well.
"""

from __future__ import annotations

from dataclasses import dataclass

from .types import Type, parse_type, type_vars


@dataclass(frozen=True)
class Signature:
    """One overloaded function signature.

    ``sig_id`` is an optional stable identifier used in reports and in the
    ambiguity fingerprint; two signatures that differ only in ``sig_id`` are
    treated as distinct overloads.
    """

    name: str
    params: tuple[Type, ...]
    returns: Type
    sig_id: str | int | None = None

    def __post_init__(self) -> None:
        if isinstance(self.params, list):
            object.__setattr__(self, "params", tuple(self.params))

    @classmethod
    def parse(
        cls,
        name: str,
        params: list[str] | tuple[str, ...],
        returns: str,
        *,
        var: str | None = "T",
        sig_id: str | int | None = None,
    ) -> "Signature":
        """Build a signature from compact type strings.

        ``var`` names the single repeatable type variable (default ``"T"``);
        pass ``var=None`` for a fully concrete signature.
        """
        variables = {var} if var else frozenset()
        return cls(
            name=name,
            params=tuple(parse_type(p, variables) for p in params),
            returns=parse_type(returns, variables),
            sig_id=sig_id,
        )

    @property
    def variables(self) -> tuple[str, ...]:
        """Distinct variable names, in first-occurrence order."""
        seen: list[str] = []
        for t in (*self.params, self.returns):
            for name in type_vars(t):
                if name not in seen:
                    seen.append(name)
        return tuple(seen)

    def canonical(self) -> str:
        """Structural rendering without the optional ``sig_id``."""
        params = ", ".join(str(p) for p in self.params)
        return f"{self.name}({params}) -> {self.returns}"

    def identity_tag(self) -> str:
        """Stable tag used when comparing selected signatures."""
        return f"id={self.sig_id!r}" if self.sig_id is not None else f"sig={self.canonical()!r}"

    def __str__(self) -> str:
        base = self.canonical()
        return f"[{self.sig_id}] {base}" if self.sig_id is not None else base
