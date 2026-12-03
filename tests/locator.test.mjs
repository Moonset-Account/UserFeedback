import { test } from 'node:test';
import assert from 'node:assert/strict';

import { createCitation } from '../src/lib/citation.mjs';
import { locateCitation } from '../src/lib/locator.mjs';

const archivedTree = {
  type: 'doc',
  children: [
    { type: 'p', id: 'p1', text: 'The contract states ' },
    { type: 'p', id: 'p2', text: 'payment is due' },
    { type: 'p', id: 'p3', text: ' on Friday.' },
  ],
};

function seal(selection, options = {}) {
  return createCitation(archivedTree, selection, { contextLength: 20, ...options });
}

test('same version, different chunking: confirmed via sealed offsets and framed node by node', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  const rechunked = {
    type: 'doc',
    children: [
      { type: 'h', text: 'The contract ' },
      { type: 'b', text: 'states payment is due on ' },
      { type: 'b', text: 'Friday.' },
    ],
  };
  const result = locateCitation(citation, rechunked);
  assert.equal(result.versionRelation, 'same-version');
  assert.equal(result.confirmed.length, 1);
  assert.equal(result.candidates.length, 0);
  assert.equal(result.missing.length, 0);

  const match = result.confirmed[0];
  assert.equal(match.status, 'confirmed');
  assert.equal(match.quoteText, 'payment is due');
  assert.equal(match.scoring.basis, 'sealed-offsets');
  // Framed segments rebuild the exact original characters.
  assert.equal(match.segments.map((s) => s.text).join(''), 'payment is due');
  // The match crosses the new chunk boundary (middle node).
  assert.ok(match.segments.length >= 1);
  assert.ok(match.segments.every((s) => Array.isArray(s.path) && 'nodeStart' in s));
  // The sealed digest is reported on the envelope.
  assert.deepEqual(result.digestUsed, citation.documentDigest);
});

test('same version located against a plain linear string', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  const result = locateCitation(citation, 'The contract states payment is due on Friday.');
  assert.equal(result.versionRelation, 'same-version');
  assert.equal(result.confirmed[0].quoteText, 'payment is due');
});

test('cross version, unique full quote: confirmed with context score', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  const edited = {
    type: 'doc',
    children: [
      {
        type: 'p',
        text: 'The agreement states payment is due on Monday; see appendix.',
      },
    ],
  };
  const result = locateCitation(citation, edited);
  assert.equal(result.versionRelation, 'cross-version');
  assert.equal(result.confirmed.length, 1);
  const match = result.confirmed[0];
  assert.equal(match.scoring.basis, 'full-quote');
  assert.ok(match.scoring.leftContextMatched > 0);
  assert.ok(match.scoring.rightContextMatched > 0);
  assert.equal(
    match.scoring.contextScore,
    match.scoring.leftContextMatched + match.scoring.rightContextMatched,
  );
  assert.equal(match.segments.map((s) => s.text).join(''), 'payment is due');
});

test('repeated identical sentences with equivalent context: all tied positions listed', () => {
  const quote = 'the same sentence here.';
  // Seal from a distinct version so this is a genuine cross-version search.
  const archived = `archive prefix ${quote} archive suffix`;
  const citation = createCitation(archived, {
    start: archived.indexOf(quote),
    end: archived.indexOf(quote) + quote.length,
  }, { contextLength: 4 });

  // Every occurrence is wrapped in identical surrounding context, so the
  // continuous context score cannot distinguish them.
  const edited =
    `X ${quote} Y ` +
    `X ${quote} Y ` +
    `X ${quote} Y`;
  const result = locateCitation(citation, edited);
  assert.equal(result.versionRelation, 'cross-version');
  assert.equal(result.confirmed.length, 0);
  assert.equal(result.candidates.length, 3, 'all three occurrences must be tied');
  const scores = new Set(result.candidates.map((c) => c.scoring.contextScore));
  assert.equal(scores.size, 1, 'all candidates must share one top score');
  assert.ok(result.candidates.every((c) => c.status === 'ambiguous'));
  assert.ok(result.candidates.every((c) => c.quoteText === quote));
  // Distinct folded positions.
  const starts = new Set(result.candidates.map((c) => c.foldedStart));
  assert.equal(starts.size, result.candidates.length);
});

test('context scoring counts only continuously matching code points per side', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  // The character immediately before the quote differs from the sealed
  // left-context boundary, so the left score is zero; the right side matches.
  const edited = 'Totally unrelated prefix!payment is due on Friday.';
  const result = locateCitation(citation, edited);
  const match = result.confirmed[0] ?? result.candidates[0];
  assert.equal(match.scoring.leftContextMatched, 0);
  assert.equal(match.scoring.rightContextMatched, citation.context.right.length);
});

