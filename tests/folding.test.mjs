import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  buildFolding,
  foldedRangeToOriginal,
  expandOriginalRangeToGroups,
  originalBoundaryToFolded,
  splitStarterGroups,
} from '../src/lib/folding.mjs';
import { toCodePoints } from '../src/lib/unicode.mjs';

const NFD = (s) => s.normalize('NFD');

test('NFC canonical equivalence folds NFD and NFC to the same text', () => {
  const nfc = 'Café';
  const nfd = NFD(nfc); // e + combining acute
  assert.notEqual(nfc, nfd);
  const f1 = buildFolding(nfc);
  const f2 = buildFolding(nfd);
  assert.equal(f1.foldedText, f2.foldedText);
  assert.equal(f1.foldedText, 'Café');
});

test('continuous whitespace (mixed) folds to one ASCII space', () => {
  const tab = '\t';
  const nbsp = String.fromCodePoint(0x00a0);
  const ideo = String.fromCodePoint(0x3000);
  const folded = buildFolding(`a${tab}${nbsp}${ideo}b`).foldedText;
  assert.equal(folded, 'a b');
});

test('single spaces are preserved and leading/trailing spaces survive', () => {
  assert.equal(buildFolding('a b c').foldedText, 'a b c');
  assert.equal(buildFolding('  edge  ').foldedText, ' edge ');
});

test('folded offsets map back to every original code point of the range', () => {
  // 'e' + combining acute, split NFC group: the cluster occupies two
  // original code points but one folded code point.
  const text = NFD('Café x');
  const folding = buildFolding(text);
  assert.equal(folding.originalLength, 7); // C a f e U+0301 space x
  assert.equal(folding.foldedLength, 6); // C a f e' space x
  const back = foldedRangeToOriginal(folding, 0, 4);
  assert.equal(back.origStart, 0);
  assert.equal(back.origEnd, 5); // includes the combining mark
  assert.equal(
    toCodePoints(text).slice(back.origStart, back.origEnd).join('').normalize('NFC'),
    'Café',
  );
});

test('a selection boundary cutting a combining cluster is expanded outward', () => {
  const text = NFD('abéd'); // a b e U+0301 d
  const folding = buildFolding(text);
  // Cut between the base letter e (index 2) and its mark (index 3).
  const expanded = expandOriginalRangeToGroups(folding, 0, 3);
  assert.equal(expanded.origEnd, 4);
  const foldedStart = originalBoundaryToFolded(folding, expanded.origStart, 'start');
  const foldedEnd = originalBoundaryToFolded(folding, expanded.origEnd, 'end');
  assert.equal(folding.foldedCodePoints.slice(foldedStart, foldedEnd).join(''), 'abé');
});

test('emoji and supplementary characters count as one code point', () => {
  const emoji = String.fromCodePoint(0x1f600);
  const folding = buildFolding(`a${emoji}b`);
  assert.equal(folding.originalLength, 3);
  assert.equal(folding.foldedLength, 3);
  assert.equal(folding.foldedCodePoints[1], emoji);
});

test('Hangul jamo run composes as one aligned group', () => {
  const ga = String.fromCodePoint(0xac00); // 가
  const jamo = NFD(ga); // U+1100 U+1161
  assert.ok(jamo.length > ga.length);
  const folding = buildFolding(jamo);
  assert.equal(folding.foldedText, ga);
  assert.equal(folding.groups.length, 1);
  assert.deepEqual(foldedRangeToOriginal(folding, 0, 1), {
    origStart: 0,
    origEnd: jamo.length,
  });
});

test('whitespace run covering several groups maps all its code points', () => {
  const folding = buildFolding('a   b');
  const wsGroup = folding.groups.find((g) => g.whitespace);
  assert.ok(wsGroup);
  assert.equal(wsGroup.origEnd - wsGroup.origStart, 3);
  assert.equal(wsGroup.foldedEnd - wsGroup.foldedStart, 1);
  const back = foldedRangeToOriginal(folding, wsGroup.foldedStart, wsGroup.foldedEnd);
  assert.equal(back.origStart, 1);
  assert.equal(back.origEnd, 4);
});

test('splitStarterGroups keeps leading combining marks in their own group', () => {
  const mark = String.fromCodePoint(0x0301);
  const groups = splitStarterGroups(toCodePoints(`${mark}a`));
  assert.equal(groups.length, 2);
  assert.deepEqual(groups[0], [0]);
});
