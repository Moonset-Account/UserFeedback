// Compact wire format for the public plotting packet.
//
// One frame carries both level columns. To keep the inter-frame link small we
// do NOT forward the raw samples (17..37 integers per column); we forward the
// three values a visible frame must show: min, max (peak) and last.
//
//   M1|L:<min>,<max>,<last>|R:<min>,<max>,<last>
//
// The packet is pure ASCII, and its UTF-8 byte length is capped at 64 bytes.
// With values limited to +/-9,999,999 the worst-case packet is 60 bytes, so a
// valid summary always fits.

export const MAX_PACKET_BYTES = 64;
export const MAX_ABS_VALUE = 9_999_999;
export const PACKET_PREFIX = 'M1';

const SUMMARY_RE = /^M1\|L:(-?\d+),(-?\d+),(-?\d+)\|R:(-?\d+),(-?\d+),(-?\d+)$/;
const encoder = new TextEncoder();

export class ProtocolError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ProtocolError';
  }
}

export function utf8ByteLength(text) {
  return encoder.encode(text).length;
}

function assertValue(name, value) {
  if (!Number.isInteger(value)) {
    throw new ProtocolError(`${name} must be an integer, got ${String(value)}`);
  }
  if (Math.abs(value) > MAX_ABS_VALUE) {
    throw new ProtocolError(`${name} ${value} exceeds +/-${MAX_ABS_VALUE}`);
  }
}

function assertSummary(name, summary) {
  if (!summary || typeof summary !== 'object') {
    throw new ProtocolError(`${name} summary is missing`);
  }
  assertValue(`${name}.min`, summary.min);
  assertValue(`${name}.max`, summary.max);
  assertValue(`${name}.last`, summary.last);
  if (summary.min > summary.max) {
    throw new ProtocolError(`${name}.min (${summary.min}) is above max (${summary.max})`);
  }
  if (summary.last < summary.min || summary.last > summary.max) {
    throw new ProtocolError(
      `${name}.last (${summary.last}) is outside [${summary.min}, ${summary.max}]`
    );
  }
}

export function formatSummary(summary) {
  return `${summary.min},${summary.max},${summary.last}`;
}

/** Encode both columns into one plotting packet. Throws if it would exceed 64 bytes. */
export function encodeFrame(left, right) {
  assertSummary('left', left);
  assertSummary('right', right);

  const packet =
    `${PACKET_PREFIX}|L:${formatSummary(left)}|R:${formatSummary(right)}`;
  const bytes = utf8ByteLength(packet);
  if (bytes > MAX_PACKET_BYTES) {
    throw new ProtocolError(`packet is ${bytes} bytes, limit is ${MAX_PACKET_BYTES}`);
  }
  return packet;
}

/** Decode a plotting packet and verify it is canonical and within the byte budget. */
export function decodePacket(packet) {
  if (typeof packet !== 'string') {
    throw new ProtocolError('packet must be a string');
  }
  const bytes = utf8ByteLength(packet);
  if (bytes > MAX_PACKET_BYTES) {
    throw new ProtocolError(`packet is ${bytes} bytes, limit is ${MAX_PACKET_BYTES}`);
  }

  const match = SUMMARY_RE.exec(packet);
  if (!match) {
    throw new ProtocolError('packet does not match M1|L:min,max,last|R:min,max,last');
  }

  const numbers = match.slice(1, 7).map((raw) => {
    const value = Number(raw);
    if (!Number.isSafeInteger(value)) {
      throw new ProtocolError(`packet number ${raw} is not a safe integer`);
    }
    return value;
  });
  // Reject non-canonical spellings such as "007" or "-0" so encode/decode is a
  // stable identity for every packet on the wire.
  const canonical = `${numbers[0]},${numbers[1]},${numbers[2]}|${numbers[3]},${numbers[4]},${numbers[5]}`;
  if (packet !== `${PACKET_PREFIX}|L:${canonical.split('|')[0]}|R:${canonical.split('|')[1]}`) {
    throw new ProtocolError('packet numbers are not in canonical decimal form');
  }

  const left = { min: numbers[0], max: numbers[1], last: numbers[2] };
  const right = { min: numbers[3], max: numbers[4], last: numbers[5] };
  assertSummary('left', left);
  assertSummary('right', right);
  return { left, right, byteLength: bytes };
}
