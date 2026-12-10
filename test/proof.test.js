import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BODY_BYTES,
  buildBody,
  byteLength,
  etagFor,
  matchesIfNoneMatch,
} from '../src/proof.js';

test('每版正文恰好 256 字节（UTF-8）', () => {
  for (const lang of ['zh', 'ja']) {
    for (const version of [1, 2, 3, 17, 999]) {
      const body = buildBody(lang, version);
      assert.equal(byteLength(body), BODY_BYTES, `${lang} v${version}`);
      assert.equal(body.length > 0, true);
    }
  }
});

test('正文确定性：同一语言+版本反复生成完全相同', () => {
  assert.equal(buildBody('zh', 2), buildBody('zh', 2));
  assert.equal(buildBody('ja', 1), buildBody('ja', 1));
});

test('正文随语言和版本变化，不会误认', () => {
  assert.notEqual(buildBody('zh', 1), buildBody('ja', 1));
  assert.notEqual(buildBody('zh', 1), buildBody('zh', 2));
  assert.notEqual(buildBody('ja', 1), buildBody('ja', 2));
  assert.notEqual(etagFor('zh', 1), etagFor('ja', 1));
  assert.notEqual(etagFor('zh', 1), etagFor('zh', 2));
});

test('正文含语言、版本标识且为完整正文', () => {
  assert.match(buildBody('zh', 2), /中文校样/);
  assert.match(buildBody('zh', 2), /v2/);
  assert.match(buildBody('ja', 2), /日本語校正/);
  assert.match(buildBody('ja', 2), /v2/);
});

test('非法输入被拒绝', () => {
  assert.throws(() => buildBody('en', 1), /未知语言/);
  assert.throws(() => buildBody('zh', 0), /正整数/);
  assert.throws(() => buildBody('zh', 1.5), /正整数/);
});

test('If-None-Match 解析：精确、列表、W/ 前缀、*', () => {
  const etag = etagFor('zh', 1);
  assert.equal(matchesIfNoneMatch(etag, etag), true);
  assert.equal(matchesIfNoneMatch(`"other", ${etag}`, etag), true);
  assert.equal(matchesIfNoneMatch(`W/${etag}`, etag), true);
  assert.equal(matchesIfNoneMatch('*', etag), true);
  assert.equal(matchesIfNoneMatch('', etag), false);
  assert.equal(matchesIfNoneMatch(undefined, etag), false);
  // 跨语言不得误判
  assert.equal(matchesIfNoneMatch(etagFor('ja', 1), etag), false);
  // 跨版本不得误判
  assert.equal(matchesIfNoneMatch(etagFor('zh', 2), etag), false);
});
