"""A standalone, replayable demo.

Run from the repository root::

    python3 demo.py

Every number it prints is covered by ``tests/test_golden.py``.
"""

from ringcred.core import keygen, verify
from ringcred.group import build_small_group
from ringcred.ledger import CredentialService

SCOPE = "membership"
EPOCH = 41


def main() -> None:
    g = build_small_group()
    print("group      p=%d q=%d g=%d element_size=%d" %
          (g.p, g.q, g.g, g.element_size))

    keys = [keygen(g, b"member-%d" % i) for i in range(4)]
    ring = [pub for _, pub in keys]
    print("member keys", ring)

    svc = CredentialService(g, SCOPE, EPOCH, ring)
    print("epoch samples H_i", svc.samples())

    for i, (secret, _) in enumerate(keys):
        message = b"demo-claim-%d" % i
        sig = svc.sign(message, i, secret, b"demo-nonce-%d" % i)
        print("member %d signature image=%d c0=%d responses=%s" %
              (i, sig.image, sig.challenge0, sig.responses))
        ver = verify(g, ring, SCOPE, EPOCH, message, sig)
        print("  verify ok=%s reason=%r" % (ver.ok, ver.reason))
        outcome = svc.redeem(message, sig)
        print("  redeem status=%s receipt=%s" %
              (outcome.status, outcome.receipt.receipt_id if outcome.receipt else None))
        replay = svc.redeem(message, sig)
        print("  replay status=%s receipt=%s" %
              (replay.status, replay.receipt.receipt_id if replay.receipt else None))

    print("claimed images this epoch:", svc.ledger.used_image_count())


if __name__ == "__main__":
    main()
