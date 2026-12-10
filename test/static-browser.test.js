/**
 * 纯静态服务布局的真实浏览器测试（不使用 server.js 的 API）。
 *
 * 用零依赖静态服务器把“工作区根目录”作为站点根（模拟 `python3 -m http.server`）：
 *  - 打开 / 命中根 index.html 的跳转入 -> /public/index.html?scenario=sample；
 *  - 页面所有资源使用相对路径，从 /public/ 下加载 js/css/svg 与真实的 4096B 缩略图文件；
 *  - /public/api/index 不存在（404），前端回退到 core.js 内置的同一份合成目录完成逐页检索；
 *  - 公开样例仍必须得到卡号 [35,36]、恰好 2 个 4096B 缩略图响应、4 个索引页读取轨迹。
 *
 * 无 Chrome 时显式 skip。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { findChrome, launchChrome } from '../tools/cdp-browser.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const workspaceRoot = path.join(here, '..');
const chromeBin = findChrome();

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

function createStaticServer(root) {
  return http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    let rel = decodeURIComponent(url.pathname);
    if (rel === '/') rel = '/index.html';
    const filePath = path.normalize(path.join(root, rel));
    if (!filePath.startsWith(root + path.sep)) {
      res.writeHead(403);
      res.end('forbidden');
      return;
    }
    fs.stat(filePath, (err, st) => {
      if (err || !st.isFile()) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('not found');
        return;
      }
      res.writeHead(200, {
        'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
        'Content-Length': st.size,
      });
      fs.createReadStream(filePath).pipe(res);
    });
  });
}

test('纯静态根服务：根跳转 + 相对资源 + 磁盘4KiB缩略图 + 内置索引回退，样例计数仍精确', {
  skip: chromeBin ? false : '未找到 Chrome/Chromium，跳过纯静态浏览器测试',
  timeout: 120000,
}, async (t) => {
  const staticServer = createStaticServer(workspaceRoot);
  await new Promise((resolve, reject) => {
    staticServer.on('error', reject);
    staticServer.listen(0, '127.0.0.1', resolve);
  });
  const port = staticServer.address().port;
  const base = `http://127.0.0.1:${port}`;

  const driver = await launchChrome(chromeBin);
  t.after(async () => {
    await driver.close().catch(() => {});
    await new Promise((r) => staticServer.close(r));
  });

  // 从站点根的跳转入口进入，并保留 scenario 查询。
  driver.network.thumb.length = 0;
  driver.network.index.length = 0;
  driver.network.failed.length = 0;
  await driver.navigate(`${base}/?scenario=sample`);

  await driver.waitForExpression(
    `(() => {
      const r = window.__swatch && window.__swatch.getReport();
      return !!r && r.scenarioId === 'sample' && r.phase === 'ready';
    })()`,
    { timeoutMs: 25000 },
  );
  await new Promise((r) => setTimeout(r, 150));
  const snap = await driver.snapshot();
  const pathname = await driver.eval('location.pathname');

  // 根跳转把文档带到 /public/index.html。
  assert.equal(pathname, '/public/index.html', `跳转后路径应为 /public/index.html，实际 ${pathname}`);
  // 功能结果与 API 服务模式完全一致。
  assert.deepEqual(snap.cards, [35, 36]);
  assert.equal(snap.report.visibleCount, 2);
  assert.equal(snap.report.thumbResourceCount, 2);
  assert.equal(snap.report.invariant.allPass, true, JSON.stringify(snap.report.checks.filter((c) => !c.ok)));

  // 缩略图来自磁盘真实文件（/public/thumbs/...），CDP 看到恰好 2 个 200 且各 4096 字节。
  assert.equal(driver.network.thumb.length, 2, `CDP 缩略图响应数: ${driver.network.thumb.length}`);
  for (const rec of driver.network.thumb) {
    assert.equal(rec.status, 200);
    assert.equal(Number(rec.contentLength), 4096);
    assert.match(rec.url, /\/public\/thumbs\/card-(35|36)\.svg$/);
  }
  assert.deepEqual(
    driver.network.thumb.map((r) => Number(/card-(\d+)\.svg/.exec(r.url)[1])).sort((a, b) => a - b),
    [35, 36],
  );

  // 索引 API 在纯静态服务下不存在：每个逻辑索引页对应一次 404 的 /public/api/index 请求，
  // 前端回退内置目录后仍恰好读取 4 页（0..3）且停在命中页 3。
  assert.equal(driver.network.index.length, 4, `索引请求数: ${driver.network.index.length}`);
  assert.ok(driver.network.index.every((r) => r.status === 404), '静态服务下索引 API 应全部 404 并触发回退');
  const pages = driver.network.index
    .map((r) => Number(/[?&]page=(\d+)/.exec(r.url)?.[1]))
    .sort((a, b) => a - b);
  assert.deepEqual(pages, [0, 1, 2, 3]);
  assert.deepEqual(snap.report.indexPages, [0, 1, 2, 3]);
  assert.equal(snap.report.hitPage, 3);
  assert.equal(driver.network.failed.length, 0, `不应有网络失败: ${JSON.stringify(driver.network.failed)}`);

  console.log(`  ✓ 纯静态布局（${base}）：根跳转→/public/，[35,36]，磁盘缩略图 2×4096B，内置索引 4 页回退成功`);
});
