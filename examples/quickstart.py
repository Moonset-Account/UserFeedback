#!/usr/bin/env python3
"""Runnable demonstration of the constrained-decoding library.

Run from the repository root:

    python3 examples/quickstart.py

It exercises, with local synthetic data only:

1. A Chinese grammar + byte-fragment vocabulary where one token straddles
   a terminal/nonterminal boundary and another carries the first two bytes
   of 汉.
2. The required "same visible text, different remaining byte budget"
   two-beam scenario.
3. The required "grammar can complete the residual but the vocabulary
   cannot assemble it" dead-end scenario.
4. Fork / withdraw / continue state reuse and completion enumeration.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from constrained_decoding import (  # noqa: E402
    Decoder,
    Grammar,
    Session,
    Vocabulary,
    beam_search,
    enumerate_completions,
)

HAN = "汉".encode("utf-8")
HAN_HEAD2 = HAN[:2]
HAN_TAIL1 = HAN[2:]


def section(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def demo_chinese_mask_walk() -> None:
    section("1. Chinese grammar: split Han bytes + cross-boundary token")
    grammar = Grammar.from_string(
        'S -> Hello HanWord\n'
        'Hello -> "你好"\n'
        'HanWord -> "汉" | "汉语" | "汉字"\n',
        start="S",
    )
    vocab = Vocabulary([
        "你".encode("utf-8"),          # 0
        "好".encode("utf-8"),          # 1
        HAN,                           # 2 full 汉
        "语".encode("utf-8"),          # 3
        "字".encode("utf-8"),          # 4
        HAN_HEAD2,                     # 5 first two bytes of 汉
        HAN_TAIL1,                     # 6 last byte of 汉
        "好".encode("utf-8")[2:] + HAN,          # 7 好 tail + 汉
        "好".encode("utf-8")[1:] + HAN_HEAD2,    # 8 crosses boundary
        "好".encode("utf-8")[:1],      # 9 first byte of 好
    ])
    decoder = Decoder(grammar, vocab, eos_id=99, max_output_bytes=12)

    session = Session(decoder)
    steps = [0, 1, 2]  # 你 -> 好 -> 汉 = 你好汉
    for tid in steps:
        mask = session.allowed()
        print(
            f"prefix={session.visible_text!r:>8} bytes={session.state.bytes_used:2d} "
            f"allowed_byte_ids={mask.token_ids} eos={mask.eos_allowed}"
        )
        session = session.advance(tid)
    mask = session.allowed()
    print(
        f"prefix={session.visible_text!r:>8} bytes={session.state.bytes_used:2d} "
        f"allowed_byte_ids={mask.token_ids} eos={mask.eos_allowed}  <- complete"
    )

    print("\nAll tokenizations of 你好汉 found by enumeration:")
    for comp in enumerate_completions(decoder.root):
        if comp.data == b"\xe4\xbd\xa0\xe5\xa5\xbd\xe6\xb1\x89":
            print(f"  path={comp.token_ids}  text={comp.text!r}")

    cross = decoder.root.fork(0).fork(9).fork(8).fork(6)
    print(f"cross-boundary path (0,9,8,6) -> {cross.visible_text!r} "
          f"complete={cross.is_complete} mask={cross.allowed().token_ids}")


def demo_two_beams_budget() -> None:
    section("2. Two beams: same visible text 汉, different remaining budget")
    grammar = Grammar.from_string('S -> Han | Han Han\nHan -> "汉"\n', start="S")
    vocab = Vocabulary([HAN, HAN_HEAD2, HAN_TAIL1])  # ids 0,1,2
    decoder = Decoder(grammar, vocab, eos_id=100, max_output_bytes=6)

    beam_a = decoder.root.fork(0)            # [汉]            -> 3 bytes used
    beam_b = beam_a.fork(1)                  # [汉, 汉-head2] -> 5 bytes used
    for name, beam in (("beam A", beam_a), ("beam B", beam_b)):
        mask = beam.allowed()
        print(
            f"{name}: visible={beam.visible_text!r} used={beam.bytes_used} "
            f"remaining={beam.remaining_bytes} complete={beam.is_complete} "
            f"byte_ids={mask.token_ids} eos={mask.eos_allowed}"
        )

    print("\nBudget isolated (same bytes 汉, two decoder caps):")
    for cap in (4, 8):
        state = Decoder(grammar, vocab, eos_id=100, max_output_bytes=cap).state_from_bytes(HAN)
        print(f"  cap={cap:<2} remaining={state.remaining_bytes} "
              f"byte_ids={state.allowed().token_ids} eos={state.allowed().eos_allowed}")

    result = beam_search(decoder, beam_width=8)
    print("\nBeam search closed paths (all spell 汉 or 汉汉):")
    for beam in result.completed:
        print(f"  path={beam.path} text={beam.visible_text!r}")


def demo_dead_residual() -> None:
    section("3. Grammar-completable residual that the vocab cannot assemble")
    grammar = Grammar.from_string('S -> "hello world"\n', start="S")
    dead_vocab = Vocabulary([b"hello ", b"wor", b"ldx", b"world!"])
    decoder = Decoder(grammar, dead_vocab, eos_id=200, max_output_bytes=32)

    residual = b"hello "
    analysis = decoder.analyze(residual)
    state = decoder.state_from_bytes(residual)
    mask = state.allowed()
    print(f"residual={residual!r} grammar_viable={analysis.viable} accepted={analysis.accepts}")
    print(f"mask at residual: byte_ids={mask.token_ids} eos={mask.eos_allowed} "
          f"completions={len(enumerate_completions(state))}")
    print("root mask with this vocabulary:", decoder.root.allowed().token_ids)

    ok_vocab = Vocabulary([b"hello ", b"wor", b"ldx", b"world!", b"ld"])
    ok_decoder = Decoder(grammar, ok_vocab, eos_id=200, max_output_bytes=32)
    ok_state = ok_decoder.state_from_bytes(residual)
    comps = enumerate_completions(ok_state)
    print("after adding b'ld' (id 4): mask =", ok_state.allowed().token_ids)
    print("completions:", [(c.token_ids, c.text) for c in comps])


def demo_fork_reuse() -> None:
    section("4. Fork / withdraw / continue reuse")
    grammar = Grammar.from_string('S -> "a" | "a" S', start="S")
    vocab = Vocabulary([b"a"])
    decoder = Decoder(grammar, vocab, eos_id=1, max_output_bytes=5)

    session = Session(decoder)
    s1 = session.advance(0)
    s2 = s1.advance(0)
    print(f"path={s2.path} text={s2.visible_text!r} mask={s2.allowed().token_ids}")
    back = s2.back()
    print(f"after back(): path={back.path} is cached node={back.state is s1.state}")
    resumed = Session.continue_from(decoder, b"aa")
    print(f"continue_from(b'aa'): path={resumed.path} visible={resumed.visible_text!r} "
          f"mask={resumed.allowed().token_ids} eos={resumed.allowed().eos_allowed}")


if __name__ == "__main__":
    demo_chinese_mask_walk()
    demo_two_beams_budget()
    demo_dead_residual()
    demo_fork_reuse()
    print("\nDemo finished.")
