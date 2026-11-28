"""Static call descriptions.

Three kinds of calls are distinguished, and they account for stack space
differently:

``normal``
    A regular call.  It pushes a new frame onto the task's running stack.  The
    *depth bound* is the maximum number of live frames a task may have;
    pushing one more than the bound is a frame-depth overflow.

``tail``
    A tail call.  It *replaces* the current top frame instead of pushing a new
    one, so depth and occupied bytes follow the callee's frame size while the
    frame is still the same slot.  The replacement frame owes its eventual
    return to the caller of the frame it overwrote; when it returns it pops
    exactly one frame -- the original call's frame is released once, never
    twice.

``callback``
    A callback with named branches (``branch0``, ``branch1``, ...).  Entering a
    branch behaves like a normal call, but at most one branch of a given
    callback may be live at any instant.  Selecting a second branch while the
    first is still live is a branch conflict.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, Mapping, Sequence, Tuple, Union

from .errors import InvalidDescriptionError

NORMAL = "normal"
TAIL = "tail"
CALLBACK = "callback"
KINDS = (NORMAL, TAIL, CALLBACK)

BRANCH_SEP = "#"


@dataclass(frozen=True)
class CallSpec:
    """A declared call site.

    Attributes:
        name: unique call-site name.
        kind: ``"normal"``, ``"tail"`` or ``"callback"``.
        frame_size: bytes the frame occupies while it is live.
        branches: branch names, required for callbacks and forbidden otherwise.
    """

    name: str
    kind: str
    frame_size: int
    branches: Tuple[str, ...] = ()

    def branch(self, branch_name: str) -> "CallSite":
        """Resolve one branch into a standalone call site."""
        if self.kind != CALLBACK:
            raise InvalidDescriptionError(
                f"{self.name!r} is a {self.kind} call, not a callback; "
                f"it has no branch {branch_name!r}"
            )
        if branch_name not in self.branches:
            raise InvalidDescriptionError(
                f"callback {self.name!r} has no branch {branch_name!r}; "
                f"declared branches: {', '.join(self.branches)}"
            )
        return CallSite(f"{self.name}{BRANCH_SEP}{branch_name}", NORMAL, self.frame_size)


@dataclass(frozen=True)
class CallSite:
    """A concrete callable that can be pushed onto a stack.

    For a callback the site carries its ``branches`` so callers can resolve a
    branch directly with :meth:`branch`.
    """

    name: str
    kind: str
    frame_size: int
    branches: Tuple[str, ...] = ()

    def branch(self, branch_name: str) -> "CallSite":
        """Resolve one branch of this callback into a concrete call site."""
        if self.kind != CALLBACK:
            raise InvalidDescriptionError(
                f"{self.name!r} is a {self.kind} call, not a callback; "
                f"it has no branch {branch_name!r}"
            )
        if branch_name not in self.branches:
            raise InvalidDescriptionError(
                f"callback {self.name!r} has no branch {branch_name!r}; "
                f"declared branches: {', '.join(self.branches)}"
            )
        return CallSite(
            f"{self.name}{BRANCH_SEP}{branch_name}", NORMAL, self.frame_size
        )


CALLBACK_SCOPES = ("exclusive", "strict")


@dataclass(frozen=True)
class Description:
    """A validated program: call sites plus the per-task depth bound.

    ``callback_scope`` controls how the "only one branch at a time" rule of a
    callback is checked inside one task:

    ``"exclusive"`` (default)
        Two *different* branches of the same callback may never be live at the
        same instant.  Re-entering the same branch recursively is ordinary
        normal recursion and is allowed (still bounded by ``max_depth``).

    ``"strict"``
        Even re-entering the same branch is a conflict: exactly one live frame
        of the callback group at most.
    """

    calls: Mapping[str, CallSpec]
    max_depth: int = 8
    callback_scope: str = "exclusive"

    def __post_init__(self) -> None:
        if isinstance(self.max_depth, bool) or not isinstance(self.max_depth, int):
            raise InvalidDescriptionError("max_depth must be an integer")
        if self.max_depth < 1:
            raise InvalidDescriptionError("max_depth must be >= 1")
        if self.callback_scope not in CALLBACK_SCOPES:
            raise InvalidDescriptionError(
                f"callback_scope must be one of {', '.join(CALLBACK_SCOPES)}, "
                f"got {self.callback_scope!r}"
            )
        if not isinstance(self.calls, Mapping) or not self.calls:
            raise InvalidDescriptionError("a description needs at least one call site")

        sites: Dict[str, CallSite] = {}
        for key in sorted(self.calls):
            spec = self.calls[key]
            if not isinstance(spec, CallSpec):
                raise InvalidDescriptionError(
                    f"call site {key!r} is not a CallSpec"
                )
            if not isinstance(spec.name, str) or not spec.name:
                raise InvalidDescriptionError("every call site needs a non-empty name")
            if spec.name != key:
                raise InvalidDescriptionError(
                    f"call site registered as {key!r} carries name {spec.name!r}"
                )
            if spec.kind not in KINDS:
                raise InvalidDescriptionError(
                    f"{spec.name!r} has unknown kind {spec.kind!r}; expected one of "
                    f"{', '.join(KINDS)}"
                )
            if isinstance(spec.frame_size, bool) or not isinstance(spec.frame_size, int):
                raise InvalidDescriptionError(f"{spec.name!r}: frame_size must be an integer")
            if spec.frame_size <= 0:
                raise InvalidDescriptionError(f"{spec.name!r}: frame_size must be positive")
            if BRANCH_SEP in spec.name:
                raise InvalidDescriptionError(
                    f"{spec.name!r} must not contain the reserved separator "
                    f"{BRANCH_SEP!r}"
                )

            branches = tuple(spec.branches)
            if spec.kind == CALLBACK:
                if not branches:
                    raise InvalidDescriptionError(
                        f"callback {spec.name!r} must declare at least one branch"
                    )
                if len(set(branches)) != len(branches):
                    raise InvalidDescriptionError(
                        f"callback {spec.name!r} declares duplicate branch names"
                    )
                for branch in branches:
                    if not isinstance(branch, str) or not branch:
                        raise InvalidDescriptionError(
                            f"callback {spec.name!r} has an empty branch name"
                        )
                    if BRANCH_SEP in branch:
                        raise InvalidDescriptionError(
                            f"callback {spec.name!r}: branch {branch!r} must not "
                            f"contain {BRANCH_SEP!r}"
                        )
            elif branches:
                raise InvalidDescriptionError(
                    f"{spec.kind} call {spec.name!r} must not declare branches"
                )

            sites[spec.name] = spec
            if spec.kind == CALLBACK:
                for branch in branches:
                    branch_site = spec.branch(branch)
                    sites[branch_site.name] = branch_site

        object.__setattr__(self, "calls", dict(self.calls))
        object.__setattr__(self, "_sites", sites)

    # -- lookups ---------------------------------------------------------
    def site(self, name: str) -> CallSite:
        """Return the concrete site for a call or callback-branch name."""
        try:
            return self._sites[name]
        except KeyError:
            known = ", ".join(sorted(self._sites)) or "<none>"
            raise InvalidDescriptionError(
                f"unknown call {name!r}; known call sites: {known}"
            ) from None

    def has(self, name: str) -> bool:
        return name in self._sites

    def callback_of(self, label: str) -> "CallSpec | None":
        """Return the callback owning ``label`` (a call or branch name)."""
        head = label.split(BRANCH_SEP, 1)[0]
        spec = self.calls.get(head)
        if spec is not None and spec.kind == CALLBACK:
            return spec
        return None

    def group_of(self, label: str) -> "str | None":
        spec = self.callback_of(label)
        return spec.name if spec is not None else None

    def sites(self) -> Dict[str, CallSite]:
        return dict(self._sites)


def make_description(
    calls: Union[Mapping, Iterable[CallSpec]],
    max_depth: int = 8,
    callback_scope: str = "exclusive",
) -> Description:
    """Convenience constructor.

    ``calls`` may be a mapping ``name -> (kind, frame_size[, branches])`` (or
    ``name -> CallSpec``), or an iterable of :class:`CallSpec` objects.
    """
    if isinstance(calls, Mapping):
        specs: Dict[str, CallSpec] = {}
        for name, value in calls.items():
            if isinstance(value, CallSpec):
                specs[name] = value
                continue
            if isinstance(value, (tuple, list)):
                if len(value) == 2:
                    kind, size = value
                    specs[name] = CallSpec(name, kind, size)
                elif len(value) == 3:
                    kind, size, branches = value
                    specs[name] = CallSpec(name, kind, size, tuple(branches))
                else:
                    raise InvalidDescriptionError(
                        f"{name!r}: expected (kind, frame_size[, branches])"
                    )
                continue
            raise InvalidDescriptionError(
                f"{name!r}: expected a CallSpec or a tuple, got "
                f"{type(value).__name__}"
            )
    elif isinstance(calls, (str, bytes)):
        raise InvalidDescriptionError("calls must be a mapping or an iterable of CallSpec")
    else:
        specs = {}
        for spec in calls:
            if not isinstance(spec, CallSpec):
                raise InvalidDescriptionError(
                    f"expected CallSpec objects, got {type(spec).__name__}"
                )
            if spec.name in specs:
                raise InvalidDescriptionError(f"duplicate call site {spec.name!r}")
            specs[spec.name] = spec
    return Description(specs, max_depth, callback_scope)
