import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decodeVlq, encodeVlq, encodeSegment } from '../src/core/vlq.js';

test('VLQ 已知向量：0 与 ±1/±2', () => {
  assert.equal(encodeVlq(0), 'A');
  assert.equal(encodeVlq(1), 'C');
  assert.equal(encodeVlq(-1), 'D');
  assert.equal(encodeVlq(2), 'E');
  assert.equal(encodeVlq(-2), 'F');
  assert.deepEqual(decodeVlq('A'), [0]);
  assert.deepEqual(decodeVlq('C'), [1]);
  assert.deepEqual(decodeVlq('D'), [-1]);
  assert.deepEqual(decodeVlq('E'), [2]);
  assert.deepEqual(decodeVlq('F'), [-2]);
});

test('VLQ 多字符向量：16 → gB', () => {
  assert.equal(encodeVlq(16), 'gB');
  assert.deepEqual(decodeVlq('gB'), [16]);
});

test('随题映射用到的全部增量可正确编解码', () => {
  const values = [0, 1, 2, 17, 18, 33, 37, 52, 142, -1, -3, 256, -256, 100000, -100000];
  for (const value of values) {
    const encoded = encodeVlq(value);
    assert.deepEqual(decodeVlq(encoded), [value], `round-trip ${value} via ${encoded}`);
  }
});

test('随题 mappings 中出现的 token 逐字段解码符合计划', () => {
  assert.deepEqual(decodeVlq('8I'), [142]);
  assert.deepEqual(decodeVlq('kB'), [18]);
  assert.deepEqual(decodeVlq('iC'), [33]);
  assert.deepEqual(decodeVlq('iB'), [17]);
  assert.deepEqual(decodeVlq('qC'), [37]);
  assert.deepEqual(decodeVlq('oD'), [52]);
  assert.deepEqual(decodeVlq('kBAEA'), [18, 0, 2, 0]);
  assert.deepEqual(decodeVlq('iBCAA'), [17, 1, 0, 0]);
  assert.deepEqual(decodeVlq('kBDCA'), [18, -1, 1, 0]);
});

test('encodeSegment 与手工 mappings 片段一致', () => {
  assert.equal(encodeSegment([0]), 'A');
  assert.equal(encodeSegment([142]), '8I');
  assert.equal(encodeSegment([18, 0, 2, 0]), 'kBAEA');
  assert.equal(encodeSegment([17, 1, 0, 0]), 'iBCAA');
  assert.equal(encodeSegment([18, -1, 1, 0]), 'kBDCA');
});

test('确定性伪随机往返（含大值与负数）', () => {
  // 固定种子 LCG，保证测试可复现。
  let seed = 20261209;
  const next = () => {
    seed = (seed * 1103515245 + 12345) % 2 ** 31;
    return seed;
  };
  for (let i = 0; i < 2000; i += 1) {
    const magnitude = next() % 200000;
    const value = next() % 2 === 0 ? magnitude : -magnitude;
    const encoded = encodeVlq(value);
    assert.deepEqual(decodeVlq(encoded), [value], `value=${value}`);
  }
});

test('非法 VLQ 字符与未结束续位组抛错', () => {
  assert.throws(() => decodeVlq('A?'), /非法字符/);
  assert.throws(() => decodeVlq('g'), /未结束/);
  assert.throws(() => encodeVlq(1.5), /整数/);
});
