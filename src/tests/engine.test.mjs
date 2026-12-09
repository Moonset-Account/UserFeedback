/**
 * engine.test.mjs — 预检引擎纯函数与去重逻辑测试（合成输入，无网络）
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  extractEntryHrefs,
  resolveReference,
  normalizedKey,
  expectedFromUrl,
  bodyMatchesExpectations,
  precheckSite,
} from '../precheck-engine.mjs';

const ENTRY = 'http://127.0.0.1:9999/site-a/index.html';

test('extractEntryHrefs: 提取全部可见入口，忽略非 entry 锚点', () => {
  const html = `
    <a class="entry" href="./assets/widget.js?v=v1#sec-1">a</a>
    <a class="entry other" href="./assets/theme.css?v=v2#sec-8">b</a>
    <a href="./assets/secret.js">not an entry</a>
    <a class="entry" href="/site-b/assets/widget.js?v=v1#sec-2">c</a>`;
  const hrefs = extractEntryHrefs(html);
  assert.deepEqual(hrefs, [
    './assets/widget.js?v=v1#sec-1',
    './assets/theme.css?v=v2#sec-8',
    '/site-b/assets/widget.js?v=v1#sec-2',
  ]);
});

test('resolveReference: 相对目录路径按入口页解析，保留查询串与页内标记', () => {
  assert.equal(
    resolveReference(ENTRY, './assets/widget.js?v=v2#sec-3'),
    'http://127.0.0.1:9999/site-a/assets/widget.js?v=v2#sec-3'
  );
  assert.equal(
    resolveReference(ENTRY, '../site-b/assets/theme.css?v=v1#sec-1'),
    'http://127.0.0.1:9999/site-b/assets/theme.css?v=v1#sec-1'
  );
});

test('normalizedKey: 页内标记不参与键，查询参数顺序归一', () => {
  const k1 = normalizedKey('http://h/site-a/assets/widget.js?v=v2#sec-1');
  const k2 = normalizedKey('http://h/site-a/assets/widget.js?v=v2#sec-8');
  const k3 = normalizedKey('http://h/site-a/assets/widget.js?z=1&v=v2#sec-2');
  const k4 = normalizedKey('http://h/site-a/assets/widget.js?v=v2&z=1#sec-5');
  const kOtherVersion = normalizedKey('http://h/site-a/assets/widget.js?v=v1#sec-1');
  const kOtherPath = normalizedKey('http://h/site-a/assets/theme.css?v=v2#sec-1');
  assert.equal(k1, k2);
  assert.equal(k3, k4);
  assert.notEqual(k1, k3);
  assert.notEqual(k1, kOtherVersion); // 同路径不同版本 = 不同资源
  assert.notEqual(k1, kOtherPath);
  assert.equal(k1, 'http://h/site-a/assets/widget.js?v=v2');
});

test('expectedFromUrl: 站点取路径首段，版本取 v 查询参数', () => {
  assert.deepEqual(
    expectedFromUrl('http://h/site-b/assets/widget.js?v=v1#sec-2'),
    { site: 'site-b', version: 'v1' }
  );
});

test('bodyMatchesExpectations: 站点与版本标记必须同时命中', () => {
  const body = '/* SITE:site-a | VERSION:v2 */';
  assert.equal(bodyMatchesExpectations(body, { site: 'site-a', version: 'v2' }).ok, true);
  assert.equal(bodyMatchesExpectations(body, { site: 'site-b', version: 'v2' }).ok, false);
  assert.equal(bodyMatchesExpectations(body, { site: 'site-a', version: 'v1' }).ok, false);
  // 前缀型伪造不应误判：SITE:site-a-evil 不匹配 SITE:site-a
  assert.equal(
    bodyMatchesExpectations('/* SITE:site-a-evil | VERSION:v2 */', {
      site: 'site-a',
      version: 'v2',
    }).ok,
    false
  );
});

test('precheckSite: 空缓存(no-store)下 32 引用仅 4 次回源，结论全部复用正确', async () => {
  const html = Array.from({ length: 32 }, (_, i) =>
    `<a href="./assets/widget.js?v=v1#sec-${i + 1}" class="entry">x</a>`
  ).join('');
  const calls = [];
  const fetchImpl = async (url, opts) => {
    calls.push({ url, opts });
    if (url.endsWith('/index.html')) {
      return { ok: true, status: 200, text: async () => html };
    }
    if (url.includes('/resource-map.json')) {
      return { ok: true, status: 200, json: async () => ({ sites: { 'site-a': { forbidden: [] } } }) };
    }
    return {
      ok: true,
      status: 200,
      text: async () => '/* SITE:site-a | VERSION:v1 */',
    };
  };
  const result = await precheckSite({
    baseUrl: 'http://127.0.0.1:9999',
    siteId: 'site-a',
    fetchImpl,
    cache: 'no-store',
    dedupe: new Map(),
  });
  assert.equal(result.totalReferences, 32);
  assert.equal(result.passed, 32);
  assert.equal(result.failed, 0);
  assert.equal(result.uniqueAddresses, 1);
  assert.equal(result.originBodyResponses, 1); // 仅 1 次真实回源
  // 每个请求都必须带 no-store（关闭缓存、空缓存语义）
  assert.ok(calls.every((c) => c.opts.cache === 'no-store'));
  // 32 个引用逐个核对：31 个复用首次结论，1 个真实回源
  assert.equal(result.references.filter((r) => r.reused).length, 31);
});

test('precheckSite: 正文版本不符时每个引用都判失败且不静默跳过', async () => {
  const html = `<a class="entry" href="./assets/widget.js?v=v2#sec-1">x</a>
                <a class="entry" href="./assets/widget.js?v=v2#sec-2">x</a>`;
  const fetchImpl = async (url) => {
    if (url.endsWith('/index.html')) {
      return { ok: true, status: 200, text: async () => html };
    }
    if (url.includes('/resource-map.json')) {
      return { ok: true, status: 200, json: async () => ({ sites: { 'site-a': { forbidden: [] } } }) };
    }
    return { ok: true, status: 200, text: async () => '/* SITE:site-a | VERSION:v1 */' }; // 错误版本
  };
  const result = await precheckSite({
    baseUrl: 'http://127.0.0.1:9999',
    siteId: 'site-a',
    fetchImpl,
    cache: 'no-store',
    dedupe: new Map(),
  });
  assert.equal(result.passed, 0);
  assert.equal(result.failed, 2);
});
