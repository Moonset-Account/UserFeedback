import { test } from 'node:test';
import assert from 'node:assert/strict';

import { createCitation } from '../src/lib/citation.mjs';
import { locateCitation } from '../src/lib/locator.mjs';
import { buildFolding } from '../src/lib/folding.mjs';

test('whitespace spanning a node boundary folds into one space', () => {
  // The trailing space of node 1 and leading space of node 2 are adjacent
  // in the linearized text and must collapse to a single folded space.
  const tree = {
    type: 'doc',
    children: [
      { type: 't', text: 'word   ' },
      { type: 't', text: '   next' },
    ],
  };
  const folding = buildFolding(tree.children.map((n) => n.text).join(''));
  assert.equal(folding.foldedText, 'word next');
  const citation = createCitation(tree, { start: 0, end: 4 });
  assert.equal(citation.quote.text, 'word');
  const result = locateCitation(citation, {
    type: 'doc',
    children: [{ type: 't', text: 'word next' }],
  });
  assert.equal(result.confirmed.length, 1);
});

test('cross-version quote keeps full context score when surrounding spaces are compressed', () => {
  const archived = {
    type: 'doc',
    children: [
      { type: 'p', text: 'prefix words ' },
      { type: 'p', text: 'NEEDLE' },
      { type: 'p', text: ' suffix words' },
    ],
  };
  const citation = createCitation(
    archived,
    { path: [0, 1], start: 0, end: 6 },
    { contextLength: 13 },
  );
  // A genuine later version: extra word changes the digest, while runs of
  // spaces around the surviving quote are compressed.
  const edited = {
    type: 'doc',
    children: [{ type: 'p', text: 'prefix words  NEEDLE   suffix words extra' }],
  };
  const result = locateCitation(citation, edited);
  assert.equal(result.versionRelation, 'cross-version');
  const match = result.confirmed[0];
  assert.equal(match.quoteText, 'NEEDLE');
  assert.equal(match.scoring.leftContextMatched, citation.context.left.length);
  assert.equal(match.scoring.rightContextMatched, citation.context.right.length);
});

test('a zero-width deletion gap is framed on an existing node boundary', () => {
  const archived = {
    type: 'doc',
    children: [
      { type: 'p', text: 'before marker ' },
      { type: 'p', text: 'REDACTED QUOTE' },
      { type: 'p', text: ' after marker' },
    ],
  };
  const citation = createCitation(
    archived,
    { path: [0, 1], start: 0, end: 15 },
    { contextLength: 14 },
  );
  const edited = {
    type: 'doc',
    children: [{ type: 'p', text: 'before marker  after marker' }],
  };
  const result = locateCitation(citation, edited);
  assert.equal(result.missing[0].status, 'context-only-gap');
  assert.equal(result.missing[0].gapSize, 0);
  // A zero-width frame still carries a node path and equal node offsets.
  const seg = result.missing[0].framed.segments[0];
  assert.equal(seg.nodeStart, seg.nodeEnd);
  assert.equal(seg.text, '');
});

test('multiple surviving context pairs produce tied context-only gaps', () => {
  // Quote sits between two stable outer phrases used as both side contexts.
  const archived = 'leftanchor STARTQUOTE ENDQUOTE rightanchor';
  const quoteStart = archived.indexOf('STARTQUOTE');
  const citation = createCitation(
    archived,
    { start: quoteStart, end: archived.indexOf(' rightanchor') },
    { contextLength: 11 },
  );
  assert.equal(citation.context.left, 'leftanchor ');
  assert.equal(citation.context.right, ' rightancho');

  // The identical surviving context pair appears twice, quote removed.
  const edited =
    'leftanchor  rightanchor padding leftanchor  rightanchor';
  const result = locateCitation(citation, edited);
  assert.ok(result.missing.length >= 2);
  assert.ok(result.missing.every((m) => m.status === 'context-only-gap'));
  const scores = new Set(result.missing.map((m) => m.scoring.contextScore));
  assert.equal(scores.size, 1);
});

test('maxGap boundary: remnant just inside the window is found, beyond it is missing', () => {
  const archived = {
    type: 'doc',
    children: [
      { type: 'p', text: 'keep left ' },
      { type: 'p', text: 'quoted body' },
      { type: 'p', text: ' keep right' },
    ],
  };
  const citation = createCitation(
    archived,
    { path: [0, 1], start: 0, end: 11 },
    { contextLength: 10 },
  );
  const inside = locateCitation(
    citation,
    { type: 'doc', children: [{ type: 'p', text: 'keep left AB keep right' }] },
    { maxGap: 3 },
  );
  assert.equal(inside.missing[0].status, 'context-only-gap');

  const outside = locateCitation(
    citation,
    { type: 'doc', children: [{ type: 'p', text: 'keep left ABCDEFGH keep right' }] },
    { maxGap: 3 },
  );
  assert.equal(outside.missing[0].status, 'missing');
});

test('every reported full-quote match frames exact original characters', () => {
  const archived = 'sealed version says needle exactly once here';
  const citation = createCitation(
    archived,
    { start: archived.indexOf('needle'), end: archived.indexOf('needle') + 6 },
    { contextLength: 8 },
  );
  const targetTree = {
    type: 'doc',
    children: [
      { type: 'a', text: 'edited lead needle ' },
      { type: 'b', text: 'needle tail needle' },
    ],
  };
  const result = locateCitation(citation, targetTree);
  const all = [...result.confirmed, ...result.candidates];
  assert.ok(all.length >= 2);
  for (const match of all) {
    assert.equal(match.segments.map((s) => s.text).join(''), 'needle');
    for (const seg of match.segments) {
      assert.ok(seg.nodeEnd >= seg.nodeStart);
      assert.equal(
        Array.from(
          targetTree.children.find((n) => n.type === seg.nodeType).text,
        ).slice(seg.nodeStart, seg.nodeEnd).join(''),
        seg.text,
      );
    }
  }
});
