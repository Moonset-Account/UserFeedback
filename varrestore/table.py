"""Location table: variable specs plus half-open / inline-instance selection."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Iterable

from .errors import AmbiguousLocationError, LocationNotFoundError
from .model import (
    InlinePath,
    LocationEntry,
    VariableSpec,
    normalize_inline_path,
)
from .bitutils import as_int


class LocationTable:
    """Collection of :class:`VariableSpec` objects.

    Selection key for a query is ``(variable_name, pc, inline_path)``:

    * the variable name must match a spec (several specs may share a name when
      they belong to different inline layers);
    * the entry's half-open range must contain ``pc``
      (``range.start <= pc < range.end``);
    * the entry's inline instance path must equal the query path exactly.
    """

    def __init__(self, variables: Iterable[VariableSpec] | Mapping[str, VariableSpec] | None = None) -> None:
        self._specs: list[VariableSpec] = []
        if variables is None:
            return
        if isinstance(variables, Mapping):
            self._specs.extend(variables.values())
        else:
            self._specs.extend(variables)

    # -- construction -----------------------------------------------------
    def add(self, spec: VariableSpec) -> "LocationTable":
        self._specs.append(spec)
        return self

    @property
    def specs(self) -> tuple[VariableSpec, ...]:
        return tuple(self._specs)

    def names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(spec.name for spec in self._specs))

    def specs_named(self, name: str) -> tuple[VariableSpec, ...]:
        return tuple(spec for spec in self._specs if spec.name == name)

    # -- selection --------------------------------------------------------
    @staticmethod
    def normalize_pc(pc: int | str) -> int:
        return as_int(pc, name="pc")

    def matches(
        self,
        name: str,
        pc: int | str,
        inline_path: Sequence[Any] | str | None = None,
    ) -> list[tuple[VariableSpec, LocationEntry]]:
        """Return all ``(spec, entry)`` pairs matching the key (usually 1)."""
        pc_int = self.normalize_pc(pc)
        path = normalize_inline_path(inline_path)
        found: list[tuple[VariableSpec, LocationEntry]] = []
        for spec in self._specs:
            if spec.name != name:
                continue
            for entry in spec.entries:
                if entry.matches(pc_int, path):
                    found.append((spec, entry))
        return found

    def select(
        self,
        name: str,
        pc: int | str,
        inline_path: Sequence[Any] | str | None = None,
    ) -> tuple[VariableSpec, LocationEntry]:
        """Select the unique matching ``(spec, entry)``.

        Raises :class:`LocationNotFoundError` when nothing matches and
        :class:`AmbiguousLocationError` when the table is malformed (overlapping
        entries for the same key).
        """
        pc_int = self.normalize_pc(pc)
        path = normalize_inline_path(inline_path)
        matches = self.matches(name, pc_int, path)
        if not matches:
            raise LocationNotFoundError(
                name, pc_int, path, available=list(self.names())
            )
        if len(matches) > 1:
            raise AmbiguousLocationError(name, pc_int, path, matches)
        return matches[0]

    def __len__(self) -> int:
        return len(self._specs)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"LocationTable({len(self._specs)} variable specs, names={self.names()!r})"
