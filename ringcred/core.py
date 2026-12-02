"""Linkable ring signature over a one-time, per-epoch credential image.

Protocol (fixture instantiation of a one-time ring credential):

Public context: group ``(p, q, g)``, an ordered member list
``P_1 .. P_n`` (non-identity elements of the order-q subgroup), a business
domain ``scope``, an epoch number ``epoch``, and a message digest
``md``.

For every member ``j`` the public sample gives the *other* group element::

    H_j = hash_to_group(group, P_j, scope, epoch)

The signer (member ``i``, secret ``x_i`` with ``P_i = g^{x_i}``) publishes the
credential image for that epoch::

    I = H_i^{x_i}

Signing, walking the ring starting at ``i`` with a random ``alpha``:

    L_i = g^{alpha}                     R_i = H_i^{alpha}
    c_{i+1} = H(scope, epoch, ring, md, L_i, R_i)

then for each following member ``j`` in ring order, with a fresh random
``s_j``::

    L_j = g^{s_j} * P_j^{c_j}
    R_j = H_j^{s_j} * I^{c_j}
    c_{j+1} = H(scope, epoch, ring, md, L_j, R_j)

The walk returns to the start; the closing scalar is::

    s_i = alpha - c_i * x_i   (mod q)

Here ``c_i`` is the challenge produced by the member immediately before
``i`` in ring order; that incoming challenge is the published ``c_0`` when
``i`` is ring position 0.

Verification replays the loop from a published ``c_0`` and accepts only if the
recomputed challenge equals ``c_0`` and every element and scalar is valid.

The signature is ``(I, c_0, s_1 .. s_n)``.

Degenerate-but-valid terms: a challenge may be ``0``, which makes a ring term
equal the identity.  The identity is a legitimate intermediate value and is
accepted by the arithmetic layer; it is still rejected wherever it would be
meaningless (public keys, credential image, hash-to-group samples, and the
identity never being a group *member* for those roles).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import List, Sequence, Tuple

from .group import GroupError, PrimeOrderGroup, length_prefixed as _length_prefixed

PROTOCOL_LABEL = b"ringcred/v1"
_DOMAIN_H2G = b"ringcred/v1/hash-to-group"
_DOMAIN_CHALLENGE = b"ringcred/v1/challenge"
_DOMAIN_MESSAGE = b"ringcred/v1/message"
_DOMAIN_KEYGEN = b"ringcred/v1/keygen"
_DOMAIN_NONCE = b"ringcred/v1/nonce"
_DOMAIN_RECEIPT = b"ringcred/v1/receipt"

MAX_RING_SIZE = 1024


class CredentialError(ValueError):
    """Raised when a signature or claim input fails a validity check."""


# -- input normalisation --------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """Canonical business domain token; normalisation is idempotent."""

    token: bytes


@dataclass(frozen=True)
class Epoch:
    """Canonical epoch token; normalisation is idempotent."""

    token: bytes


def normalize_scope(scope) -> Scope:
    """Business domain: bytes or a non-empty UTF-8 string, or a ``Scope``."""
    if isinstance(scope, Scope):
        return scope
    if isinstance(scope, bytes):
        value = scope
    elif isinstance(scope, str):
        value = scope.encode("utf-8")
    else:
        raise CredentialError("scope must be bytes, str, or Scope")
    if not value:
        raise CredentialError("scope must not be empty")
    if len(value) > 4096:
        raise CredentialError("scope is too long")
    return Scope(value)


def normalize_epoch(epoch) -> Epoch:
    """Epoch number: a non-negative int, a short string, or an ``Epoch``."""
    if isinstance(epoch, Epoch):
        return epoch
    if isinstance(epoch, bool):
        raise CredentialError("epoch must not be a bool")
    if isinstance(epoch, int):
        if epoch < 0:
            raise CredentialError("epoch must be non-negative")
        if epoch >= 1 << 64:
            raise CredentialError("epoch is out of range")
        return Epoch(b"i" + epoch.to_bytes(8, "big"))
    if isinstance(epoch, str):
        value = epoch.encode("utf-8")
        if not value or len(value) > 64:
            raise CredentialError("epoch label must be 1..64 bytes")
        return Epoch(b"s" + value)
    raise CredentialError("epoch must be an int, a short string, or Epoch")


def message_digest(message: bytes) -> bytes:
    """Digest bound into every challenge; the message itself is not stored."""
    if not isinstance(message, bytes):
        raise CredentialError("message must be bytes")
    if len(message) > 1 << 20:
        raise CredentialError("message is too long")
    return hashlib.sha256(_DOMAIN_MESSAGE + message).digest()


def _lp(data: bytes) -> bytes:
    """Length-prefix one field so concatenations stay unambiguous."""
    return _length_prefixed(data)


def _hash(*parts: bytes) -> bytes:
    return hashlib.sha256(PROTOCOL_LABEL + b"".join(_lp(p) for p in parts)).digest()


def _group_header(group: PrimeOrderGroup) -> bytes:
    """Fixed-width group descriptor bound into every hash."""
    return (group.p.to_bytes(group.element_size, "big")
            + group.q.to_bytes(group.element_size, "big")
            + group.g.to_bytes(group.element_size, "big"))


def _normalize_ring(group: PrimeOrderGroup, ring: Sequence[int]) -> Tuple[int, ...]:
    if isinstance(ring, (bytes, str)) or not hasattr(ring, "__len__"):
        raise CredentialError("ring must be a sequence of member public keys")
    ring = tuple(ring)
    if not ring:
        raise CredentialError("ring must not be empty")
    if len(ring) > MAX_RING_SIZE:
        raise CredentialError("ring is too large")
    for idx, pub in enumerate(ring):
        if not group.is_member(pub):
            raise CredentialError("member %d is not a valid group element" % idx)
        if pub == 1:
            raise CredentialError("member %d is the identity" % idx)
    if len(set(ring)) != len(ring):
        raise CredentialError("ring contains duplicate member keys")
    return ring


# -- public sampling ------------------------------------------------------


def hash_to_group(group: PrimeOrderGroup, pubkey: int, scope, epoch) -> int:
    """The per-epoch "other" group element ``H_j`` associated with ``pubkey``.

    Deterministic and publicly recomputable from the ring entry alone.  The
    domain string, the counter, the group descriptor, the pubkey, the scope
    and the epoch are each length-prefixed before hashing, so no
    concatenation is ambiguous.
    """
    if not group.is_member(pubkey):
        raise CredentialError("pubkey is not a valid group element")
    scope_b = normalize_scope(scope).token
    epoch_b = normalize_epoch(epoch).token
    header = _group_header(group)
    counter = 0
    while True:
        digest = _hash(
            _DOMAIN_H2G,
            counter.to_bytes(4, "big"),
            header,
            group.encode(pubkey),
            scope_b,
            epoch_b,
        )
        exponent = int.from_bytes(digest, "big") % group.q
        if exponent != 0:
            return pow(group.g, exponent, group.p)
        counter += 1
        if counter > 255:
            raise CredentialError("hash-to-group failed to sample a non-identity element")


def ring_samples(group: PrimeOrderGroup, ring: Sequence[int], scope, epoch) -> Tuple[int, ...]:
    """``H_j`` for every ring member, in ring order."""
    return tuple(hash_to_group(group, pub, scope, epoch) for pub in ring)


def challenge(group: PrimeOrderGroup, scope, epoch, ring: Sequence[int],
              md: bytes, link: int, image_term: int) -> int:
    """Next challenge over both ring terms.

    Binds the group, the business domain, the epoch, the *whole* ordered
    member table, the message digest, and both terms.  Every variable-length
    field is length-prefixed.
    """
    if not group.is_group_element(link) or not group.is_group_element(image_term):
        raise CredentialError("challenge inputs must be valid group elements")
    if not isinstance(md, bytes) or len(md) != 32:
        raise CredentialError("message digest must be 32 bytes")
    ring = _normalize_ring(group, ring)
    return _challenge_from_normalized(group, normalize_scope(scope),
                                      normalize_epoch(epoch), ring, md, link, image_term)


def _challenge_from_normalized(group: PrimeOrderGroup, scope: "Scope", epoch: "Epoch",
                               ring: Tuple[int, ...], md: bytes, link: int,
                               image_term: int) -> int:
    """Inner challenge used by sign/verify, which already normalised inputs."""
    payload = bytearray()
    payload += _DOMAIN_CHALLENGE
    payload += _lp(_group_header(group))
    payload += _lp(scope.token)
    payload += _lp(epoch.token)
    payload += len(ring).to_bytes(4, "big")
    for pub in ring:
        payload += group.encode(pub)
    payload += md
    payload += group.encode(link)
    payload += group.encode(image_term)
    return int.from_bytes(
        hashlib.sha256(PROTOCOL_LABEL + bytes(payload)).digest(), "big") % group.q


# -- signing / verification ----------------------------------------------


@dataclass(frozen=True)
class RingSignature:
    """``(I, c_0, s_1 .. s_n)`` — the credential image plus the ring response set."""

    image: int
    challenge0: int
    responses: Tuple[int, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.responses, tuple):
            object.__setattr__(self, "responses", tuple(self.responses))


def keygen(group: PrimeOrderGroup, seed: bytes) -> Tuple[int, int]:
    """Deterministic test keypair ``(x, P = g^x)`` derived from ``seed``.

    Only for reproducible fixtures; production keys must use a CSPRNG.
    """
    if not isinstance(seed, bytes):
        raise CredentialError("seed must be bytes")
    if not seed:
        raise CredentialError("seed must not be empty")
    counter = 0
    while True:
        digest = hashlib.sha256(
            _DOMAIN_KEYGEN + seed + counter.to_bytes(4, "big")
        ).digest()
        secret = int.from_bytes(digest, "big") % group.q
        if secret != 0:
            return secret, pow(group.g, secret, group.p)
        counter += 1
        if counter > 255:
            raise CredentialError("keygen failed to sample a non-zero scalar")


def _nonce_scalar(group: PrimeOrderGroup, seed: bytes, tag: bytes, index: int) -> int:
    counter = 0
    while True:
        digest = hashlib.sha256(
            _DOMAIN_NONCE + seed + tag + index.to_bytes(4, "big")
            + counter.to_bytes(4, "big")
        ).digest()
        value = int.from_bytes(digest, "big") % group.q
        if value != 0:
            return value
        counter += 1
        if counter > 255:
            raise CredentialError("nonce derivation failed")


def sign(group: PrimeOrderGroup, ring: Sequence[int], scope, epoch,
         message: bytes, signer_index: int, signer_secret: int,
         nonce_seed: bytes) -> RingSignature:
    """Produce a signature for ``signer_index``; deterministic given ``nonce_seed``.

    Deterministic nonces exist so tests can replay calls exactly.  A
    deployment must sample ``alpha`` and the ``s_j`` from a CSPRNG and never
    reuse a nonce across different messages.
    """
    ring = _normalize_ring(group, ring)
    if not isinstance(signer_index, int) or isinstance(signer_index, bool):
        raise CredentialError("signer_index must be an int")
    if not 0 <= signer_index < len(ring):
        raise CredentialError("signer_index is outside the ring")
    if not group.is_scalar(signer_secret) or signer_secret == 0:
        raise CredentialError("signer secret is not a valid non-zero scalar")
    if pow(group.g, signer_secret, group.p) != ring[signer_index]:
        raise CredentialError("signer secret does not match the ring entry")
    if not isinstance(nonce_seed, bytes) or not nonce_seed:
        raise CredentialError("nonce_seed must be non-empty bytes")

    md = message_digest(message)
    scope_n = normalize_scope(scope)
    epoch_n = normalize_epoch(epoch)
    samples = ring_samples(group, ring, scope_n, epoch_n)
    image = pow(samples[signer_index], signer_secret, group.p)
    if not group.is_member(image):
        raise CredentialError("derived credential image is invalid")

    n = len(ring)
    alpha = _nonce_scalar(group, nonce_seed, b"alpha", signer_index)
    start_link = pow(group.g, alpha, group.p)
    start_image_term = pow(samples[signer_index], alpha, group.p)
    # ``c`` starts as the challenge *leaving* the signer, i.e. c_{i+1}.
    c = _challenge_from_normalized(group, scope_n, epoch_n, ring, md,
                                  start_link, start_image_term)

    responses: List[int] = [0] * n
    challenge0 = None
    for step in range(n - 1):
        j = (signer_index + 1 + step) % n
        if j == 0:
            # Challenge entering ring position 0 is the published c_0.
            challenge0 = c
        s_j = _nonce_scalar(group, nonce_seed, b"resp", j)
        responses[j] = s_j
        link = group.mul(pow(group.g, s_j, group.p), group.exp(ring[j], c))
        image_term = group.mul(pow(samples[j], s_j, group.p), group.exp(image, c))
        c = _challenge_from_normalized(group, scope_n, epoch_n, ring, md,
                                       link, image_term)

    # After walking all other positions, ``c`` is c_i, the challenge entering
    # the signer.  Only when the signer sits at position 0 did no other
    # position produce c_0, so this incoming value is the closing challenge.
    if challenge0 is None:
        challenge0 = c

    responses[signer_index] = (alpha - c * signer_secret) % group.q
    return RingSignature(image=image, challenge0=challenge0, responses=tuple(responses))


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    reason: str = ""
    image: int = 0


def verify(group: PrimeOrderGroup, ring: Sequence[int], scope, epoch,
           message: bytes, signature: RingSignature) -> VerifyResult:
    """Replay the ring walk; accept only on a full closed loop.

    Every element and scalar is checked before the loop runs.  The function
    never raises for bad *signature* content — it returns ``ok=False`` with a
    reason — so callers cannot mistake an exception path for acceptance.
    """
    try:
        ring = _normalize_ring(group, ring)
    except (CredentialError, GroupError) as exc:
        return VerifyResult(False, "ring: %s" % exc)
    if not isinstance(signature, RingSignature):
        return VerifyResult(False, "signature: unexpected object")
    if not group.is_member(signature.image):
        return VerifyResult(False, "image: not a valid group element")
    if not group.is_scalar(signature.challenge0):
        return VerifyResult(False, "challenge0: not a valid scalar")
    if len(signature.responses) != len(ring):
        return VerifyResult(False, "responses: length does not match the ring")
    for idx, s in enumerate(signature.responses):
        if not group.is_scalar(s):
            return VerifyResult(False, "response %d: not a valid scalar" % idx)

    try:
        md = message_digest(message)
        scope_b = normalize_scope(scope)
        epoch_b = normalize_epoch(epoch)
        samples = ring_samples(group, ring, scope_b, epoch_b)
    except (CredentialError, GroupError) as exc:
        return VerifyResult(False, "input: %s" % exc)
    for idx, sample in enumerate(samples):
        if not group.is_member(sample):
            return VerifyResult(False, "sample %d: invalid group element" % idx)

    image = signature.image
    c = signature.challenge0
    try:
        for j in range(len(ring)):
            link = group.mul(pow(group.g, signature.responses[j], group.p),
                             group.exp(ring[j], c))
            image_term = group.mul(pow(samples[j], signature.responses[j], group.p),
                                   group.exp(image, c))
            if not group.is_group_element(link) or not group.is_group_element(image_term):
                return VerifyResult(False, "term %d: not a valid group element" % j)
            c = _challenge_from_normalized(group, scope_b, epoch_b, ring, md,
                                           link, image_term)
    except (CredentialError, GroupError) as exc:
        return VerifyResult(False, "loop: %s" % exc)

    if not group.is_scalar(c):
        return VerifyResult(False, "challenge: derived challenge is not a scalar")
    if c != signature.challenge0:
        return VerifyResult(False, "challenge: loop did not close")
    return VerifyResult(True, "", image)


def receipt_id(group: PrimeOrderGroup, scope, epoch, image: int) -> str:
    """Opaque business identifier for one redemption of one epoch image.

    Deterministic in the epoch image, so a replay of the same request maps to
    the same id.  It is a hash, so it reveals neither the image nor the
    signer's ring position.
    """
    if not group.is_member(image):
        raise CredentialError("receipt requires a valid epoch image")
    scope_b = normalize_scope(scope).token
    epoch_b = normalize_epoch(epoch).token
    return hashlib.sha256(
        _DOMAIN_RECEIPT + _lp(_group_header(group))
        + _lp(scope_b) + _lp(epoch_b) + _lp(group.encode(image))
    ).hexdigest()


def request_digest(group: PrimeOrderGroup, ring: Sequence[int], scope, epoch,
                   message: bytes, signature: RingSignature) -> bytes:
    """Exact digest of a redemption request, used to recognise replays."""
    ring = _normalize_ring(group, ring)
    md = message_digest(message)
    parts = [
        _lp(_group_header(group)),
        _lp(normalize_scope(scope).token),
        _lp(normalize_epoch(epoch).token),
        len(ring).to_bytes(4, "big"),
        b"".join(group.encode(pub) for pub in ring),
        md,
        group.encode(signature.image),
        group.encode_scalar(signature.challenge0),
        b"".join(group.encode_scalar(s) for s in signature.responses),
    ]
    return hashlib.sha256(b"ringcred/v1/request" + b"".join(parts)).digest()
