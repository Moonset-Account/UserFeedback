import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { MergeTokenizer } from '../index.js';

describe('MergeTokenizer vocabulary mapping', () => {
  test('object vocabulary maps merged symbols to embedding ids', () => {
    const tok = new MergeTokenizer({
      name: 'old',
      rules: [['a', 'b']],
      vocab: { a: 10, b: 11, ab: 12 },
    });
    assert.equal(tok.vocabSize, 3);
    assert.deepEqual(tok.encode('a'), [10]);
    assert.deepEqual(tok.encode('ab'), [12]);
    assert.deepEqual(tok.encode('aba'), [12, 10]);
  });

  test('tokenize reports undefined ids for symbols missing from the vocab', () => {
    const tok = new MergeTokenizer({
      rules: [['a', 'b']],
      vocab: { a: 10, b: 11, ab: 12 },
    });
    const result = tok.tokenize('abc');
    assert.deepEqual(result.symbols, [[97, 98], [99]]);
    assert.deepEqual(result.ids, [12, undefined]);
    assert.throws(() => tok.encode('abc'), /no embedding id for merged symbol bytes \[99\]/);
    assert.equal(tok.encodeOrNull('abc'), null);
    const detailed = tok.encodeDetailed('abc');
    assert.deepEqual(detailed.ids, [12, null]);
    assert.deepEqual(detailed.missing, [{ index: 1, bytes: [99] }]);
  });

  test('idToBytes reverses embedding rows to symbol byte sequences', () => {
    const tok = new MergeTokenizer({
      rules: [['b', 'c']],
      vocab: { b: 11, c: 12, bc: 20 },
    });
    assert.deepEqual(tok.bytesOfId(20), [98, 99]);
    assert.equal(tok.bytesOfId(999), null);
    assert.equal(tok.hasId(20), true);
  });

  test('array-pair vocabulary accepts raw byte symbols and text symbols', () => {
    const tok = new MergeTokenizer({
      rules: [['b', 'c']],
      vocab: [
        [[97], 1],
        ['b', 2],
        ['c', 3],
        ['bc', 4],
      ],
    });
    assert.deepEqual(tok.encode('abc'), [1, 4]);
    assert.deepEqual(tok.bytesOfId(4), [98, 99]);
  });

  test('Map vocabulary accepts Uint8Array symbol keys', () => {
    const vocab = new Map([[new Uint8Array([97, 98]), 5]]);
    const tok = new MergeTokenizer({ rules: [['a', 'b']], vocab });
    assert.deepEqual(tok.encode('ab'), [5]);
    assert.deepEqual(tok.bytesOfId(5), [97, 98]);
  });

  test('duplicate embedding ids are rejected', () => {
    assert.throws(
      () => new MergeTokenizer({ vocab: { a: 1, b: 1 } }),
      /duplicate embedding id 1/,
    );
  });

  test('conflicting entries for the same symbol are rejected', () => {
    assert.throws(
      () => new MergeTokenizer({ vocab: [['ab', 1], ['ab', 2]] }),
      /conflicting vocabulary ids/,
    );
  });

  test('non-ASCII text symbols are UTF-8 encoded consistently', () => {
    // "é" = U+00E9 -> bytes [0xC3, 0xA9] = [195, 169]
    const tok = new MergeTokenizer({
      rules: [[[195], [169]]],
      vocab: [[[195, 169], 7]],
    });
    assert.deepEqual(tok.encode('é'), [7]);
    assert.deepEqual(tok.bytesOfId(7), [195, 169]);
  });
});
