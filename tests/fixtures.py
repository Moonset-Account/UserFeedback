"""Shared synthetic fixtures for the constrained-decoding test suite.

These fixtures are local synthetic data only:

* ``G1`` / ``V1`` -- a small Chinese grammar with Unicode terminals and a
  byte-fragment vocabulary containing split Han-character fragments and
  tokens that straddle terminal / grammar-node boundaries.
* ``G3`` / ``V3`` -- the "same visible text, different remaining byte
  budget" two-beam fixture built around the character 汉.
* ``G2`` / ``V2`` -- the "grammar can complete but the vocabulary cannot
  assemble the residual" dead-end fixture (ASCII for transparent accounting).
"""

from __future__ import annotations

from constrained_decoding import Decoder, Grammar, Vocabulary

# ---------------------------------------------------------------- Chinese G1
NI = "你".encode("utf-8")        # e4 bd a0
HAO = "好".encode("utf-8")       # e5 a5 bd
HAN = "汉".encode("utf-8")       # e6 b1 89
YU = "语".encode("utf-8")        # e8 af ad
ZI = "字".encode("utf-8")        # e5 ad 97
HAN_HEAD2 = HAN[:2]              # e6 b1  -- first two bytes of 汉
HAN_TAIL1 = HAN[2:]             # 89     -- last byte of 汉
HAO_LAST = HAO[2:]               # bd     -- last byte of 好
HAO_MID_TAIL = HAO[1:]           # a5 bd  -- bytes 2..3 of 好

# Sentence byte strings of G1.
W1 = NI + HAO + HAN                       # 你好汉   (9 bytes)
W2 = NI + HAO + HAN + YU                  # 你好汉语 (12 bytes)
W3 = NI + HAO + HAN + ZI                  # 你好汉字 (12 bytes)
NI_HAO = NI + HAO                          # 你好     (6 bytes)
NI_HAO_HAN_HEAD = NI_HAO + HAN_HEAD2       # 你好 + first 2 bytes of 汉 (8)
NI_PLUS_HAO_FIRST = NI + HAO[:1]           # 你 + e5 (4)

G1_SPEC = (
    "S -> Hello HanWord\n"
    'Hello -> "你好"\n'
    'HanWord -> "汉" | "汉语" | "汉字"\n'
)


def g1() -> Grammar:
    return Grammar.from_string(G1_SPEC, start="S")


def v1_bytes() -> list[bytes]:
    """Id-ordered byte fragments (ids are the list indices)."""
    return [
        NI,                      # 0: 你 (full)
        HAO,                     # 1: 好 (full)
        HAN,                     # 2: 汉 (full)
        YU,                      # 3: 语 (full)
        ZI,                      # 4: 字 (full)
        HAN_HEAD2,               # 5: 汉 head two bytes (split char)
        HAN_TAIL1,               # 6: 汉 last byte
        HAO_LAST + HAN,          # 7: 好 last byte + whole 汉 (cross node)
        HAO_MID_TAIL + HAN_HEAD2,  # 8: 好 bytes 2-3 + 汉 head 2
                                 #    (crosses terminal + node boundary,
                                 #     leaving partial chars on both sides)
        HAO[:1],                 # 9: first byte of 好
    ]


def v1() -> Vocabulary:
    return Vocabulary(v1_bytes())


def decoder1(max_output_bytes: int = 12, eos_id: int = 99) -> Decoder:
    return Decoder(g1(), v1(), eos_id=eos_id, max_output_bytes=max_output_bytes)


# ---------------------------------------------------------------- budget G3
G3_SPEC = 'S -> Han | Han Han\nHan -> "汉"\n'


def g3() -> Grammar:
    return Grammar.from_string(G3_SPEC, start="S")


def v3_bytes() -> list[bytes]:
    return [
        HAN,          # 0: full 汉 (3 bytes)
        HAN_HEAD2,    # 1: first two bytes of 汉 (2 bytes)
        HAN_TAIL1,    # 2: last byte of 汉 (1 byte)
    ]


def v3() -> Vocabulary:
    return Vocabulary(v3_bytes())


def decoder3(max_output_bytes: int = 6, eos_id: int = 100) -> Decoder:
    return Decoder(g3(), v3(), eos_id=eos_id, max_output_bytes=max_output_bytes)


# ---------------------------------------------------------------- dead-end G2
G2_SPEC = 'S -> "hello world"\n'
HELLO_WORLD = b"hello world"        # 11 bytes
HELLO_SPACE = b"hello "             # 6-byte residual (valid grammar prefix)
WORLD = b"world"                    # 5-byte grammar completion


def g2() -> Grammar:
    return Grammar.from_string(G2_SPEC, start="S")


def v2_bytes() -> list[bytes]:
    """Vocabulary that cannot concatenate to the required ``world`` suffix.

    ``b"wor"`` covers the first three bytes but no fragment is exactly
    ``b"ld"`` (only ``b"ldx"``), and the only token starting with the required
    leading space after ``b"hello"`` ... note the residual already includes
    the space; the remaining target is exactly ``world`` and no V* split of
    it exists.
    """
    return [
        b"hello ",    # 0
        b"wor",       # 1
        b"ldx",       # 2  (would overshoot)
        b"world!",    # 3  (would add an exclamation mark)
    ]


def v2() -> Vocabulary:
    return Vocabulary(v2_bytes())


def v2_ok_bytes() -> list[bytes]:
    """Positive-control vocabulary: V2 plus the missing ``b"ld"`` fragment."""
    return v2_bytes() + [b"ld"]      # id 4


def decoder2(max_output_bytes: int = 32, eos_id: int = 200, ok: bool = False) -> Decoder:
    vocab = Vocabulary(v2_ok_bytes() if ok else v2_bytes())
    return Decoder(g2(), vocab, eos_id=eos_id, max_output_bytes=max_output_bytes)
