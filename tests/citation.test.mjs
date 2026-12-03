import { test } from 'node:test';
import assert from 'node:assert/strict';

import { createCitation } from '../src/lib/citation.mjs';
import { buildDocument } from '../src/lib/document.mjs';

const sampleTree = {
  type: 'doc',
  children: [
    { type: 'p', id: 'p1', text: 'The contract states ' },
    { type: 'p', id: 'p2', text: 'payment is due' },
    { type: 'p', id: 'p3', text: ' on Friday.' },
  ],
};

test('sealing records digest, normalized offsets, quote and both contexts', () => {
  const citation = createCitation(
    sampleTree,
    { path: [0, 1], start: 0, end: 14 },
    { contextLength: 8 },
  );
  assert.equal(citation.quote.text, 'payment is due');
  assert.equal(citation.quote.length, 14);
  assert.equal(citation.context.left, ' states ');
  assert.equal(citation.context.right, ' on Frid');
  assert.equal(citation.offsets.offsetUnit, 'code_point');
  assert.match(citation.offsets.normalization, /NFC/);
  assert.equal(citation.documentDigest.algorithm, 'sha256');
  assert.ok(citation.sealedSegments.length >= 1);

  // Offsets point at the quote inside the folded full text.
  const doc = buildDocument(sampleTree);
  assert.equal(
    doc.foldedCodePoints
      .slice(citation.offsets.normalizedStart, citation.offsets.normalizedEnd)
      .join(''),
    citation.quote.text,
  );
});

test('sealed segments reconstruct the original characters verbatim', () => {
  const citation = createCitation(
    sampleTree,
    { startPath: [0, 0], startNodeOffset: 4, endPath: [0, 2], endNodeOffset: 4 },
    { contextLength: 5 },
  );
  const rebuilt = citation.sealedSegments.map((s) => s.text).join('');
  assert.equal(rebuilt, 'contract states payment is due on ');
  // The selection spans all three nodes.
  assert.deepEqual(citation.sealedSegments.map((s) => s.path.join('.')), [
    '0.0',
    '0.1',
    '0.2',
  ]);
});

test('sealing from a plain string supports linear offsets', () => {
  const text = 'alpha beta gamma';
  const citation = createCitation(text, { start: 6, end: 10 }, { contextLength: 3 });
  assert.equal(citation.quote.text, 'beta');
  assert.equal(citation.context.left, 'ha ');
  assert.equal(citation.context.right, ' ga');
  assert.equal(citation.sealedSegments[0].path.length, 1);
});

test('a selection splitting a combining mark is expanded to the whole cluster', () => {
  const mark = String.fromCodePoint(0x0301);
  const tree = {
    type: 'doc',
    children: [
      { type: 't', text: 'e' },
      { type: 't', text: mark },
      { type: 't', text: 'd' },
    ],
  };
  // End after the base 'e' but before the combining mark.
  const citation = createCitation(tree, { path: [0, 0], start: 0, end: 1 });
  assert.equal(citation.quote.text, 'é');
  assert.equal(citation.offsets.originalEnd, 2);
  assert.equal(citation.sealedSegments.length, 2);
});

test('sealing normalizes whitespace inside the selected range', () => {
  const citation = createCitation('a    b', { start: 0, end: 6 });
  assert.equal(citation.quote.text, 'a b');
  assert.equal(citation.offsets.normalizedEnd - citation.offsets.normalizedStart, 3);
});

test('unknown node path is rejected', () => {
  assert.throws(
    () => createCitation(sampleTree, { path: [9, 9], start: 0, end: 1 }),
    /unknown node path/,
  );
});
