import { test } from 'node:test';
import assert from 'node:assert/strict';

import { linearizeTree, segmentsForOrigRange } from '../src/lib/tree.mjs';
import { computeDigest, sameDigest } from '../src/lib/digest.mjs';
import { buildDocument } from '../src/lib/document.mjs';
import { createCitation } from '../src/lib/citation.mjs';
import { locateCitation } from '../src/lib/locator.mjs';

test('linearize concatenates node text depth-first pre-order', () => {
  const tree = {
    type: 'doc',
    children: [
      { type: 'p', id: 'a', text: 'one ' },
      {
        type: 'section',
        text: '',
        children: [{ type: 'span', id: 'b', text: 'two' }],
      },
      { type: 'p', id: 'c', text: ' three' },
    ],
  };
  const { text, segments, pathIndex } = linearizeTree(tree);
  assert.equal(text, 'one two three');
  assert.equal(segments.length, 3);
  assert.deepEqual(segments[1].path, [0, 1, 0]);
  assert.deepEqual(pathIndex.get('0.1.0'), { start: 4, end: 7 });
});

test('segmentsForOrigRange frames a range spanning multiple nodes', () => {
  const tree = {
    type: 'doc',
    children: [
      { type: 'p', text: 'alpha ' },
      { type: 'p', text: 'beta ' },
      { type: 'p', text: 'gamma' },
    ],
  };
  const { text, segments } = linearizeTree(tree);
  const start = text.indexOf('alpha ') + 3; // inside first node
  const end = text.indexOf('gamma') + 3; // inside third node
  const framed = segmentsForOrigRange(segments, start, end);
  assert.equal(framed.length, 3);
  assert.equal(framed.map((s) => s.text).join(''), text.slice(start, end));
  // First and last are partial, middle is whole.
  assert.equal(framed[0].text, 'ha ');
  assert.equal(framed[1].text, 'beta ');
  assert.equal(framed[2].text, 'gam');
});

test('a combining cluster split over two nodes is framed as two segments', () => {
  const mark = String.fromCodePoint(0x0301);
  const tree = {
    type: 'doc',
    children: [
      { type: 't', id: 'n1', text: `e` },
      { type: 't', id: 'n2', text: `${mark}` },
      { type: 't', id: 'n3', text: 'd' },
    ],
  };
  const doc = buildDocument(tree);
  // Select the full folded cluster e' which occupies original offsets 0..2.
  const framed = segmentsForOrigRange(doc.segments, 0, 2);
  assert.equal(framed.length, 2);
  assert.deepEqual(framed[0].path, [0, 0]);
  assert.deepEqual(framed[1].path, [0, 1]);
  assert.equal(
    framed.map((s) => s.text).join('').normalize('NFC'),
    'é',
  );
});

test('digest ignores chunking but changes when normalized text changes', () => {
  const plain = 'The contract states payment is due on Friday.';
  const treeA = { type: 'doc', children: [{ type: 'p', text: plain }] };
  const treeB = {
    type: 'doc',
    children: [
      { type: 'span', text: 'The contract states ' },
      { type: 'span', text: 'payment is due' },
      { type: 'span', text: ' on Friday.' },
    ],
  };
  const d1 = buildDocument(treeA);
  const d2 = buildDocument(treeB);
  assert.ok(sameDigest(d1.digest, d2.digest));

  const edited = buildDocument({
    type: 'doc',
    children: [{ type: 'p', text: 'The contract states payment is due on Monday.' }],
  });
  assert.ok(!sameDigest(d1.digest, edited.digest));
});

test('digest is stable over whitespace and Unicode normalization differences', () => {
  const d1 = buildDocument('Café   menu');
  const d2 = buildDocument('Café menu'.replace('é', 'é'));
  assert.ok(sameDigest(d1.digest, d2.digest));
  const { algorithm, value } = computeDigest('x');
  assert.equal(algorithm, 'sha256');
  assert.match(value, /^[0-9a-f]{64}$/);
});

test('an array of root nodes is linearized with root-indexed paths', () => {
  const forest = [
    { type: 'a', text: 'one ' },
    { type: 'b', children: [{ type: 'c', text: 'two ' }, { type: 'd', text: 'three' }] },
  ];
  const { text, segments } = linearizeTree(forest);
  assert.equal(text, 'one two three');
  assert.deepEqual(segments.map((s) => s.path.join('.')), ['0', '1.0', '1.1']);

  const citation = createCitation(forest, {
    startPath: [1, 0],
    startNodeOffset: 0,
    endPath: [1, 1],
    endNodeOffset: 5,
  });
  const result = locateCitation(citation, [{ type: 'x', text: 'one two three' }]);
  assert.equal(result.versionRelation, 'same-version');
  assert.equal(result.confirmed[0].segments.map((s) => s.text).join(''), 'two three');
});
