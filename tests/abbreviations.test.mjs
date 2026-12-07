import { test } from 'node:test';
import assert from 'node:assert/strict';

import { AbbreviationTable, convertToBraille, glyphForMask } from '../index.js';

// Hand-picked cell masks used by synthetic abbreviation tables.
const CELL = {
  X: 0x01, // arbitrary marker cell
  Y: 0x02,
  Z: 0x04,
  A: 0x09, // c mask, used as a stable marker
};

test('plain text converts character by character with provenance ranges', () => {
  const result = convertToBraille('ab', []);
  assert.equal(result.cells.length, 2);
  assert.equal(result.glyphs, '⠁⠃'); // a=0x01, b=0x03
  assert.deepEqual(result.cells[0].source, { start: 0, end: 1 });
  assert.deepEqual(result.cells[1].source, { start: 1, end: 2 });
  assert.equal(result.cells[0].kind, 'character');
  assert.deepEqual(result.matches, []);
});

test('abbreviation replaces its whole pattern with the given cells', () => {
  const result = convertToBraille('go', [
    { pattern: 'go', cells: [CELL.X, CELL.Y] },
  ]);
  assert.equal(result.cells.length, 2);
  assert.deepEqual(result.glyphs.split('').map((ch) => ch.codePointAt(0) - 0x2800), [CELL.X, CELL.Y]);
  assert.equal(result.cells.every((c) => c.kind === 'abbreviation'), true);
  assert.deepEqual(result.cells[0].source, { start: 0, end: 2 });
  assert.deepEqual(result.cells[1].source, { start: 0, end: 2 });
  assert.deepEqual(result.matches[0], {
    pattern: 'go', start: 0, end: 2, cellStart: 0, cellEnd: 2,
  });
});

test('longest match wins when patterns overlap at the same position', () => {
  const table = [
    { pattern: 'plan', cells: [CELL.X] },
    { pattern: 'planning', cells: [CELL.Y, CELL.Z] },
  ];
  const result = convertToBraille('planning', table);
  // The 8-char pattern wins -> exactly its two cells, no per-letter fallback.
  assert.equal(result.cells.length, 2);
  assert.deepEqual(result.cells.map((c) => c.mask), [CELL.Y, CELL.Z]);
  assert.equal(result.matches.length, 1);
  assert.equal(result.matches[0].pattern, 'planning');
  assert.deepEqual([result.matches[0].start, result.matches[0].end], [0, 8]);
});

test('equal-length ties resolve by table insertion order', () => {
  const first = { pattern: 'ab', cells: [CELL.X] };
  const second = { pattern: 'ab', cells: [CELL.Y] };
  // Duplicate patterns are both registered; the first record wins the tie.
  const result = convertToBraille('ab', new AbbreviationTable([first, second]));
  assert.equal(result.cells[0].mask, CELL.X);
});

test('abbreviations can span words (patterns may contain spaces)', () => {
  const result = convertToBraille('to be', [
    { pattern: 'to be', cells: [CELL.A, CELL.X] },
  ]);
  // One contracted group of 2 cells covers all 5 source chars incl. the space.
  assert.equal(result.cells.length, 2);
  assert.equal(result.cells.every((c) => c.kind === 'abbreviation'), true);
  assert.deepEqual(result.cells[0].source, { start: 0, end: 5 });
  assert.equal(result.matches.length, 1);
});

test('punctuation ends an abbreviation match and is emitted itself', () => {
  const result = convertToBraille('ab,cd', [
    { pattern: 'ab', cells: [CELL.X] },
    { pattern: 'abcd', cells: [CELL.Y] }, // cannot span the comma
  ]);
  // 'ab' contracts (1 cell), ',' encoded (0x02), 'cd' each char (c=0x09,d=0x19)
  assert.equal(result.cells.length, 4);
  assert.equal(result.cells[0].kind, 'abbreviation');
  assert.equal(result.cells[0].mask, CELL.X);
  assert.equal(result.cells[1].kind, 'punctuation');
  assert.equal(result.cells[1].mask, 0x02);
  assert.deepEqual(result.cells[1].source, { start: 2, end: 3 });
  assert.deepEqual(result.cells.slice(2).map((c) => c.mask), [0x09, 0x19]);
});

