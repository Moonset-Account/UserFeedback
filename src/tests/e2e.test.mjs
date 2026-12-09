/**
 * e2e.test.mjs — 真实本地 HTTP 端到端测试（仅 127.0.0.1，合成夹具）
 *
 * 覆盖：
 *  正常条件：64 引用全对、唯一地址 8、回源资源正文恰好 8 次、两种子站顺序同上限；
 *  边界条件：hash 差异不回源、查询参数顺序归一、裸路径/未知版本 404、
 *           清理前 4 个缺席资源 200 而清理后 404、正文版本/站点不符被判失败、
 *           路径穿越被拒、所有响应 no-store。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, cp, writeFile, readFile, access } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../server.mjs';
import { runPrecheck, resetStats, getStats } from '../precheck-engine.mjs';
import { spawnSync } from 'node:child_process';

const HERE = dirname(fileURLToPath(import.meta.url));
const WS = join(HERE, '..', '..');
const CLEAN = join(WS, 'publish');
const BEFORE = join(WS, 'publish-before-clean');

let cleanServer;
let cleanBase;
let beforeServer;
let beforeBase;
let tamperRoot;
let tamperServer;
let tamperBase;

before(async () => {
  // 夹具缺失时自动生成（合成数据，仅写工作区）
  try {
    await access(join(CLEAN, 'resource-map.json'));
  } catch {
    const r = spawnSync(process.execPath, [join(WS, 'src', 'build-fixtures.mjs')], {
      stdio: 'inherit',
    });
    assert.equal(r.status, 0, '夹具生成失败');
  }

  cleanServer = await startServer({ port: 0, root: CLEAN });
  cleanBase = `http://127.0.0.1:${cleanServer.port}`;

  beforeServer = await startServer({ port: 0, root: BEFORE });
  beforeBase = `http://127.0.0.1:${beforeServer.port}`;

  // 篡改根：复制清理后夹具，再把 site-a 的 v2 widget 正文替换成 v1 内容
  tamperRoot = await mkdtemp(join(tmpdir(), 'precheck-tamper-'));
  await cp(CLEAN, tamperRoot, { recursive: true });
  const wrongBody = await readFile(join(tamperRoot, 'site-a', 'assets', 'widget.v1.js'), 'utf8');
  await writeFile(join(tamperRoot, 'site-a', 'assets', 'widget.v2.js'), wrongBody, 'utf8');
  tamperServer = await startServer({ port: 0, root: tamperRoot });
  tamperBase = `http://127.0.0.1:${tamperServer.port}`;
});

after(async () => {
  await Promise.allSettled([
    cleanServer?.server.close(),
    beforeServer?.server.close(),
    tamperServer?.server.close(),
  ]);
  if (tamperRoot) await rm(tamperRoot, { recursive: true, force: true });
});

test('夹具规格：每站 32 个可见引用、4 个资源地址（2 路径 × 2 查询版本）', async () => {
  for (const site of ['site-a', 'site-b']) {
    const res = await fetch(`${cleanBase}/${site}/index.html`);
    const html = await res.text();
    const hrefs = html.match(/<a\b[^>]*\bclass="[^"]*\bentry\b[^>]*"/gi) ?? [];
    assert.equal(hrefs.length, 32, `${site} 应有 32 个可见入口`);
  }
  const map = await (await fetch(`${cleanBase}/resource-map.json`)).json();
  for (const site of ['site-a', 'site-b']) {
    assert.equal(map.sites[site].addresses.length, 4);
    assert.equal(map.sites[site].forbidden.length, 2);
  }
});

test('正常条件：site-a→site-b，64 引用全对且回源资源正文恰好 8 次', async () => {
  await resetStats(cleanBase);
  const result = await runPrecheck({ baseUrl: cleanBase, siteOrder: ['site-a', 'site-b'] });
  assert.equal(result.totalReferences, 64);
  assert.equal(result.totalPassed, 64);
  assert.equal(result.totalFailed, 0);
  assert.equal(result.originBodyResponsesTotal, 8);
  assert.equal(result.withinOriginLimit, true);
  assert.equal(result.allForbiddenAbsent, true);
  for (const r of result.perSite) {
    assert.equal(r.totalReferences, 32);
    assert.equal(r.uniqueAddresses, 4);
    assert.equal(r.originBodyResponses, 4);
  }
  // 服务端独立旁证：资源正文回源 8 次（另含 2 个入口 HTML + 2 个 map 的 200）
  const stats = await getStats(cleanBase);
  assert.equal(stats.originBodyResponses, 8);
  assert.equal(stats.status200Count, 12);
});

test('交换顺序：site-b→site-a 仍为 64 全对、回源恰好 8 次', async () => {
  await resetStats(cleanBase);
  const result = await runPrecheck({ baseUrl: cleanBase, siteOrder: ['site-b', 'site-a'] });
  assert.equal(result.totalPassed, 64);
  assert.equal(result.totalFailed, 0);
  assert.equal(result.originBodyResponsesTotal, 8);
  const stats = await getStats(cleanBase);
  assert.equal(stats.originBodyResponses, 8);
});

test('边界：8 个不同页内标记——引擎运行期只回源 1 次；服务器视角每次都给同一正文', async () => {
  // 第一层：预检引擎的运行期去重（关缓存、空缓存语义下仍只回源一次）
  await resetStats(cleanBase);
  const { precheckSite } = await import('../precheck-engine.mjs');
  const single = await precheckSite({
    baseUrl: cleanBase,
    siteId: 'site-a',
    cache: 'no-store',
    dedupe: new Map(),
  });
  const widgetV1Refs = single.references.filter((r) =>
    r.key.endsWith('/site-a/assets/widget.js?v=v1')
  );
  assert.equal(widgetV1Refs.length, 8); // 8 个不同 #sec-N 引用逐个出结论
  assert.equal(widgetV1Refs.filter((r) => !r.reused).length, 1); // 仅 1 次真实回源
  assert.equal(widgetV1Refs.every((r) => r.ok), true);

  // 第二层：绕过引擎直接请求，服务器对 8 个 hash 都正常返回同一资源正文
  // （hash 不参与资源身份；去重由预检运行期负责，而非依赖浏览器/服务器缓存）
  await resetStats(cleanBase);
  const base = `${cleanBase}/site-a/assets/widget.js?v=v1`;
  const responses = await Promise.all(
    Array.from({ length: 8 }, (_, i) => fetch(`${base}#sec-${i + 1}`, { cache: 'no-store' }))
  );
  assert.ok(responses.every((r) => r.ok));
  const bodies = await Promise.all(responses.map((r) => r.text()));
  assert.ok(bodies.every((b) => b === bodies[0]));
  const stats = await getStats(cleanBase);
  assert.equal(stats.originBodyResponses, 8);
});

test('边界：查询参数顺序不同但语义相同，归一为同一资源', async () => {
  const u1 = `${cleanBase}/site-a/assets/widget.js?v=v1&t=z`;
  const u2 = `${cleanBase}/site-a/assets/widget.js?t=z&v=v1`;
  const r1 = await fetch(u1, { cache: 'no-store' });
  const r2 = await fetch(u2, { cache: 'no-store' });
  assert.equal(r1.status, 200);
  assert.equal(r2.status, 200);
  // 注意：服务器只认 v 参数，t 被忽略；两 URL 映射同一版本文件
  const b1 = await r1.text();
  const b2 = await r2.text();
  assert.equal(b1, b2);
});

test('边界：裸路径（无查询串）与未知版本均 404，公开目录无裸名文件', async () => {
  const bare = await fetch(`${cleanBase}/site-a/assets/widget.js`, { cache: 'no-store' });
  const unknown = await fetch(`${cleanBase}/site-a/assets/widget.js?v=v9`, { cache: 'no-store' });
  assert.equal(bare.status, 404);
  assert.equal(unknown.status, 404);
});

test('边界：清理前 4 个缺席资源可下载(200)，清理后全部 404', async () => {
  const forbidden = [
    'site-a/internal/widget.js',
    'site-a/experiments/widget.experimental.js',
    'site-b/internal/widget.js',
    'site-b/experiments/widget.experimental.js',
  ];
  for (const p of forbidden) {
    const before = await fetch(`${beforeBase}/${p}`, { cache: 'no-store' });
    const after = await fetch(`${cleanBase}/${p}`, { cache: 'no-store' });
    assert.equal(before.status, 200, `清理前样例 ${p} 应可下载`);
    assert.equal(after.status, 404, `公开目录 ${p} 必须不可下载`);
  }
});

test('防御：正文版本与所选查询串不一致时预检判失败（篡改夹具）', async () => {
  await resetStats(tamperBase);
  const result = await runPrecheck({ baseUrl: tamperBase, siteOrder: ['site-a', 'site-b'] });
  const siteA = result.perSite.find((r) => r.site === 'site-a');
  // 受影响地址 widget.js?v=v2 上的 8 个引用全部失败，其余 24 个通过
  assert.equal(siteA.failed, 8);
  assert.equal(siteA.passed, 24);
  assert.equal(result.totalFailed, 8);
});

test('防御：跨站引用另一子站资源时 SITE 标记核对失败', async () => {
  // site-b 的资源正文被 site-a 的入口引用（合成一个跨站 href）
  const cross = await fetch(`${cleanBase}/site-b/assets/widget.js?v=v1`, { cache: 'no-store' });
  const body = await cross.text();
  const { bodyMatchesExpectations, expectedFromUrl } = await import('../precheck-engine.mjs');
  const expected = expectedFromUrl(`${cleanBase}/site-a/assets/widget.js?v=v1`);
  assert.equal(bodyMatchesExpectations(body, expected).ok, false);
});

test('防御：路径穿越（编码/直接）被限制在根目录外，返回 403/404', async () => {
  const attempts = [
    '/site-a/../../package.json',
    '/site-a/%2e%2e/%2e%2e/package.json',
    '/site-a/assets/../index.html/../../package.json',
  ];
  for (const p of attempts) {
    const res = await fetch(`${cleanBase}${p}`, { cache: 'no-store' });
    assert.ok([403, 404].includes(res.status), `${p} 不应逃逸根目录，实际 ${res.status}`);
  }
});

test('防御：所有响应携带 Cache-Control: no-store（空缓存预检前提）', async () => {
  const r1 = await fetch(`${cleanBase}/site-a/index.html`, { cache: 'no-store' });
  const r2 = await fetch(`${cleanBase}/site-a/assets/widget.js?v=v1`, { cache: 'no-store' });
  const r3 = await fetch(`${cleanBase}/site-a/internal/widget.js`, { cache: 'no-store' });
  for (const r of [r1, r2, r3]) {
    assert.equal(r.headers.get('cache-control'), 'no-store');
  }
});

test('浏览器入口：控制台页面与共享引擎虚拟路由均可加载', async () => {
  const consoleRes = await fetch(`${cleanBase}/__console/`, { cache: 'no-store' });
  assert.equal(consoleRes.status, 200);
  const consoleHtml = await consoleRes.text();
  assert.match(consoleHtml, /发布预检控制台/);
  assert.match(consoleHtml, /import\('\/precheck-engine\.mjs'\)/);

  const engineRes = await fetch(`${cleanBase}/precheck-engine.mjs`, { cache: 'no-store' });
  assert.equal(engineRes.status, 200);
  assert.match(engineRes.headers.get('content-type'), /javascript/);
  const engineSrc = await engineRes.text();
  assert.match(engineSrc, /export async function runPrecheck/);

  // 统计接口可用且可重置
  const stats = await (await fetch(`${cleanBase}/__stats`)).json();
  assert.equal(typeof stats.originBodyResponses, 'number');
  const reset = await (await fetch(`${cleanBase}/__stats/reset`, { method: 'POST' })).json();
  assert.equal(reset.reset, true);
});
