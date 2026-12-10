import test from 'node:test';
import assert from 'node:assert/strict';
import { buildBody, byteLength } from '../src/proof.js';

test('正文头部包含语言与版本，中段为完整校样文本', () => {
  const zh = buildBody('zh', 2);
  const ja = buildBody('ja', 1);
  assert.equal(byteLength(zh), 256);
  assert.equal(byteLength(ja), 256);
  assert.match(zh.split('\n')[0], /中文校样/);
  assert.match(zh.split('\n')[1], /v2/);
  assert.match(ja.split('\n')[0], /日本語校正/);
  assert.match(ja.split('\n')[1], /v1/);
  // 补齐空格是单字节，且不超过补齐句长度
  assert.ok(/ +$/.exec(zh)[0].length < 40);
  assert.ok(/ +$/.exec(ja)[0].length < 40);
});