test('a pattern that itself contains punctuation is never a valid match', () => {
  const result = convertToBraille('a,b', [
    { pattern: 'a,b', cells: [CELL.X] },
    { pattern: 'a', cells: [CELL.Y] },
  ]);
  // The punctuation-bearing long pattern is blocked; 'a' matches instead,
  // then the comma cell, then 'b'.
  assert.deepEqual(result.cells.map((c) => c.mask), [CELL.Y, 0x02, 0x03]);
  assert.equal(result.matches[0].pattern, 'a');
});

test('cross-word match cannot skip over punctuation between words', () => {
  const result = convertToBraille('hello, world', [
    { pattern: 'hello world', cells: [CELL.X] },
    { pattern: 'hello', cells: [CELL.Y] },
    { pattern: 'world', cells: [CELL.Z] },
  ]);
  const patterns = result.matches.map((m) => m.pattern);
  assert.deepEqual(patterns, ['hello', 'world']);
  // comma + space remain as their own cells between the two contractions
  const kinds = result.cells.map((c) => c.kind);
  assert.ok(kinds.includes('punctuation'));
  assert.ok(kinds.includes('space'));
});

test('matching restarts after a match consumes its span', () => {
  const result = convertToBraille('ab ab', [
    { pattern: 'ab', cells: [CELL.X] },
  ]);
  assert.equal(result.matches.length, 2);
  assert.deepEqual(result.matches.map((m) => [m.start, m.end]), [[0, 2], [3, 5]]);
  // middle space is its own blank cell
  assert.equal(result.cells[1].kind, 'space');
  assert.equal(result.cells[1].mask, 0x00);
});

test('table accepts braille glyph strings and replacement text specs', () => {
  const table = new AbbreviationTable([
    { pattern: 'g', braille: '⠿' },
    { pattern: 'h', text: 'ab' },
  ]);
  const g = convertToBraille('g', table);
  assert.equal(g.cells[0].mask, 0x3f);
  const h = convertToBraille('h', table);
  assert.deepEqual(h.cells.map((c) => c.mask), [0x01, 0x03]);
});

test('custom punctuation predicate can turn another character into a boundary', () => {
  const result = convertToBraille('a|b', [
    { pattern: 'a|b', cells: [CELL.X] },
  ], { isPunctuation: (ch) => ch === '|' });
  assert.equal(result.cells.length, 3); // a, |, b
  assert.equal(result.cells[1].kind, 'punctuation');
});

test('empty text yields an empty cell stream and glyph string', () => {
  const result = convertToBraille('', [{ pattern: 'x', cells: [1] }]);
  assert.deepEqual(result.cells, []);
  assert.equal(result.glyphs, '');
  assert.deepEqual(result.matches, []);
});

test('invalid table entries throw at construction', () => {
  assert.throws(() => new AbbreviationTable([{ pattern: '', cells: [1] }]), /non-empty/);
  assert.throws(() => new AbbreviationTable([{ pattern: 'x' }]), /needs cells/);
  assert.throws(() => convertToBraille('x', [{ pattern: 'x', cells: 1.5 }]), /Abbreviation cells must be/);
});

test('glyphs output is always valid Braille block characters', () => {
  const result = convertToBraille('Hello, world!', [
    { pattern: 'Hello', cells: [0x1b, 0x13] },
    { pattern: 'world', cells: [0x3a, 0x13] },
  ]);
  for (const ch of Array.from(result.glyphs)) {
    const cp = ch.codePointAt(0);
    assert.ok(cp >= 0x2800 && cp <= 0x28ff, `bad glyph ${ch}`);
  }
  assert.equal(typeof glyphForMask(0), 'string');
});
