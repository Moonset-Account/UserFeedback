import { test } from 'node:test';
import assert from 'node:assert/strict';
import { verifyCitation, parseQuoteSegments, ELLIPSIS } from '../src/index.mjs';

// ---------------------------------------------------------------------------
// Shared synthetic interview word stream.
// Speaker "A" (session S1) positions 0..9, speaker "B" (session S2) 10..14.
// ---------------------------------------------------------------------------
const stream = [
  { word: 'we', speaker: 'A', session: 'S1' },        // 0
  { word: 'were', speaker: 'A', session: 'S1' },      // 1
  { word: 'promised', speaker: 'A', session: 'S1' },  // 2
  { word: 'real', speaker: 'A', session: 'S1' },      // 3
  { word: 'support', speaker: 'A', session: 'S1' },   // 4
  { word: 'and', speaker: 'A', session: 'S1' },       // 5
  { word: 'we', speaker: 'A', session: 'S1' },        // 6 (repeated "we")
  { word: 'delivered', speaker: 'A', session: 'S1' }, // 7
  { word: 'real', speaker: 'A', session: 'S1' },      // 8 (repeated "real")
  { word: 'support', speaker: 'A', session: 'S1' },   // 9
  { word: 'we', speaker: 'B', session: 'S2' },        // 10 (same word, other speaker)
  { word: 'never', speaker: 'B', session: 'S2' },     // 11
  { word: 'agreed', speaker: 'B', session: 'S2' },    // 12
  { word: 'to', speaker: 'B', session: 'S2' },        // 13
  { word: 'that', speaker: 'B', session: 'S2' },      // 14
];

const fullAuthA = {
  id: 'auth-a', start: 0, end: 10, maxConsecutive: 10, maxUses: 5, speaker: 'A',
};
const fullAuthB = {
  id: 'auth-b', start: 10, end: 15, maxConsecutive: 5, maxUses: 5, speaker: 'B',
};

test('flat single-segment quote is traced word-by-word to one contiguous run', () => {
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    speaker: 'A',
    quote: ['real', 'support'],
  });

  assert.equal(result.ok, true);
  assert.equal(result.distinctAuthorizationCount, 1);
  assert.equal(result.candidates.length, 1);
  const candidate = result.candidates[0];
  assert.deepEqual(candidate.words, ['real', 'support']);
  assert.equal(candidate.streamStart, 3);
  assert.equal(candidate.streamEnd, 5);
  assert.deepEqual(
    candidate.evidence.map((e) => e.streamPosition),
    [3, 4],
  );
  assert.deepEqual(
    candidate.evidence.map((e) => e.quoteWord),
    ['real', 'support'],
  );
  assert.ok(candidate.evidence.every((e) => e.authorizationId === 'auth-a'));
  assert.ok(candidate.evidence.every((e) => e.session === 'S1'));
});

test('repeated words can fall back to another occurrence when the first one cannot continue', () => {
  // Quote "we delivered": occurrences of "we" for A are at 0 and 6. Only the
  // run starting at 6 is adjacent to "delivered" (7). Exhaustive search picks it.
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    speaker: 'A',
    quote: ['we', 'delivered'],
  });

  assert.equal(result.ok, true);
  assert.equal(result.candidates[0].streamStart, 6);
  assert.deepEqual(
    result.candidates[0].evidence.map((e) => e.streamPosition),
    [6, 7],
  );
});

test('speaker mismatch: same wording from another speaker is not accepted', () => {
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    speaker: 'A',
    quote: ['we', 'never'],
  });

  assert.equal(result.ok, false);
  assert.equal(result.furthest.segmentIndex, 0);
  // "we" matches A at positions 0/6, but "never" only exists for B -> prefix 1.
  assert.equal(result.furthest.offsetInSegment, 1);
  assert.equal(result.furthest.expectedWord, 'never');
  assert.ok(['no-matching-run', 'not-authorized'].includes(result.reason));
});