test('quote deleted, only contexts remain: reported as a context-only missing fact', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  const deleted = {
    type: 'doc',
    children: [{ type: 'p', text: 'The contract states  on Friday.' }],
  };
  const result = locateCitation(citation, deleted);
  assert.equal(result.confirmed.length, 0);
  assert.equal(result.candidates.length, 0);
  assert.equal(result.missing.length, 1);
  const gap = result.missing[0];
  assert.equal(gap.status, 'context-only-gap');
  assert.ok(gap.scoring.leftContextMatched > 0);
  assert.ok(gap.scoring.rightContextMatched > 0);
  assert.equal(
    gap.scoring.contextScore,
    gap.scoring.leftContextMatched + gap.scoring.rightContextMatched,
  );
  // The gap is framed in the target tree and the sealed digest is annotated.
  assert.ok(Array.isArray(gap.framed.segments));
  assert.deepEqual(gap.digestUsed, citation.documentDigest);
});

test('quote and contexts both gone: plain missing fact', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  const unrelated = { type: 'doc', children: [{ type: 'p', text: 'Something entirely different about inventory levels.' }] };
  const result = locateCitation(citation, unrelated);
  assert.equal(result.missing.length, 1);
  assert.equal(result.missing[0].status, 'missing');
  assert.equal(result.confirmed.length, 0);
  assert.equal(result.candidates.length, 0);
  assert.deepEqual(result.missing[0].digestUsed, citation.documentDigest);
});

test('combining character split across two nodes still frames the original cluster', () => {
  const mark = String.fromCodePoint(0x0301);
  const archived = {
    type: 'doc',
    children: [
      { type: 't', text: 'resume' },
      { type: 't', text: mark },
      { type: 't', text: ' now' },
    ],
  };
  // Select resume + accent (original offsets 0..7).
  const citation = createCitation(archived, {
    startPath: [0, 0],
    startNodeOffset: 0,
    endPath: [0, 1],
    endNodeOffset: 1,
  });
  assert.equal(citation.quote.text, `resum${'é'}`);

  // Same normalized content, re-chunked so the cluster sits in one node.
  const rechunked = {
    type: 'doc',
    children: [
      { type: 'x', text: 'resu' },
      { type: 'x', text: `m${'é'}` },
      { type: 'x', text: ' now' },
    ],
  };
  const result = locateCitation(citation, rechunked);
  assert.equal(result.confirmed.length, 1);
  const rebuilt = result.confirmed[0].segments.map((s) => s.text).join('');
  assert.equal(rebuilt.normalize('NFC'), `resum${'é'}`);
});

test('cross-version Unicode equivalence: NFD target matches NFC sealed quote', () => {
  const nfcText = 'Café opens at nine.';
  const citation = createCitation(nfcText, {
    start: 0,
    end: 'Café'.length,
  });
  const nfdTarget = {
    type: 'doc',
    children: [{ type: 'p', text: nfcText.replace('é', 'é') }],
  };
  // Folded text is identical -> same digest even though encoding differs.
  const result = locateCitation(citation, nfdTarget);
  assert.equal(result.versionRelation, 'same-version');
  assert.equal(result.confirmed[0].quoteText, 'Café');
});

test('emoji selection survives as a single code point across versions', () => {
  const emoji = String.fromCodePoint(0x1f600);
  const citation = createCitation(`sign ${emoji} appears`, {
    start: `sign `.length,
    end: `sign `.length + 1,
  });
  assert.equal(citation.quote.text, emoji);
  const result = locateCitation(
    citation,
    { type: 'doc', children: [{ type: 'p', text: `mark ${emoji} appears today` }] },
  );
  const match = result.confirmed[0] ?? result.candidates[0];
  assert.equal(match.quoteText, emoji);
  assert.equal(match.originalRange.end - match.originalRange.start, 1);
});

test('maxGap allows a short inserted remnant between surviving contexts', () => {
  const citation = seal({ path: [0, 1], start: 0, end: 14 });
  // Quote replaced by two letters, contexts otherwise intact.
  const edited = {
    type: 'doc',
    children: [{ type: 'p', text: 'The contract states XX on Friday.' }],
  };
  const strict = locateCitation(citation, edited, { maxGap: 0 });
  assert.equal(strict.missing[0]?.status ?? 'none', 'missing');
  const relaxed = locateCitation(citation, edited, { maxGap: 3 });
  assert.equal(relaxed.missing[0].status, 'context-only-gap');
  assert.ok(relaxed.missing[0].gapSize >= 2);
});
