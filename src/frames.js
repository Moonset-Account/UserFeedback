// Frame model and per-frame summarization.
//
// A frame is one burst from the device: 17..37 integer readings per column.
// The plotting link only gets min / max / last, computed as soon as a frame
// is complete, so a spike that the raw last sample hides is never lost.

import { MAX_ABS_VALUE } from './protocol.js';

export const MIN_FRAME_SAMPLES = 17;
export const MAX_FRAME_SAMPLES = 37;

export class FrameError extends Error {
  constructor(message) {
    super(message);
    this.name = 'FrameError';
  }
}

function validateColumn(name, samples) {
  if (!Array.isArray(samples)) {
    throw new FrameError(`${name} is not a sample array`);
  }
  const count = samples.length;
  if (count < MIN_FRAME_SAMPLES || count > MAX_FRAME_SAMPLES) {
    throw new FrameError(
      `${name} has ${count} samples; expected ${MIN_FRAME_SAMPLES}..${MAX_FRAME_SAMPLES}`
    );
  }
  for (let i = 0; i < count; i += 1) {
    const sample = samples[i];
    if (!Number.isInteger(sample)) {
      throw new FrameError(`${name}[${i}] is not an integer`);
    }
    if (Math.abs(sample) > MAX_ABS_VALUE) {
      throw new FrameError(`${name}[${i}] exceeds +/-${MAX_ABS_VALUE}`);
    }
  }
}

/**
 * Summarize one complete frame of both columns.
 * Returns { seq, left: {min,max,last}, right: {min,max,last}, counts }.
 */
export function summarizeFrame(frame) {
  if (!frame || typeof frame !== 'object') {
    throw new FrameError('frame is missing');
  }
  const { seq, left, right } = frame;
  if (!Number.isSafeInteger(seq) || seq < 0) {
    throw new FrameError(`seq must be a non-negative integer, got ${String(seq)}`);
  }
  validateColumn('left', left);
  validateColumn('right', right);

  const summary = (samples) => {
    let min = samples[0];
    let max = samples[0];
    for (let i = 1; i < samples.length; i += 1) {
      const value = samples[i];
      if (value < min) min = value;
      if (value > max) max = value;
    }
    return { min, max, last: samples[samples.length - 1] };
  };

  return {
    seq,
    left: summary(left),
    right: summary(right),
    counts: { left: left.length, right: right.length },
  };
}

/** True when a frame carries a full, valid sample burst for both columns. */
export function isCompleteFrame(frame) {
  try {
    summarizeFrame(frame);
    return true;
  } catch {
    return false;
  }
}
