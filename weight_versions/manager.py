"""Weight version manager for one stage of an asynchronous pipeline.

In async pipeline training a stage may update its weights from one
microbatch's gradients before an earlier microbatch has run its backward
pass.  This manager records, per microbatch, the weight version observed
at forward time, and hands that exact version back to backward and to
activation recomputation.

Versions are reference counted: several microbatches may share one old
version, and cancelling one microbatch releases only its own reference.
"""

from __future__ import annotations

from typing import Any, Dict, Set


class VersionManagerError(Exception):
    """Base class for version-manager misuse."""


class UnknownMicrobatchError(VersionManagerError, KeyError):
    """Raised when an operation names a microbatch that never ran forward."""


class MicrobatchStateError(VersionManagerError):
    """Raised on duplicate forward or on use-after-release of a microbatch."""


class WeightVersionManager:
    """Tracks pinned weight versions for in-flight microbatches of a stage.

    Lifecycle of a microbatch:
      * ``forward(mb)``  pins the current version for ``mb`` and returns it.
      * ``recompute(mb)`` returns the pinned version (does not release it).
      * ``backward(mb)`` returns the pinned version and releases the pin.
      * ``cancel(mb)``   releases the pin without a backward pass.

    ``update_weights()`` advances the current version (a gradient update
    from some other microbatch).  Old versions stay addressable while any
    microbatch still pins them.
    """

    def __init__(self) -> None:
        self._current: int = 0
        self._refcounts: Dict[int, int] = {0: 0}
        self._pinned: Dict[Any, int] = {}   # microbatch -> version pinned at forward
        self._released: Set[Any] = set()    # microbatches whose pin was released

    # -- version clock ----------------------------------------------------

    @property
    def current_version(self) -> int:
        """Version id that a new forward pass would observe."""
        return self._current

    def update_weights(self) -> int:
        """Apply a gradient update: advance and return the new current version."""
        self._current += 1
        self._refcounts[self._current] = 0
        return self._current

    # -- microbatch lifecycle ----------------------------------------------

    def forward(self, microbatch: Any) -> int:
        """Pin and return the version this microbatch's forward pass reads."""
        if microbatch in self._pinned or microbatch in self._released:
            raise MicrobatchStateError(
                f"microbatch {microbatch!r} already ran its forward pass"
            )
        version = self._current
        self._pinned[microbatch] = version
        self._refcounts[version] += 1
        return version

    def recompute(self, microbatch: Any) -> int:
        """Return the version pinned at forward (for activation recomputation)."""
        return self._pinned_version(microbatch)

    def backward(self, microbatch: Any) -> int:
        """Return the version pinned at forward, then release this pin."""
        version = self._pinned_version(microbatch)
        self._release(microbatch, version)
        return version

    def cancel(self, microbatch: Any) -> int:
        """Release only this microbatch's own reference and return its version."""
        version = self._pinned_version(microbatch)
        self._release(microbatch, version)
        return version

    # -- introspection ------------------------------------------------------

    def refcount(self, version: int) -> int:
        """Number of microbatches currently pinning ``version``."""
        return self._refcounts.get(version, 0)

    def is_live(self, version: int) -> bool:
        """A version is live while pinned or while it is the current version."""
        return version == self._current or self.refcount(version) > 0

    def live_versions(self) -> frozenset:
        """Set of versions that may still be read (pinned or current)."""
        return frozenset(v for v in self._refcounts if self.is_live(v))

    # -- internals -----------------------------------------------------------

    def _pinned_version(self, microbatch: Any) -> int:
        if microbatch in self._released:
            raise MicrobatchStateError(
                f"microbatch {microbatch!r} was already released"
            )
        try:
            return self._pinned[microbatch]
        except KeyError:
            raise UnknownMicrobatchError(microbatch) from None

    def _release(self, microbatch: Any, version: int) -> None:
        del self._pinned[microbatch]
        self._released.add(microbatch)
        self._refcounts[version] -= 1
