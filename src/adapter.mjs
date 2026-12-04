// Protocol adapter: integer pulses (per channel, rational conversion ratio) ->
// integer downstream units with remainder carry-over and round-half-to-even.
//
// Guarantees implemented per the specification:
//   * exact source cumulative quantity is kept as a rational; the un-emitted
//     fractional part ("remaining fraction") is carried to the next rounding.
//   * downstream cumulative is the half-to-even rounding of the exact value,
//     so each emitted message carries only the net integer adjustment and
//     previously emitted messages are never rewritten.
//   * a range (ratio) change keeps the physical quantity accumulated so far and
//     only applies the new ratio to later pulses.
//   * a reversal uses the ratio stamped on the original pulse message, even if
//     the channel range has since changed; a repeated reversal is a no-op.
//   * a batch whose sequence number is ahead of the channel's expected one is
//     suspended until the gap is filled; on recovery only net adjustments are
//     emitted.

import {
  rat,
  add,
  scaleInt,
  negate,
  roundHalfEven,
  remainder,
  ratToString,
} from './rational.mjs';

export class AdapterError extends Error {}

export class PulseAdapter {
  constructor() {
    this._ch = new Map(); // channelId -> channel state
    this._steps = []; // every processing step, checkable in order
    this._out = []; // every downstream message, in emission order
    this._outSeq = 0;
  }

  _state(channel) {
    let s = this._ch.get(channel);
    if (!s) {
      s = {
        ratio: null, // currently effective ratio (Rational) or null
        nextSeq: 0, // next expected per-channel sequence number
        exact: rat(0), // exact physical cumulative quantity
        emitted: 0n, // last downstream integer cumulative
        ledger: new Map(), // seq -> recorded source message
        pending: new Map(), // seq -> suspended message
      };
      this._ch.set(channel, s);
    }
    return s;
  }

  // All snapshots and step records expose plain BigInt/Rational data (no class
  // instances), so callers can deep-inspect or serialize them.
  getState(channel) {
    const s = this._state(channel);
    return {
      channel,
      ratio: s.ratio ? { ...s.ratio } : null,
      nextSeq: s.nextSeq,
      exact: { ...s.exact },
      emitted: s.emitted,
      remainingFraction: { ...remainder(s.exact) },
      pendingSeqs: [...s.pending.keys()].sort((a, b) => a - b),
      ledgerSize: s.ledger.size,
    };
  }

  getSteps() {
    return this._steps.map((step) => ({ ...step }));
  }

  getEmitted() {
    return this._out.map((m) => ({ ...m }));
  }

  // Process one inbound batch (array of messages). Every channel is strictly
  // ordered by its own sequence number; channels interleave freely.
  receiveBatch(batch) {
    if (!Array.isArray(batch)) {
      throw new AdapterError('a batch must be an array of messages');
    }
    const result = { emitted: [], suspended: [], ignored: [], errors: [] };

    for (const msg of batch) {
      const step = this._handle(msg, result);
      this._steps.push(step);
    }
    return result;
  }

  _handle(msg, result) {
    if (msg === null || typeof msg !== 'object') {
      throw new AdapterError('message must be an object');
    }
    const { type, channel, seq } = msg;
    if (typeof channel !== 'string' || channel.length === 0) {
      throw new AdapterError(`message ${type} requires a non-empty string channel`);
    }
    if (!Number.isInteger(seq) || seq < 0) {
      throw new AdapterError(`message on ${channel} requires a non-negative integer seq`);
    }
    const s = this._state(channel);

    // Already recorded source message: duplicate delivery, ignored (no rewrite).
    if (s.ledger.has(seq)) {
      const step = this._baseStep(msg, s, 'duplicate-ignored');
      result.ignored.push({ channel, seq, reason: 'duplicate sequence number' });
      return step;
    }

    // Sequence gap: suspend until every earlier sequence has arrived.
    if (seq > s.nextSeq) {
      s.pending.set(seq, msg);
      const step = this._baseStep(msg, s, 'suspended');
      step.note = `waiting for ${s.nextSeq}..${seq - 1}`;
      result.suspended.push({ channel, seq });
      return step;
    }

    // seq < nextSeq and not in ledger means a conflicting reuse: never silently
    // overwrite history.
    if (seq < s.nextSeq) {
      throw new AdapterError(
        `conflicting message seq ${seq} on ${channel}: ${s.nextSeq} expected next and seq is not in the ledger`,
      );
    }

    const step = this._dispatch(msg, s, result);
    s.ledger.set(seq, step.record);
    s.nextSeq = seq + 1;
    this._drainPending(s, result);
    return step;
  }

  _dispatch(msg, s, result) {
    switch (msg.type) {
      case 'range':
        return this._handleRange(msg, s, result);
      case 'pulse':
        return this._handlePulse(msg, s, result);
      case 'reversal':
        return this._handleReversal(msg, s, result);
      default:
        throw new AdapterError(`unknown message type: ${String(msg.type)}`);
    }
  }

  _handleRange(msg, s, result) {
    const ratio = rat(msg.ratio); // throws on zero denominator / bad input
    const before = { ...s.exact };
    const oldRatio = s.ratio ? { ...s.ratio } : null;
    s.ratio = ratio;
    const step = this._baseStep(msg, s, 'range');
    step.record = {
      type: 'range',
      channel: msg.channel,
      seq: msg.seq,
      oldRatio,
      ratio: { ...ratio },
    };
    step.oldRatio = oldRatio;
    step.newRatio = { ...ratio };
    step.exactBefore = before;
    step.note = oldRatio
      ? 'ratio changed; previously accumulated physical quantity retained'
      : 'initial ratio set';
    // A range change emits nothing by itself.
    return step;
  }