test('ellipsis allows skipping original text; segments stay strictly increasing', () => {
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    quote: [
      { type: 'text', speaker: 'A', words: ['we', 'were'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['delivered'] },
    ],
  });

  assert.equal(result.ok, true);
  const text = result.candidates.filter((c) => c.type === 'text');
  assert.equal(text[0].streamStart, 0);
  assert.equal(text[1].streamStart, 7);
  assert.ok(text[1].streamStart > text[0].streamEnd); // gap across ellipsis is fine
  assert.equal(result.candidates[1].type, 'ellipsis');
});

test('ellipsis may skip zero words: adjacent segments across an ellipsis are valid', () => {
  // "real"(3) then ellipsis then "support"(4): positions are adjacent (the next
  // segment starts exactly where the previous one ended), which an ellipsis is
  // allowed to reach by skipping nothing. maxUses must fund both segment draws.
  const auth = { id: 'a', start: 0, end: 10, maxConsecutive: 10, maxUses: 5 };
  const result = verifyCitation({
    stream,
    authorizations: [auth],
    quote: [
      { type: 'text', speaker: 'A', words: ['real'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['support'] },
    ],
  });

  assert.equal(result.ok, true);
  const text = result.candidates.filter((c) => c.type === 'text');
  assert.equal(text[0].streamStart, 3);
  assert.equal(text[1].streamStart, 4);
  assert.equal(text[0].streamEnd, text[1].streamStart); // adjacent, zero skipped words
});

test('segments may not overlap or go backwards even with an ellipsis', () => {
  // The second segment's only feasible run ends before/at the first segment's
  // end, so strict-increasing order cannot hold.
  const auth = { id: 'a', start: 0, end: 10, maxConsecutive: 10, maxUses: 5 };
  const result = verifyCitation({
    stream,
    authorizations: [auth],
    quote: [
      { type: 'text', speaker: 'A', words: ['promised', 'real', 'support'] }, // 2..4
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['we', 'were'] }, // only at 0..1 (too early)
    ],
  });
  assert.equal(result.ok, false);
  assert.equal(result.reason, 'position-order');
});

test('adjacent authorization fragments can be stitched inside one unbroken segment', () => {
  // Two adjacent authorizations, each capped at 2 consecutive words.
  // "real support and we" spans positions 3..6 (4 words) and must be covered by
  // two fragments joined at an adjacent boundary.
  const left = { id: 'left', start: 3, end: 5, maxConsecutive: 2, maxUses: 1 };
  const right = { id: 'right', start: 5, end: 7, maxConsecutive: 2, maxUses: 1 };

  const result = verifyCitation({
    stream,
    authorizations: [left, right],
    speaker: 'A',
    quote: ['real', 'support', 'and', 'we'],
  });

  assert.equal(result.ok, true);
  assert.equal(result.distinctAuthorizationCount, 2);
  const blocks = result.candidates[0].blocks;
  assert.equal(blocks.length, 2);
  assert.equal(blocks[0].authId, 'left');
  assert.equal(blocks[1].authId, 'right');
  // Boundary is adjacent: end of first == start of second.
  assert.equal(blocks[0].streamEnd, blocks[1].streamStart);
  assert.deepEqual(
    result.candidates[0].evidence.map((e) => e.streamPosition),
    [3, 4, 5, 6],
  );
});

test('a gap inside a segment (no ellipsis) cannot be stitched', () => {
  // Positions 3..4 authorized and 7..8 authorized, gap at 5..6 not authorized.
  const left = { id: 'left', start: 3, end: 5, maxConsecutive: 2, maxUses: 1 };
  const right = { id: 'right', start: 7, end: 9, maxConsecutive: 2, maxUses: 1 };

  const result = verifyCitation({
    stream,
    authorizations: [left, right],
    speaker: 'A',
    quote: ['real', 'support', 'delivered', 'real'],
  });

  assert.equal(result.ok, false);
  // Matching run 3..6 exists but cannot be covered across the gap.
  assert.ok(result.furthest.quoteWordIndex >= 0);
  assert.ok(result.reasons.includes('not-authorized') || result.reasons.includes('no-matching-run'));
});

