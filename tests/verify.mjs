/**
 * verify.mjs —— 零依赖端到端核验（Node 20+）。
 *
 * 做什么：
 *  1. 在随机端口启动 scripts/serve.mjs 的静态服务器（仅 127.0.0.1）；
 *  2. 核验全部浏览器入口与静态资源可达，两份私有资料恰好 4096 字节；
 *  3. 执行随题样例序列，断言“无源 → 版本功能（折页/印章）→ 页尾”的可观察顺序；
 *  4. 用真实 HTTP fetch + 去重 store 回放 37 条交错告警（旧资料延迟），
 *     断言每版私有资料服务端只被请求 1 次、正文合计 8192 B；
 *  5. 用反向到达顺序的纯内存对照证明路由与资料到达顺序无关；
 *  6. 爬取读者页模块图，证明其不包含 materials/replay 模块与 /private/ 引用；
 *  7. 扫描运行时资源，确认没有任何外部 URL。
 *
 * 运行：npm run verify  （或 node tests/verify.mjs）
 * 退出码：全部通过 0，否则 1。
 */
import { writeFileSync } from 'node:fs';
import http from 'node:http';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { createStaticServer, ROOT } from '../scripts/serve.mjs';
import { routeAlert } from '../src/core.js';
import { createMaterialStore, runReplay, routingProjection } from '../src/replay.js';
import { makeDelayedHttpLoader } from '../src/materials.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const results = [];
function check(name, cond, detail = '') {
  results.push({ name, pass: Boolean(cond), detail: String(detail ?? '') });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`);
}

const httpEvents = [];
const server = createStaticServer(ROOT, (e) => httpEvents.push(e));
await new Promise((resolve, reject) => {
  server.once('error', reject);
  server.listen(0, '127.0.0.1', resolve);
});
const port = server.address().port;
const base = `http://127.0.0.1:${port}`;
console.log(`\n=== 本地核验服务 ${base} ===\n`);

async function getText(path) {
  const res = await fetch(base + path, { cache: 'no-store' });
  const text = await res.text();
  return { status: res.status, text, headers: res.headers };
}
async function getBytes(path) {
  const res = await fetch(base + path, { cache: 'no-store' });
  const buf = new Uint8Array(await res.arrayBuffer());
  return { status: res.status, bytes: buf.byteLength, contentType: res.headers.get('content-type') ?? '' };
}
function normalizeSpec(fromPath, spec) {
  if (!spec.startsWith('.')) return null; // 裸模块说明符（本项目无第三方依赖）
  const dir = fromPath.split('/').slice(0, -1).join('/');
  const out = [];
  for (const part of `${dir}/${spec}`.split('/')) {
    if (part === '' || part === '.') continue;
    if (part === '..') out.pop();
    else out.push(part);
  }
  return `/${out.join('/')}`;
}

try {
  // ---------- 1. 入口与资源可达性 ----------
  console.log('— 1. 静态入口与资源 —');
  const pages = ['/', '/index.html', '/reader.html', '/console.html', '/tests/browser-tests.html', '/README.md'];
  for (const p of pages) {
    const r = await getText(p);
    check(`GET ${p} → 200`, r.status === 200, `status=${r.status}`);
  }
  const assets = ['/assets/styles.css', '/assets/reader.js', '/assets/console.js', '/src/core.js', '/src/replay.js', '/src/materials.js', '/data/alerts.json', '/data/sample-input.json', '/data/sample-cases.json'];
  for (const p of assets) {
    const r = await getText(p);
    check(`GET ${p} → 200`, r.status === 200, `status=${r.status}`);
  }
  for (const [key, file] of [['old', 'old-main.sym'], ['new', 'new-main.sym']]) {
    const r = await getBytes(`/private/${file}`);
    check(`私有资料 ${file} 状态 200 且恰好 4096 B`, r.status === 200 && r.bytes === 4096,
      `status=${r.status} bytes=${r.bytes} type=${r.contentType}`);
  }
  const alerts = JSON.parse((await getText('/data/alerts.json')).text);
  check('夹具 alerts.json 为 37 条数组', Array.isArray(alerts) && alerts.length === 37, `len=${alerts.length}`);
  const sampleDoc = JSON.parse((await getText('/data/sample-cases.json')).text);

  // 路径穿越防护：用原始 HTTP 请求发送未被 fetch/WHATWG 规范化的 `..` 路径
  const traversal = await new Promise((resolve) => {
    const req = http.request(
      { host: '127.0.0.1', port, method: 'GET', path: '/../../../../etc/passwd' },
      (res) => {
        let body = '';
        res.on('data', (c) => { body += c; });
        res.on('end', () => resolve({ status: res.statusCode, body }));
      },
    );
    req.on('error', () => resolve({ status: 0, body: '' }));
    req.end();
  });
  check('路径穿越原始请求被拦截（403/404 且不返回系统文件内容）',
    (traversal.status === 403 || traversal.status === 404) && !traversal.body.includes('root:'),
    `status=${traversal.status}`);

  // ---------- 2. 随题样例可观察顺序 ----------
  console.log('\n— 2. 随题样例序列（列 3 / 12 / 30）—');
  const sampleRows = sampleDoc.sequence.map((item) => ({ item, row: routeAlert(item.alert) }));
  for (const { item, row } of sampleRows) {
    const expectOk = Object.entries(item.expect).every(([k, v]) => row[k] === v);
    check(`样例 ${item.id}（${item.alert.release} 列${item.alert.column}）→ ${item.expect.verdict}`,
      row.status === 'ok' && expectOk, `actual=${row.verdict} segment=${row.segmentId}`);
  }
  const verdicts = sampleRows.map((x) => x.row.verdict);
  const idx = (v) => verdicts.indexOf(v);
  check('可观察顺序：无源(列3) 先于 折页(旧列12) 与 印章(新列12)，二者先于 页尾(列30)',
    idx('无源') === 0 && idx('折页') === 1 && idx('印章') === 2 && idx('页尾') >= 3,
    `verdicts=${verdicts.join(' / ')}`);
  console.log(`    样例结论链：${verdicts.join(' → ')}`);

  // ---------- 3. 37 条交错回放（真实 HTTP + 去重计量 + 旧资料延迟） ----------
  console.log('\n— 3. 37 条交错回放（HTTP 真实响应体计量）—');
  const eventSnapshot = httpEvents.length;
  const loader = makeDelayedHttpLoader({ old: 180, new: 30 }, { baseUrl: base });
  const store = createMaterialStore(loader);
  const t0 = Date.now();
  const { rows, metrics } = await runReplay(alerts, { store });
  const elapsed = Date.now() - t0;

  check('回放行数 = 37', rows.length === 37, `rows=${rows.length} elapsed=${elapsed}ms`);
  check('37 条全部路由成功（夹具均为合法输入）', rows.every((r) => r.status === 'ok'),
    `invalid=${rows.filter((r) => r.status !== 'ok').length}`);
  const byId = Object.fromEntries(rows.map((r) => [r.alertId, r]));
  check('A01 旧·列3 → 无源', byId.A01.verdict === '无源' && byId.A01.releaseKey === 'old', byId.A01.rule);
  check('A03 旧·列12 → 折页（回到旧版）', byId.A03.verdict === '折页' && byId.A03.segmentId === 'fold');
  check('A02 新·列12 → 印章（回到新版）', byId.A02.verdict === '印章' && byId.A02.segmentId === 'seal');
  check('A04/A05 列30 → 页尾（两版）', byId.A04.verdict === '页尾' && byId.A05.verdict === '页尾');
  check('A36 行/列对象位置（行12列12）→ 旧版折页', byId.A36.verdict === '折页' && byId.A36.row === 12);
  check('A37 “4:30” 行:列字符串 → 新版页尾', byId.A37.verdict === '页尾' && byId.A37.row === 4 && byId.A37.column === 30);

  check('资料 loader 仅调用 2 次（每版本一次，37 告警去重）', metrics.loaderCalls === 2,
    `loaderCalls=${metrics.loaderCalls} counts=${JSON.stringify(metrics.fetchCountByKey)}`);
  check('每版本私有资料各请求 1 次', metrics.fetchCountByKey.old === 1 && metrics.fetchCountByKey.new === 1,
    JSON.stringify(metrics.fetchCountByKey));
  check('私有正文字节 old=4096 / new=4096 / total=8192（上限 8192）',
    metrics.bytesByKey.old === 4096 && metrics.bytesByKey.new === 4096 && metrics.totalBytes === 8192 && metrics.totalBytes <= 8192,
    `bytes=${JSON.stringify(metrics.bytesByKey)} total=${metrics.totalBytes}`);
  check('旧资料延迟场景下到达顺序为 新 → 旧',
    metrics.arrivals.map((a) => a.key).join(',') === 'new,old',
    `arrivals=${metrics.arrivals.map((a) => `${a.key}@${a.order}`).join(' ')}`);
  check('37 条符号富化全部命中合成符号表', rows.every((r) => r.symbolInfo && r.symbolInfo.found),
    `missing=${rows.filter((r) => r.symbolInfo && !r.symbolInfo.found).length}`);

  // 服务端访问日志层面的独立计数（回放窗口内；finish 埋点与客户端收包有事件循环竞态，轮询等待）
  let replayEvents = [];
  let privateEvents = [];
  const eventDeadline = Date.now() + 1000;
  while (Date.now() < eventDeadline) {
    replayEvents = httpEvents.slice(eventSnapshot);
    privateEvents = replayEvents.filter((e) => e.path.startsWith('/private/'));
    if (privateEvents.length >= 2) break;
    await new Promise((r) => setTimeout(r, 20));
  }
  const countPath = (p) => privateEvents.filter((e) => e.path === p).length;
  check('服务端日志：回放窗口内 old-main.sym 仅 1 次 GET 200/4096B',
    countPath('/private/old-main.sym') === 1 &&
    privateEvents.find((e) => e.path === '/private/old-main.sym')?.status === 200 &&
    privateEvents.find((e) => e.path === '/private/old-main.sym')?.bytes === 4096,
    `events=${JSON.stringify(privateEvents)}`);
  check('服务端日志：回放窗口内 new-main.sym 仅 1 次 GET 200/4096B',
    countPath('/private/new-main.sym') === 1 &&
    privateEvents.find((e) => e.path === '/private/new-main.sym')?.status === 200 &&
    privateEvents.find((e) => e.path === '/private/new-main.sym')?.bytes === 4096,
    `privateEventCount=${privateEvents.length}`);
  const serverPrivateBytes = privateEvents.reduce((sum, e) => sum + (e.bytes ?? 0), 0);
  check('服务端记录的私有正文流量合计 = 8192 B', serverPrivateBytes === 8192, `serverBytes=${serverPrivateBytes}`);

  // ---------- 4. 到达顺序无关（反向调度纯内存对照） ----------
  console.log('\n— 4. 乱序到达一致性 —');
  const reverseStore = createMaterialStore((key) => new Promise((resolve) => {
    setTimeout(() => resolve({ key, url: `memory:${key}`, bytes: 4096, symbols: new Map() }), key === 'old' ? 10 : 160);
  }));
  const reverse = await runReplay(alerts, { store: reverseStore });
  check('反向到达顺序（旧先到/新晚到）下路由投影与延迟旧资料回放完全一致',
    JSON.stringify(routingProjection(rows)) === JSON.stringify(routingProjection(reverse.rows)),
    `reverseArrivals=${reverse.metrics.arrivals.map((a) => a.key).join('→')}`);

  // ---------- 5. 读者页模块图隐私审计 ----------
  console.log('\n— 5. 普通读者页隐私边界（模块图审计）—');
  const readerHtml = (await getText('/reader.html')).text;
  check('reader.html 无 /private/ 资源标签，也不引用 materials/replay 模块（说明文字中的路径不算请求）',
    !/<(?:script|link|img|iframe|audio|video)[^>]*\s(?:src|href)\s*=\s*["'][^"']*\/private\//i.test(readerHtml) &&
    !readerHtml.includes('materials.js') && !readerHtml.includes('replay.js'));
  const queue = ['/assets/reader.js'];
  const visited = new Set();
  const graph = [];
  const graphTexts = new Map();
  while (queue.length) {
    const p = queue.shift();
    if (visited.has(p)) continue;
    visited.add(p);
    const r = await getText(p);
    if (r.status !== 200) { check(`模块图资源 ${p} 可达`, false, `status=${r.status}`); continue; }
    graph.push(p);
    graphTexts.set(p, r.text);
    const specs = [
      ...[...r.text.matchAll(/from\s*['"]([^'"]+)['"]/g)].map((m) => m[1]),
      ...[...r.text.matchAll(/import\s*['"]([^'"]+)['"]/g)].map((m) => m[1]),
    ];
    for (const spec of specs) {
      const resolved = normalizeSpec(p, spec);
      if (resolved && !visited.has(resolved)) queue.push(resolved);
    }
  }
  console.log(`    读者模块图：${graph.join(' , ')}`);
  check('读者模块图闭包精确等于 reader.js + 公开 core.js（私有加载器/回放引擎不在图中）',
    graph.length === 2 && graph.includes('/assets/reader.js') && graph.includes('/src/core.js'));
  const loaderCodeLeak = [...graphTexts.values()].some((t) =>
    /createMaterialStore|httpLoadMaterial|MATERIAL_CATALOG|runReplay/.test(t) ||
    /fetch\s*\([^)]*\/private\//.test(t));
  check('读者模块图不含私有资料加载/回放代码，也不 fetch /private/', !loaderCodeLeak);

  // ---------- 6. 外部 URL 扫描（运行时交付物） ----------
  console.log('\n— 6. 离线/localhost 边界扫描 —');
  const runtimePaths = ['/', '/index.html', '/reader.html', '/console.html', '/tests/browser-tests.html',
    '/assets/styles.css', '/assets/reader.js', '/assets/console.js', '/src/core.js', '/src/replay.js', '/src/materials.js',
    '/data/alerts.json', '/data/sample-cases.json', '/data/sample-input.json'];
  const externalHits = [];
  const urlRe = /https?:\/\/[^\s"'`)\\]]+/g;
  for (const p of runtimePaths) {
    const t = (await getText(p)).text;
    for (const m of t.matchAll(urlRe)) {
      const url = m[0];
      if (!/^https?:\/\/(127\.0\.0\.1|localhost)([:/]|$)/.test(url)) externalHits.push(`${p}: ${url}`);
    }
  }
  check('所有运行时资源中的 URL 均为 localhost 或无外部 URL', externalHits.length === 0,
    externalHits.length ? externalHits.slice(0, 5).join('；') : 'no external URL');
} catch (err) {
  check('核验脚本自身无异常', false, err?.stack ?? String(err));
} finally {
  server.close();
}

// ---------- 汇总与报告 ----------
const passed = results.filter((r) => r.pass).length;
const failed = results.length - passed;
const report = {
  generatedAt: new Date().toISOString(),
  base,
  total: results.length,
  passed,
  failed,
  checks: results,
};
writeFileSync(join(HERE, '.last-verification.json'), JSON.stringify(report, null, 2));
console.log(`\n=== 核验汇总：${passed}/${results.length} 通过，${failed} 失败 ===`);
if (failed > 0) {
  console.log('失败项：');
  for (const r of results.filter((x) => !x.pass)) console.log(`  - ${r.name}${r.detail ? `（${r.detail}）` : ''}`);
  process.exit(1);
}
console.log('ALL VERIFICATION CHECKS PASSED');
