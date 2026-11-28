import unittest

from device_binding import (
    BindingEngine,
    EventBuilder,
    ReceiptKind,
)


class EngineTestCase(unittest.TestCase):
    """Shared helpers for driving a device through a transfer.

    The harness keeps one monotonically increasing ``seq`` cursor, so every
    builder starts where the previous stream ended.  Real streams are global;
    this mirrors that without letting a test forget the offset.
    """

    DEVICE = "reader-01"

    def setUp(self) -> None:
        self.engine = BindingEngine()
        self._seq = 0

    def build(self, device_id=None, generation=0):
        return EventBuilder(device_id or self.DEVICE, generation=generation,
                            start_seq=self._seq)

    def deliver(self, events):
        for ev in events:
            self.engine.submit(ev)
        if events:
            self._seq = max(e.seq for e in events) + 1
        return events

    def seed_bound_team(self, team="team-a", device_id=None, generation=0):
        """Register the device and bind it to ``team`` via a completed transfer."""
        dev = device_id or self.DEVICE
        b = self.build(dev, generation)
        b.register()
        b.request("bootstrap", from_team="vendor", to_team=team)
        b.confirm("bootstrap-release", ReceiptKind.RELEASE, "bootstrap", "op-vendor")
        b.confirm("bootstrap-accept", ReceiptKind.ACCEPTANCE, "bootstrap", "op-" + team)
        self.deliver(b.events)
        result = self.engine.evaluate_session(dev)
        self.assertTrue(result.allowed, f"bootstrap failed: {result}")
        self.assertEqual(result.team, team)
        return b

    def assertDenied(self, device_id, reason):
        result = self.engine.evaluate_session(device_id)
        self.assertFalse(result.allowed, f"expected denial {reason}, got {result}")
        self.assertEqual(result.reason, reason)
        return result

    def assertAllowed(self, device_id, team):
        result = self.engine.evaluate_session(device_id)
        self.assertTrue(result.allowed, f"expected allow {team}, got {result}")
        self.assertEqual(result.team, team)
        return result


if __name__ == "__main__":
    unittest.main()