test('maxConsecutive forces a fragment switch and chooses the minimum auth count', () => {
  // Two adjacent authorizations, each limited to a single 2-word fragment
  // (maxConsecutive 2, maxUses 1). A 4-word run cannot be funded by either one
  // alone, so the minimum feasible distinct count is exactly 2, joined at an
  // adjacent boundary inside the one unbroken segment.
  const first = { id: 'first', start: 0, end: 2, maxConsecutive: 2, maxUses: 1 };
  const second = { id: 'second', start: 2, end: 4, maxConsecutive: 2, maxUses: 1 };

  const result = verifyCitation({
    stream,
    authorizations: [first, second],
    speaker: 'A',
    quote: ['we', 'were', 'promised', 'real'], // positions 0..3
  });

  assert.equal(result.ok, true);
  assert.equal(result.distinctAuthorizationCount, 2);
  // Every position must still map to an authorizing fragment.
  const positions = result.candidates[0].evidence.map((e) => e.streamPosition);
  assert.deepEqual(positions, [0, 1, 2, 3]);
  // No fragment exceeds the 2-word consecutive cap.
  const blocks = result.candidates[0].blocks;
  assert.ok(blocks.every((block) => block.length <= 2));
  // Adjacent fragment boundary at position 2.
  assert.equal(blocks[0].streamEnd, blocks[1].streamStart);
  assert.equal(blocks[1].streamStart, 2);
});

