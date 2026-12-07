import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
  mergeSymbols,
  tokenizeSpans,
  findCrossing,
  isBoundarySafe,
  normalizeRules,
} from '../index.js';

// Decode byte arrays produced for ASCII fixtures back to readable strings.
const text = (symbols) => symbols.map((s) => Buffer.from(s).toString('latin1'));

describe('ordered adjacent-pair merge engine', () => {
  test('input starts as individual bytes when no rule applies', () => {
    const result = mergeSymbols('abc', []);
    assert.deepEqual(result, [[97], [98], [99]]);
  });

  test('earlier rule in the ordered list has higher priority', () => {
    // [a,b] sits at priority 0 and [b,c] at priority 1; at "abc" both pairs
    // are applicable, so the left-position pair carrying the earlier rule wins.
    assert.deepEqual(text(mergeSymbols('abc', [['a', 'b'], ['b', 'c']])), ['ab', 'c']);
    assert.deepEqual(text(mergeSymbols('abc', [['b', 'c'], ['a', 'b']])), ['a', 'bc']);
  });

  test('a later rule can consume a symbol created by an earlier merge (cascade)', () => {
    const { nodes, events } = tokenizeSpans('abc', [['b', 'c'], ['a', 'bc']]);
    assert.deepEqual(text(nodes.map((n) => n.bytes)), ['abc']);
    assert.deepEqual(events.map((e) => e.ruleIndex), [0, 1]);
    assert.deepEqual(nodes[0].start, 0);
    assert.deepEqual(nodes[0].end, 3);
  });

  test('equal priority at multiple positions merges the leftmost occurrence first', () => {
    // "aaa": positions 0 and 1 both match rule [a,a] with the same priority.
    // Leftmost-first yields [aa, a]; a rightmost-first engine would yield [a, aa].
    assert.deepEqual(mergeSymbols('aaa', [['a', 'a']]), [[97, 97], [97]]);

    // "aaaa": leftmost single-step merges cascade into two "aa" symbols.
    const { nodes, events } = tokenizeSpans('aaaa', [['a', 'a']]);
    assert.deepEqual(nodes.map((n) => n.bytes), [[97, 97], [97, 97]]);
    assert.deepEqual(events.map((e) => e.pos), [0, 1]);
    assert.deepEqual(nodes.map((n) => [n.start, n.end]), [
      [0, 2],
      [2, 4],
    ]);
  });

  test('explicit equal priority across different rules also breaks leftmost', () => {
    const rules = [
      { left: 'a', right: 'b', priority: 0 },
      { left: 'c', right: 'd', priority: 0 },
    ];
    assert.deepEqual(text(mergeSymbols('abcd', rules)), ['ab', 'cd']);
  });

  test('explicit priority overrides declaration order', () => {
    // Declared first ([a,b], default priority 0) but [b,c] has priority -1.
    const rules = [['a', 'b'], { pair: ['b', 'c'], priority: -1 }];
    assert.deepEqual(text(mergeSymbols('abc', rules)), ['a', 'bc']);
  });

  test('accepts raw byte arrays and Uint8Array inputs and rule sides', () => {
    const rules = [[[255], [0]]];
    assert.deepEqual(mergeSymbols([0xff, 0x00, 0x41], rules), [
      [255, 0],
      [65],
    ]);
    assert.deepEqual(
      mergeSymbols(new Uint8Array([0xff, 0x00, 0x41]), normalizeRules(rules)),
      [
        [255, 0],
        [65],
      ],
    );
  });

  test('span tracking records original byte offsets', () => {
    const { nodes } = tokenizeSpans('abc', [['b', 'c']]);
    assert.deepEqual(
      nodes.map((n) => ({ text: Buffer.from(n.bytes).toString(), start: n.start, end: n.end })),
      [
        { text: 'a', start: 0, end: 1 },
        { text: 'bc', start: 1, end: 3 },
      ],
    );
  });

  test('findCrossing uses strict straddle semantics at token edges', () => {
    const rules = [['b', 'c']]; // token "bc" spans [1, 3)
    assert.equal(findCrossing('abc', rules, 0), null);
    assert.equal(findCrossing('abc', rules, 1), null); // boundary at token start
    assert.deepEqual(findCrossing('abc', rules, 2), { start: 1, end: 3, bytes: [98, 99] });
    assert.equal(findCrossing('abc', rules, 3), null); // boundary at token end
    assert.equal(isBoundarySafe('abc', rules, 2), false);
    assert.equal(isBoundarySafe('abc', rules, 3), true);
  });

  test('boundary outside the input range throws', () => {
    assert.throws(() => findCrossing('abc', [], 4), RangeError);
    assert.throws(() => findCrossing('abc', [], -1), RangeError);
  });

  test('invalid rule shapes throw with a clear error', () => {
    assert.throws(() => normalizeRules('not-an-array'), TypeError);
    assert.throws(() => normalizeRules([['a']]), RangeError);
    assert.throws(() => normalizeRules([{ left: 'a' }]), RangeError);
    assert.throws(() => normalizeRules([['', 'a']]), RangeError);
  });

  test('interleaved priority cascade is deterministic across repeated runs', () => {
    const rules = [['c', 'd'], ['b', 'cd'], ['a', 'b']];
    const input = 'abcd';
    const first = tokenizeSpans(input, rules);
    const second = tokenizeSpans(input, rules);
    assert.deepEqual(
      first.nodes.map((n) => n.bytes),
      second.nodes.map((n) => n.bytes),
    );
    // cd wins (priority 0), then [b, cd] (priority 1) produces "bcd";
    // [a,b] never sees adjacent standalone a,b after the first merge step.
    assert.deepEqual(text(first.nodes.map((n) => n.bytes)), ['a', 'bcd']);
  });
});
