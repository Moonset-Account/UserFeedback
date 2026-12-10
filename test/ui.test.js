import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './fake-dom.js';
import { BODY_BYTES } from '../src/proof.js';

const IDS = [
  'address',
  'address-note',
  'body',
  'view-lang',
  'view-version',
  'view-status',
  'view-etag',
  'timeline',
  'server-stats',
  'window-stats',
  'browser-lang',
  'notice',
  'read',
  'reopen',
  'bump',
  'demo',
];

const dom = installDom(IDS);
await import('../app.js');
const ui = dom.doc;
const snapshot = () => globalThis.__proof.snapshot();
const fresh = () => {
  globalThis.__proof.reset();
  dom.click('reopen');
};

test('初始：空窗口、地址固定、无请求', () => {
  assert.equal(ui.getElementById('address').textContent, '/proof?lang=zh');
  assert.equal(snapshot().log.length, 0);
  assert.equal(snapshot().transmissions.length, 0);
  assert.match(ui.getElementById('timeline').innerHTML, /尚无请求/);
});

test('样例流程：中、日、中、（升版）中、日 → 三份正文 768 字节', () => {
  // 重置到干净状态，复现验收样例顺序。
  fresh();
  dom.select('zh');
  dom.click('read'); // zh1 200
  dom.select('ja');
  dom.click('read'); // ja1 200
  dom.select('zh');
  dom.click('read'); // zh1 304
  dom.click('bump'); // zh -> v2（当前语言为中文）
  dom.click('read'); // zh2 200
  dom.select('ja');
  dom.click('read'); // ja1 304

  const snap = snapshot();
  assert.deepEqual(
    snap.log.map((e) => `${e.lang}${e.version}`),
    ['zh1', 'ja1', 'zh1', 'zh2', 'ja1'],
  );
  assert.deepEqual(
    snap.log.map((e) => e.status),
    [200, 200, 304, 200, 304],
  );
  assert.equal(snap.transmissions.length, 3);
  assert.equal(snap.bodyBytes, 3 * BODY_BYTES);
  assert.equal(snap.bodyBytes, 768);
  // 结果面板展示的是当次的完整正文，且为日文 v1
  assert.equal(ui.getElementById('view-lang').textContent, '日本語');
  assert.equal(ui.getElementById('view-version').textContent, 'v1');
  assert.match(ui.getElementById('view-status').textContent, /304/);
});

test('只有一种语言时只传它实际出现过的版本', () => {
  fresh();
  dom.select('ja');
  dom.click('read');
  dom.click('read');
  const snap = snapshot();
  assert.equal(snap.transmissions.length, 1);
  assert.deepEqual(
    snap.transmissions.map((t) => t.lang),
    ['ja'],
  );
});

test('交错重开：中文升版后日文仍拿最新完整正文，中文拿到新正文', () => {
  fresh();
  dom.select('zh');
  dom.click('read');
  dom.select('ja');
  dom.click('read');
  dom.select('zh');
  dom.click('bump');
  dom.click('read');
  dom.select('ja');
  dom.click('read');
  const snap = snapshot();
  const zh = snap.log.filter((e) => e.lang === 'zh').at(-1);
  const ja = snap.log.filter((e) => e.lang === 'ja').at(-1);
  assert.equal(zh.version, 2);
  assert.equal(ja.version, 1);
  assert.equal(ja.status, 304);
  assert.equal(ui.getElementById('body').textContent.length > 0, true);
});

test('预算用尽后再要新正文会被拦下并提示', () => {
  fresh();
  dom.select('zh');
  dom.click('read');
  dom.select('ja');
  dom.click('read');
  dom.select('zh');
  dom.click('bump');
  dom.click('read');
  // 第三次中文升版需第四份
  dom.click('bump');
  dom.select('ja');
  dom.click('read'); // ja 未变，仍 304，不耗预算
  dom.select('zh');
  dom.click('read');
  assert.match(ui.getElementById('notice').textContent, /预算已用尽/);
  assert.equal(snapshot().transmissions.length, 3);
});

test('重开空缓存窗口后预算与时间线归零', () => {
  fresh();
  const snap = snapshot();
  assert.equal(snap.transmissions.length, 0);
  assert.equal(snap.log.length, 0);
  assert.equal(snap.remaining, 3);
  assert.match(ui.getElementById('timeline').innerHTML, /尚无请求/);
});