test('maxUses is enforced: reusing one authorization beyond its quota fails then backtracks', () => {
  // Two identical-word segments. A single authorization limited to 1 use can
  // only fund one; a second authorization covering the alternate run rescues it.
  const local = stream.map((entry) => ({ ...entry }));
  // Build "... support ... support ...": positions 4 and 9.
  const authFirst = { id: 'first', start: 3, end: 5, maxConsecutive: 2, maxUses: 1 };
  const authSecond = { id: 'second', start: 8, end: 10, maxConsecutive: 2, maxUses: 1 };

  const ok = verifyCitation({
    stream: local,
    authorizations: [authFirst, authSecond],
    quote: [
      { type: 'text', speaker: 'A', words: ['real', 'support'] }, // 3..4 or 8..9
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['real', 'support'] },
    ],
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.distinctAuthorizationCount, 2);
  const used = Object.fromEntries(ok.authorizationsUsed.map((u) => [u.id, u.uses]));
  assert.deepEqual(used, { first: 1, second: 1 });

  // A single authorization that covers BOTH runs but can be drawn on only once.
  // The second segment is positionally feasible (the later run is authorized),
  // yet the quota blocks it -> pure authorization-limit path.
  const singleUse = { id: 'once', start: 3, end: 10, maxConsecutive: 2, maxUses: 1 };
  const blocked = verifyCitation({
    stream: local,
    authorizations: [singleUse],
    quote: [
      { type: 'text', speaker: 'A', words: ['real', 'support'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['real', 'support'] },
    ],
  });
  assert.equal(blocked.ok, false);
  assert.equal(blocked.furthest.segmentIndex, 2);
  assert.ok(blocked.reasons.includes('authorization-limit'));
});

test('a single authorization can supply multiple blocks in one segment but counts as one use', () => {
  // One authorization covers the whole run but caps each contiguous fragment at
  // 2 words. A 4-word run is split into two blocks of the SAME authorization;
  // maxUses counts segment-fragment draws, and one segment drawing twice still
  // counts as a single use.
  const only = { id: 'only', start: 0, end: 4, maxConsecutive: 2, maxUses: 1 };
  const result = verifyCitation({
    stream,
    authorizations: [only],
    speaker: 'A',
    quote: ['we', 'were', 'promised', 'real'], // 0..3
  });

  assert.equal(result.ok, true);
  assert.equal(result.distinctAuthorizationCount, 1);
  assert.equal(result.candidates[0].blocks.length, 2);
  assert.deepEqual(result.authorizationsUsed, [{ id: 'only', uses: 1 }]);
});

test('deep failure still surfaces the authorization-limit reason at the blocking segment', () => {
  // First segment consumes the only single-use authorization; a later segment
  // has an otherwise-valid authorized run but cannot be funded.
  const once = { id: 'once', start: 0, end: 10, maxConsecutive: 10, maxUses: 1 };
  const result = verifyCitation({
    stream,
    authorizations: [once],
    quote: [
      { type: 'text', speaker: 'A', words: ['we', 'were'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['promised'] },
    ],
  });
  assert.equal(result.ok, false);
  assert.ok(result.reasons.includes('authorization-limit'));
  assert.equal(result.furthest.segmentIndex, 2);
});

test('minimum authorization count: prefers one shared authorization over two', () => {
  // Two segments that could each use a dedicated auth, but a shared broad auth
  // covers both. The minimum distinct count is 1.
  const shared = { id: 'shared', start: 0, end: 10, maxConsecutive: 10, maxUses: 5 };
  const dedicated1 = { id: 'd1', start: 0, end: 2, maxConsecutive: 2, maxUses: 5 };
  const dedicated2 = { id: 'd2', start: 7, end: 8, maxConsecutive: 1, maxUses: 5 };

  const result = verifyCitation({
    stream,
    authorizations: [dedicated1, dedicated2, shared],
    quote: [
      { type: 'text', speaker: 'A', words: ['we', 'were'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['delivered'] },
    ],
  });

  assert.equal(result.ok, true);
  assert.equal(result.distinctAuthorizationCount, 1);
  assert.deepEqual(result.authorizationsUsed.map((u) => u.id), ['shared']);
});

test('interleaved occurrence backtracking: an early run is abandoned when it blocks continuation', () => {
  // Repeated phrase "real support" for A at 3..4 AND 8..9. The middle segment
  // "and we" only exists at 5..6. Coverage/quotas force combining the early
  // occurrence, the middle run, and the LATE repeated occurrence while keeping
  // original positions strictly increasing across the ellipses.
  const authEarly = { id: 'early', start: 3, end: 7, maxConsecutive: 4, maxUses: 2 };
  const authLate = { id: 'late', start: 8, end: 10, maxConsecutive: 2, maxUses: 1 };
  const result = verifyCitation({
    stream,
    authorizations: [authEarly, authLate],
    quote: [
      { type: 'text', speaker: 'A', words: ['real', 'support'] }, // 3..4
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['and', 'we'] }, // 5..6
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['real', 'support'] }, // 8..9
    ],
  });

  assert.equal(result.ok, true);
  const text = result.candidates.filter((c) => c.type === 'text');
  assert.equal(text[0].streamStart, 3);
  assert.equal(text[1].streamStart, 5);
  assert.equal(text[2].streamStart, 8);
  assert.ok(text[0].streamEnd <= text[1].streamStart);
  assert.ok(text[1].streamEnd <= text[2].streamStart);
  const used = Object.fromEntries(result.authorizationsUsed.map((u) => [u.id, u.uses]));
  assert.deepEqual(used, { early: 2, late: 1 });
});

test('failure marks the furthest position that could not be continued', () => {
  // First segment valid, second references a nonexistent phrase.
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    quote: [
      { type: 'text', speaker: 'A', words: ['we', 'were'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'A', words: ['nonexistent', 'phrase'] },
    ],
  });

  assert.equal(result.ok, false);
  assert.equal(result.furthest.segmentIndex, 2);
  assert.equal(result.furthest.offsetInSegment, 0);
  assert.equal(result.furthest.expectedWord, 'nonexistent');
  // First two quote words were provable, so the furthest index is at least 2.
  assert.ok(result.furthest.quoteWordIndex >= 2);
});

