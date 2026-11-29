"""Data model for the offline confidentiality review library.

The diagnostic exporter emits an object graph where repeated objects are
abbreviated as reference numbers and the sealed package carries a separate
reference table at its tail.  This module models that format plus the
disclosure policy the review is performed against.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple, Union


@dataclass(frozen=True)
class Ref:
    """A reference number standing in for an object stored in the table."""

    target: str


@dataclass
class Digest:
    """Digest shell standing in for a digest-only member.

    ``payload`` is optional: when the reviewing side can recursively
    resolve the shell, the resolved members are attached here and are
    included in the review exactly like ordinary members.  ``class_name``
    names the resolved content's class so member-level policy can be
    applied to the payload; when it is ``None`` the payload is only
    traversed (references followed, nested shells recursed) without
    member-permission judgements.
    """

    algorithm: str
    hex_digest: str
    class_name: Optional[str] = None
    payload: Optional[Dict[str, "MemberValue"]] = None


#: A member value is either an inline literal, a reference number, or a
#: digest shell.
MemberValue = Union[None, bool, int, float, str, Ref, Digest]


@dataclass
class ObjectNode:
    """One object as stored in the package's reference table."""

    class_name: str
    members: Dict[str, MemberValue] = field(default_factory=dict)


#: The reference table actually attached to the sealed package:
#: reference number -> object.
ReferenceTable = Dict[str, ObjectNode]


@dataclass(frozen=True)
class DisclosurePolicy:
    """Public scope of objects and members, plus digest-only members.

    * ``public_object_ids``: reference numbers cleared for disclosure
      individually.
    * ``public_classes``: classes cleared for disclosure wholesale.
    * ``public_members``: ``(class_name, member)`` pairs cleared for
      disclosure in full form.
    * ``digest_only_members``: ``(class_name, member)`` pairs that may
      only leave the program as a :class:`Digest` shell.

    Anything not listed is outside the public scope (default deny).
    """

    public_object_ids: frozenset = frozenset()
    public_classes: frozenset = frozenset()
    public_members: frozenset = frozenset()
    digest_only_members: frozenset = frozenset()

    def object_permitted(self, ref_id: str, class_name: str) -> bool:
        return ref_id in self.public_object_ids or class_name in self.public_classes

    def member_permitted(self, class_name: str, member: str) -> bool:
        return (class_name, member) in self.public_members

    def member_digest_only(self, class_name: str, member: str) -> bool:
        return (class_name, member) in self.digest_only_members
