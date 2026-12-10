// 核验逻辑（可被 CLI 与测试共用）：只在 127.0.0.1 上起服务，按真实 HTTP 走关键路径。

import { createServer } from '../server.js';
import { buildPage, expectedSlice, verifyPage, PAGE_SIZE, PAGE_COUNT, VOLUME_BYTES } from '../public/page-bytes.js';

function bytesEq(a, b) {
  if (a.byteLength !== b.byteLength) return false;
  for (let i = 0; i < a.byteLength; i += 1) if (a[i] !== b[i]) return false;
  return true;
}

export async function runVerification({ host = '127.0.0.1', port = 0, log = console.log } = {}) {
  const results = [];
  const check = (name, ok, detail = '') => {
    results.push({ name, ok, detail });
    log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`);
  };

  const server = createServer();
  await new Promise((resolve) => server.listen(port, host, resolve));
  const actualPort = server.address().port;
  const BASE = `http://${host}:${actualPort}`;
  log(`本地服务：${BASE}`);

  try {
    const index = await fetch(`${BASE}/`);
    const indexText = await index.text();
    check('GET / 返回 200 且含三个控件', index.status === 200 && indexText.includes('预览层'));
    const app = await fetch(`${BASE}/app.js`);
    check('GET /app.js 返回 200', app.status === 200);

    const page = await fetch(`${BASE}/api/page?volume=A&page=1`);
    const pageBytes = new Uint8Array(await page.arrayBuffer());
    check('单页响应体正好 1024 字节', pageBytes.byteLength === PAGE_SIZE, `${pageBytes.byteLength}B`);
    check('单页响应带正确卷号/页号头', page.headers.get('x-page-volume') === 'A' && page.headers.get('x-page-no') === '1');
    check('单页字节与合成源一致', bytesEq(pageBytes, buildPage('A', 1)) && verifyPage(pageBytes, { volumeId: 'A', pageNo: 1 }).ok);

    for (const [label, path] of [
      ['缺卷号', '/api/page?page=1'],
      ['页号越界 64', `/api/page?volume=A&page=${PAGE_COUNT}`],
      ['页号非数字', '/api/page?volume=A&page=abc'],
    ]) {
      const res = await fetch(`${BASE}${path}`);
      check(`非法请求被拒：${label}`, res.status === 400);
    }

    // 模拟页面逻辑：三处读窗并发，用独立的“在途合并 + 本代缓存”。
    const cache = new Map();
    const inflight = new Map();
    const calls = [];
    async function fetchPageOnce(p) {
      if (cache.has(p)) return cache.get(p);
      if (inflight.has(p)) return inflight.get(p);
      const task = (async () => {
        const res = await fetch(`${BASE}/api/page?volume=A&page=${p}&delayMs=${p === 1 ? 120 : 0}`);
        const bytes = new Uint8Array(await res.arrayBuffer());
        calls.push(p);
        cache.set(p, bytes);
        return bytes;
      })();
      inflight.set(p, task);
      try { return await task; } finally { inflight.delete(p); }
    }
    function readWindow(start, end) {
      const out = new Uint8Array(end - start);
      for (let p = Math.floor(start / PAGE_SIZE); p < Math.ceil(end / PAGE_SIZE); p += 1) {
        const from = Math.max(start, p * PAGE_SIZE);
        const to = Math.min(end, p * PAGE_SIZE + PAGE_SIZE);
        out.set(cache.get(p).subarray(from - p * PAGE_SIZE, to - p * PAGE_SIZE), from - start);
      }
      return out;
    }
    const windows = [[1024, 3072], [2048, 4096], [1024, 2048]];
    await Promise.all(windows.map(([s, e]) => Promise.all(
      Array.from({ length: Math.ceil(e / PAGE_SIZE) - Math.floor(s / PAGE_SIZE) }, (_, i) => fetchPageOnce(Math.floor(s / PAGE_SIZE) + i)),
    )));
    check('三处读窗只取第 1、2、3 页', calls.slice().sort((a, b) => a - b).join(',') === '1,2,3', calls.join(','));
    check('正文总量 3072 字节', calls.length * PAGE_SIZE === 3072, `${calls.length * PAGE_SIZE}B`);
    check('远小于整卷 64 KiB', calls.length * PAGE_SIZE < VOLUME_BYTES / 10, `整卷 ${VOLUME_BYTES}B`);
    for (const [i, [s, e]] of windows.entries()) {
      check(`第 ${i + 1} 处字节原样`, bytesEq(readWindow(s, e), expectedSlice('A', s, e)));
    }

    const oldPage = await (await fetch(`${BASE}/api/page?volume=A&page=1`)).arrayBuffer();
    const newPage = await (await fetch(`${BASE}/api/page?volume=B&page=1`)).arrayBuffer();
    check('同页号换卷字节不同', !bytesEq(new Uint8Array(oldPage), new Uint8Array(newPage)));
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }

  const failed = results.filter((r) => !r.ok);
  log(`\n合计 ${results.length} 项，通过 ${results.length - failed.length} 项，失败 ${failed.length} 项。`);
  return { results, failed, base: BASE };
}
