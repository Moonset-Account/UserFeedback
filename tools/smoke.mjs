// Smoke test: import the public API under Node 24 and exercise full flows.
import { MuteAggregator, computeGatewayReceipt, REASONS } from '../src/index.js';

// Flow 1: all irrevocable frames lie before the mute frame.
const agg = new MuteAggregator();
const receipt0 = computeGatewayReceipt({
  gatewayId: 'gw-1',
  muteAt: 100,
  now: 102,
  received: [{ lo: 0, hi: 102 }],
  queued: [{ lo: 0, hi: 90 }],
});
if (receipt0.quietFrom !== 90) throw new Error('smoke: gateway quietFrom');
agg.ingest({ auth: true, type: 'JOIN', gatewayId: 'gw-1', at: 1 });
agg.ingest({ auth: true, type: 'MUTE', at: 100 });
const r = agg.ingest({
  auth: true,
  type: 'MUTE_RECEIPT',
  gatewayId: 'gw-1',
  gen: 1,
  at: 102,
  receipt: { intervals: receipt0.intervals },
});
if (!r.accepted) throw new Error('smoke: receipt rejected');
let s = agg.getActiveSummary();
if (s.quietFrom !== 100) throw new Error('smoke: aggregate quietFrom (pre-mute only)');

// Flow 2: irrevocable queue crosses the mute frame -> quiet after its tail.
const agg2 = new MuteAggregator();
const receipt1 = computeGatewayReceipt({
  gatewayId: 'gw-2',
  muteAt: 100,
  now: 121,
  received: [{ lo: 0, hi: 121 }],
  queued: [{ lo: 0, hi: 120 }],
});
if (receipt1.quietFrom !== 120) throw new Error('smoke: gateway cross-mute quietFrom');
if (JSON.stringify(receipt1.dropped) !== JSON.stringify([{ lo: 120, hi: 121 }])) {
  throw new Error('smoke: dropped frames mismatch');
}
agg2.ingest({ auth: true, type: 'JOIN', gatewayId: 'gw-2', at: 1 });
agg2.ingest({ auth: true, type: 'MUTE', at: 100 });
const r2 = agg2.ingest({
  auth: true,
  type: 'MUTE_RECEIPT',
  gatewayId: 'gw-2',
  gen: 1,
  at: 121,
  receipt: { intervals: receipt1.intervals },
});
if (!r2.accepted) throw new Error('smoke: cross-mute receipt rejected');
s = agg2.getActiveSummary();
if (s.quietFrom !== 120) throw new Error('smoke: aggregate cross-mute quietFrom');
if (REASONS.UNAUTHENTICATED !== 'UNAUTHENTICATED') throw new Error('smoke: reasons');
console.log('smoke ok: public API loads; quiet points 100 (pre-mute only) and 120 (cross-mute)');
