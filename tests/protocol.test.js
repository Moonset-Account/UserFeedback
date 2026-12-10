import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  encodeFrame,
  decodePacket,
  utf8ByteLength,
  MAX_PACKET_BYTES,
  MAX_ABS_VALUE,
  ProtocolError,
} from '../src/protocol.js';

const extreme = { min: -MAX_ABS_VALUE, max: MAX_ABS_VALUE, last: 0 };
// Widest legal spelling: min and last both take the 8-byte "-9999999".
const widest = { min: -MAX_ABS_VALUE, max: MAX_ABS_VALUE, last: -MAX_ABS_VALUE };

test('encode/decode round-trips a normal frame', () => {
  const left = { min: -12, max: 34, last: 0 };
  const right = { min: -8, max: 15, last: 0 };
  const packet = encodeFrame(left, right);
  const decoded = decodePacket(packet);
  assert.deepEqual(decoded.left, left);
  assert.deepEqual(decoded.right, right);
  assert.equal(decoded.byteLength, utf8ByteLength(packet));
});

test('worst-case packet stays within 64 UTF-8 bytes', () => {
  const packet = encodeFrame(widest, widest);
  assert.ok(utf8ByteLength(packet) <= MAX_PACKET_BYTES, packet);
  assert.equal(utf8ByteLength(packet), 58);
  assert.equal(encodeFrame(extreme, extreme).length, 44);
});

test('range and consistency violations are rejected before encoding', () => {
  assert.throws(
    () => encodeFrame({ min: 0, max: 10, last: 0 }, { min: 0, max: MAX_ABS_VALUE + 1, last: 0 }),
    ProtocolError,
  );
  assert.throws(() => encodeFrame({ min: 5, max: 1, last: 1 }, { min: 0, max: 1, last: 0 }), ProtocolError);
  assert.throws(() => encodeFrame({ min: 0, max: 1, last: 7 }, { min: 0, max: 1, last: 0 }), ProtocolError);
  assert.throws(() => encodeFrame({ min: 0, max: 1.5, last: 0 }, { min: 0, max: 1, last: 0 }), ProtocolError);
});

test('decode rejects malformed, non-canonical and over-long packets', () => {
  assert.throws(() => decodePacket('M1|L:1,2,1|R:0,0,0;x'), ProtocolError);
  assert.throws(() => decodePacket('L:1,2,1|R:0,0,0'), ProtocolError);
  assert.throws(() => decodePacket('M1|L:007,9,1|R:0,0,0'), ProtocolError);
  assert.throws(() => decodePacket('M1|L:-0,9,1|R:0,0,0'), ProtocolError);
  assert.throws(() => decodePacket('M1|L:0,1,2|R:0,1,0'), ProtocolError); // last outside
  assert.throws(() => decodePacket('M1|L:' + 'x'.repeat(70)), ProtocolError); // > 64 bytes
});

test('decoded packet re-encodes to the same string (wire identity)', () => {
  const packet = encodeFrame({ min: -70, max: 412, last: 0 }, { min: -3, max: 9, last: 0 });
  const decoded = decodePacket(packet);
  assert.equal(encodeFrame(decoded.left, decoded.right), packet);
});
