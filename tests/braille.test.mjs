import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  PLACEHOLDER_MASK,
  maskFromDots,
  glyphForMask,
  maskFromGlyph,
  defaultAlphabet,
} from '../index.js';

test('mask <-> Braille glyph round-trips for all 64 masks', () => {
  for (let mask = 0; mask <= 0x3f; mask += 1) {
    const glyph = glyphForMask(mask);
    assert.equal(glyph.codePointAt(0), 0x2800 + mask);
    assert.equal(maskFromGlyph(glyph), mask);
  }
});

test('maskFromDots follows dot n -> bit n-1', () => {
  assert.equal(maskFromDots([1]), 0x01); // a
  assert.equal(maskFromDots([1, 2]), 0x03); // b
  assert.equal(maskFromDots([1, 4]), 0x09); // c
  assert.equal(maskFromDots([1, 2, 3, 4, 5, 6]), PLACEHOLDER_MASK);
  assert.equal(glyphForMask(PLACEHOLDER_MASK), '⠿');
});

test('default alphabet encodes standard letter assignments', () => {
  assert.deepEqual(defaultAlphabet.encode('a'), [0x01]);
  assert.deepEqual(defaultAlphabet.encode('b'), [0x03]);
  assert.deepEqual(defaultAlphabet.encode('z'), [0x35]);
});

test('uppercase emits capital sign followed by the letter cell', () => {
  assert.deepEqual(defaultAlphabet.encode('A'), [0x20, 0x01]); // ⠠⠁
  assert.equal(defaultAlphabet.encode('A').map(glyphForMask).join(''), '⠠⠁');
});

test('digits emit number sign followed by a-j letter cell', () => {
  assert.deepEqual(defaultAlphabet.encode('1'), [0x3c, 0x01]); // ⠼⠁
  assert.deepEqual(defaultAlphabet.encode('0'), [0x3c, 0x1a]); // ⠼⠚
});

test('whitespace encodes a single blank cell', () => {
  assert.deepEqual(defaultAlphabet.encode(' '), [0x00]);
  assert.equal(glyphForMask(0x00), '⠀');
});

test('punctuation and CJK punctuation use fixed masks', () => {
  assert.deepEqual(defaultAlphabet.encode(','), [0x02]);
  assert.deepEqual(defaultAlphabet.encode('.'), [0x32]);
  assert.deepEqual(defaultAlphabet.encode('，'), [0x02]);
  assert.deepEqual(defaultAlphabet.encode('。'), [0x32]);
});

test('maskFromGlyph rejects non-Braille characters', () => {
  assert.throws(() => maskFromGlyph('a'), /Braille glyph/);
});
