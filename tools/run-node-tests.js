/**
 * Node 测试入口（零依赖）：
 *   1) 运行与浏览器共用的核心用例（正常 + 边界 + 性能）；
 *   2) 启动真实本地静态服务器，用 node:http 核验入口页面、64 字节块文件、
 *      /__server-stats 计数与 404 行为。
 * 输出人类可读摘要，并把 JSON 报告写入 test-results/node-report.json。
 *
 * 用法：node tools/run-node-tests.js
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHarness } from '../src/core/harness.js';
import { registerCoreCases } from '../src/tests/core-cases.js';
import { makeTileBytes } from '../src/core/tiles.js';
import { startServer } from './serve.js';
import { generateTiles, collectTilePairs, DEFAULT_ROOT } from './generate-tiles.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const resultDir = path.resolve(__dirname, '..', 'test-results');
fs.mkdirSync(resultDir, { recursive: true });

function httpGet(url) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
    });
    req.on('error', reject);
    req.setTimeout(10000, () => req.destroy(new Error('HTTP 请求超时')));
  });
}

async function runHttpCases(h) {
  h.group('E. 本地 HTTP 静态服务（localhost 端到端）');
  let serverHandle;

  h.test('E1 生成合成块文件并启动静态服务器（端口 0）', async () => {
    const pairs = collectTilePairs();
    // 两个场景请求的 (坐标,版本) 去重并集：45 个 v1 坐标（B 域为 A 超集）
    // + 14 个 v2 坐标（A 的 8 个与 B 的 12 个交叠 6 个）= 59 个文件。
    if (pairs.length !== 59) throw new Error(`块文件对数量应为 59，实际 ${pairs.length}`);
    const manifest = generateTiles({ rootDir: DEFAULT_ROOT, verbose: false });
    if (manifest.count !== pairs.length) throw new Error(`manifest 数量 ${manifest.count} 与收集结果 ${pairs.length} 不一致`);
    if (manifest.totalBytes !== manifest.count * 64) throw new Error('每个块必须恰好 64 字节');
    serverHandle = await startServer({ port: 0, generate: false });
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(serverHandle.url)) {
      throw new Error(`服务器 URL 异常：${serverHandle.url}`);
    }
  });

  h.test('E2 GET / 返回 index.html（200 且为 HTML）', async () => {
    const res = await httpGet(`${serverHandle.url}/`);
    if (res.status !== 200) throw new Error(`状态码 ${res.status}`);
    if (!String(res.headers['content-type']).includes('text/html')) {
      throw new Error(`Content-Type 异常：${res.headers['content-type']}`);
    }
    const html = res.body.toString('utf8');
    if (!html.includes('id="map-view-mount"') || !html.includes('src="./src/app/main.js"')) {
      throw new Error('index.html 缺少地图挂载点或主模块入口');
    }
  });

  h.test('E3 ES 模块以正确 MIME 提供（text/javascript）', async () => {
    const res = await httpGet(`${serverHandle.url}/src/core/cache.js`);
    if (res.status !== 200) throw new Error(`状态码 ${res.status}`);
    if (!String(res.headers['content-type']).includes('javascript')) {
      throw new Error(`模块 MIME 错误：${res.headers['content-type']}`);
    }
    if (!res.body.includes('VersionedTileCache')) throw new Error('模块内容不完整');
  });

  h.test('E4 32 样本块文件为 64 字节且与标准编码逐字节相同', async () => {
    const url = `${serverHandle.url}/tiles/x3_y0_v2.bin`; // 中间轮换版坐标 (3,0)
    const res = await httpGet(url);
    if (res.status !== 200) throw new Error(`状态码 ${res.status}`);
    if (Number(res.headers['content-length']) !== 64) {
      throw new Error(`Content-Length=${res.headers['content-length']}，应为 64`);
    }
    if (res.body.length !== 64) throw new Error(`响应体长度 ${res.body.length} != 64`);
    const expected = makeTileBytes(3, 0, 2);
    if (!res.body.equals(Buffer.from(expected))) {
      throw new Error('HTTP 取回的块与 makeTileBytes(3,0,2) 不逐字节相同');
    }
    if (res.headers['cache-control'] !== 'no-store') {
      throw new Error(`块响应应带 Cache-Control: no-store，实际 ${res.headers['cache-control']}`);
    }
  });

  h.test('E5 45 样本平移顺序涉及的块同样可正确取回', async () => {
    for (const [x, y, v] of [[4, 2, 2], [6, 3, 2], [8, 4, 1], [0, 0, 1]]) {
      const res = await httpGet(`${serverHandle.url}/tiles/x${x}_y${y}_v${v}.bin`);
      if (res.status !== 200) throw new Error(`(${x},${y},v${v}) 状态 ${res.status}`);
      const expected = makeTileBytes(x, y, v);
      if (!res.body.equals(Buffer.from(expected))) {
        throw new Error(`(${x},${y},v${v}) 字节不一致`);
      }
    }
  });

  h.test('E6 /__server-stats 记录真实块请求与字节数', async () => {
    const before = await httpGet(`${serverHandle.url}/__server-stats`);
    const beforeStats = JSON.parse(before.body.toString('utf8'));
    await httpGet(`${serverHandle.url}/tiles/x0_y0_v1.bin`);
    await httpGet(`${serverHandle.url}/tiles/x0_y0_v1.bin`);
    const after = await httpGet(`${serverHandle.url}/__server-stats`);
    const afterStats = JSON.parse(after.body.toString('utf8'));
    const dRequests = afterStats.tileRequests - beforeStats.tileRequests;
    const dBytes = afterStats.tileBytes - beforeStats.tileBytes;
    if (dRequests !== 2) throw new Error(`块请求增量应为 2，实际 ${dRequests}`);
    if (dBytes !== 128) throw new Error(`块字节增量应为 128，实际 ${dBytes}`);
  });

  h.test('E7 非法块名 404、越界坐标 400、编码路径穿越被拦截', async () => {
    const malformed = await httpGet(`${serverHandle.url}/tiles/not-a-tile.bin`);
    if (malformed.status !== 404) throw new Error(`非法块名应 404，实际 ${malformed.status}`);

    const outOfRange = await httpGet(`${serverHandle.url}/tiles/x99999_y0_v1.bin`);
    if (outOfRange.status !== 400) throw new Error(`Int16 越界坐标应 400，实际 ${outOfRange.status}`);

    // 编码的 ../ 穿越：解码后规范化到站点根之外，必须被 403 拦截，
    // 绝不能读到 workspace 之外的文件（也不能被动态块合成器误处理）。
    const encoded = await httpGet(`${serverHandle.url}/tiles/%2e%2e%2f%2e%2e%2fpackage.json`);
    if (encoded.status !== 403 && encoded.status !== 404) {
      throw new Error(`编码穿越应被拒绝(403/404)，实际 ${encoded.status}`);
    }
    if (encoded.body.toString('utf8').includes('"name"')) {
      throw new Error('路径穿越响应中出现 package.json 内容');
    }
  });

  h.test('E8 健康检查端点可用', async () => {
    const res = await httpGet(`${serverHandle.url}/healthz`);
    if (res.status !== 200) throw new Error(`healthz 状态 ${res.status}`);
    const json = JSON.parse(res.body.toString('utf8'));
    if (json.ok !== true) throw new Error('healthz 内容异常');
  });

  return serverHandle;
}

async function main() {
  const h = createHarness();
  registerCoreCases(h);
  const serverHandle = await runHttpCases(h);

  const report = await h.run();

  const lines = [];
  lines.push('');
  lines.push('================ Node 测试结果 ================');
  let lastGroup = '';
  for (const r of report.results) {
    if (r.group !== lastGroup) {
      lines.push(`\n[${r.group}]`);
      lastGroup = r.group;
    }
    lines.push(`  ${r.ok ? 'PASS' : 'FAIL'}  ${r.name}  (${r.ms}ms)`);
    if (!r.ok) lines.push(`        ${String(r.error).split('\n').slice(0, 4).join('\n        ')}`);
  }
  lines.push('');
  lines.push(`合计 ${report.total}：通过 ${report.passed}，失败 ${report.failed}`);
  lines.push('===============================================');
  const output = lines.join('\n');
  console.log(output);

  fs.writeFileSync(
    path.join(resultDir, 'node-report.json'),
    `${JSON.stringify({ ...report, generatedAt: new Date().toISOString() }, null, 2)}\n`,
  );

  if (serverHandle) await serverHandle.close();
  process.exit(report.ok ? 0 : 1);
}

main().catch((err) => {
  console.error('测试运行器异常：', err);
  process.exit(2);
});