test('partial-prefix failure reports how far the stream actually agrees', () => {
  // "we were promised maybe": prefix "we were promised" exists (0..2), "maybe" absent.
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    speaker: 'A',
    quote: ['we', 'were', 'promised', 'maybe'],
  });

  assert.equal(result.ok, false);
  assert.equal(result.furthest.offsetInSegment, 3);
  assert.equal(result.furthest.expectedWord, 'maybe');
  assert.equal(result.furthest.quoteWordIndex, 3);
});

test('boundary: empty quotation succeeds without consuming any authorization', () => {
  const result = verifyCitation({ stream, authorizations: [fullAuthA], quote: [] });
  assert.equal(result.ok, true);
  assert.equal(result.distinctAuthorizationCount, 0);
  assert.equal(result.totalUses, 0);
  assert.deepEqual(result.candidates, []);
});

test('boundary: ellipsis-only quotation succeeds with no text evidence', () => {
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    quote: [{ type: 'ellipsis' }],
  });
  assert.equal(result.ok, true);
  assert.equal(result.candidates[0].type, 'ellipsis');
  assert.equal(result.distinctAuthorizationCount, 0);
});

test('boundary: empty text segment is rejected explicitly', () => {
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA],
    quote: [{ type: 'text', speaker: 'A', words: [] }],
  });
  assert.equal(result.ok, false);
  assert.equal(result.reason, 'empty-segment');
});

test('boundary: word outside every authorization cannot be proven', () => {
  // Authorize only positions 0..2; quote needs position 3 too.
  const partial = { id: 'partial', start: 0, end: 3, maxConsecutive: 3, maxUses: 1 };
  const result = verifyCitation({
    stream,
    authorizations: [partial],
    speaker: 'A',
    quote: ['we', 'were', 'promised', 'real'],
  });
  assert.equal(result.ok, false);
  assert.ok(
    result.reasons.includes('not-authorized') || result.reasons.includes('no-matching-run'),
  );
});

test('multi-session evidence carries session through to every word credential', () => {
  const result = verifyCitation({
    stream,
    authorizations: [fullAuthA, fullAuthB],
    quote: [
      { type: 'text', speaker: 'A', words: ['support'] },
      { type: 'ellipsis' },
      { type: 'text', speaker: 'B', words: ['agreed'] },
    ],
  });
  assert.equal(result.ok, true);
  const text = result.candidates.filter((c) => c.type === 'text');
  assert.equal(text[0].evidence[0].session, 'S1');
  assert.equal(text[1].evidence[0].session, 'S2');
  assert.equal(text[0].speaker, 'A');
  assert.equal(text[1].speaker, 'B');
});

test('parseQuoteSegments normalizes flat and structured inputs and ellipsis shorthand', () => {
  assert.deepEqual(parseQuoteSegments(['a', 'b']), [
    { type: 'text', words: ['a', 'b'] },
  ]);

  const structured = parseQuoteSegments([
    { type: 'text', speaker: 'A', words: ['a'] },
    { words: [ELLIPSIS] },
    { type: 'ellipsis' },
  ]);
  assert.equal(structured[0].speaker, 'A');
  assert.equal(structured[1].type, 'ellipsis');
  assert.equal(structured[2].type, 'ellipsis');
});

test('validation: malformed authorization ranges and bad inputs throw TypeError', () => {
  assert.throws(
    () =>
      verifyCitation({
        stream,
        authorizations: [{ id: 'bad', start: 5, end: 2, maxConsecutive: 1, maxUses: 1 }],
        speaker: 'A',
        quote: ['we'],
      }),
    TypeError,
  );
  assert.throws(
    () =>
      verifyCitation({
        stream,
        authorizations: [{ id: 'bad', start: 0, end: 99, maxConsecutive: 1, maxUses: 1 }],
        speaker: 'A',
        quote: ['we'],
      }),
    TypeError,
  );
  assert.throws(
    () =>
      verifyCitation({
        stream,
        authorizations: [fullAuthA, fullAuthA],
        speaker: 'A',
        quote: ['we'],
      }),
    TypeError,
  );
});