  _handlePulse(msg, s, result) {
    if (!s.ratio) {
      throw new AdapterError(
        `pulse on ${msg.channel} before any ratio was set (send a range message first)`,
      );
    }
    if (!Number.isInteger(msg.pulses)) {
      throw new AdapterError(`pulse message ${msg.channel}#${msg.seq} needs integer pulses`);
    }
    const pulses = BigInt(msg.pulses);
    const ratio = { ...s.ratio }; // stamp the ratio in effect right now
    const exactBefore = { ...s.exact };
    const contribution = scaleInt(ratio, pulses);
    s.exact = add(s.exact, contribution);

    const emittedMsg = this._emitIfChanged(s, msg, result, {
      kind: 'pulse',
      ref: msg.seq,
    });

    const step = this._baseStep(msg, s, 'pulse');
    step.record = {
      type: 'pulse',
      channel: msg.channel,
      seq: msg.seq,
      pulses,
      ratio,
      reversed: false,
      reversalSeq: null,
    };
    step.exactBefore = exactBefore;
    step.contribution = { ...contribution };
    step.ratioUsed = ratio;
    step.emittedMessage = emittedMsg ? { ...emittedMsg } : null;
    return step;
  }

  _handleReversal(msg, s, result) {
    if (!Number.isInteger(msg.ref)) {
      throw new AdapterError(`reversal ${msg.channel}#${msg.seq} needs an integer ref`);
    }
    const original = s.ledger.get(msg.ref);
    if (!original || original.type !== 'pulse') {
      throw new AdapterError(
        `reversal ${msg.channel}#${msg.seq} references unknown pulse seq ${msg.ref}`,
      );
    }

    const exactBefore = { ...s.exact };

    if (original.reversed) {
      // Repeated reversal: idempotent no-op, nothing downstream is rewritten.
      const step = this._baseStep(msg, s, 'reversal-duplicate');
      step.record = {
        type: 'reversal',
        channel: msg.channel,
        seq: msg.seq,
        ref: msg.ref,
        effective: false,
      };
      step.exactBefore = exactBefore;
      step.ratioUsed = { ...original.ratio };
      step.adjustment = { n: 0n, d: 1n };
      step.emittedMessage = null;
      step.note = 'reversal repeated; net adjustment is zero';
      result.ignored.push({
        channel: msg.channel,
        seq: msg.seq,
        reason: 'duplicate reversal',
      });
      return step;
    }

    // Use the ratio captured when the original pulse was processed.
    const adjustment = negate(scaleInt(original.ratio, original.pulses));
    s.exact = add(s.exact, adjustment);
    original.reversed = true;
    original.reversalSeq = msg.seq;

    const emittedMsg = this._emitIfChanged(s, msg, result, {
      kind: 'reversal',
      ref: msg.ref,
    });

    const step = this._baseStep(msg, s, 'reversal');
    step.record = {
      type: 'reversal',
      channel: msg.channel,
      seq: msg.seq,
      ref: msg.ref,
      effective: true,
    };
    step.exactBefore = exactBefore;
    step.adjustment = { ...adjustment };
    step.ratioUsed = { ...original.ratio };
    step.emittedMessage = emittedMsg ? { ...emittedMsg } : null;
    step.note = 'reversal applied with the ratio stamped on the original pulse';
    return step;
  }

  // Downstream emits only the net integer adjustment. When rounding produces
  // the same cumulative as before (absorbed by the carried remainder), no
  // message is emitted and nothing previously sent is rewritten.
  _emitIfChanged(s, msg, result, meta) {
    const rounded = roundHalfEven(s.exact);
    const delta = rounded - s.emitted;
    if (delta === 0n) {
      return null;
    }
    const out = {
      id: `out-${++this._outSeq}`,
      channel: msg.channel,
      kind: meta.kind,
      sourceSeq: msg.seq,
      ref: meta.ref,
      delta, // signed net adjustment; downstream applies cumulative += delta
      cumulative: rounded,
    };
    s.emitted = rounded;
    this._out.push(out);
    result.emitted.push({ ...out });
    return out;
  }

  _drainPending(s, result) {
    while (s.pending.has(s.nextSeq)) {
      const msg = s.pending.get(s.nextSeq);
      s.pending.delete(s.nextSeq);
      const step = this._handle(msg, result);
      this._steps.push(step);
    }
  }

  _baseStep(msg, s, status) {
    return {
      status,
      type: msg.type,
      channel: msg.channel,
      seq: msg.seq,
      exact: { ...s.exact },
      emitted: s.emitted,
      remainingFraction: { ...remainder(s.exact) },
      roundedNow: roundHalfEven(s.exact),
      exactText: ratToString(s.exact),
      remainingText: ratToString(remainder(s.exact)),
    };
  }

  // Convenience for tests/reports: a compact human-readable per-step table.
  renderTrace() {
    return this._steps.map((st) => {
      const head = `[${st.channel}#${st.seq} ${st.type}${st.status !== st.type ? `:${st.status}` : ''}]`;
      return `${head.padEnd(34)} source=${st.exactText.padStart(8)}  downstream=${String(st.emitted).padStart(5)}  remainder=${st.remainingText.padStart(8)}`;
    });
  }
}

// Re-export the rational helpers so consumers only need the adapter module.
export { rat, add, scaleInt, roundHalfEven, remainder, ratToString };
