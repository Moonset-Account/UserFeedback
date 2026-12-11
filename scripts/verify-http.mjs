#!/usr/bin/env node
// 端到端 HTTP 核验（零依赖）：
//   node scripts/verify-http.mjs                 # 自动在随机端口起内置服务器并核验
//   BASE_URL=http://127.0.0.1:8123 node scripts/verify-http.mjs   # 核验已运行的 server.mjs
// 核验内容对应题面可观察结果：
//   - 公开入口与四个生成包可经 HTTP 打开，第 42 行锚点不变；
//   - 两份定位资料响应字节各自 ≤1024、合计 ≤2048；
//   - 模拟公开端外发的 4 条 headline 报告（严格三字段）被收集；
//   - 落盘内容不得包含合成源稿正文/私有标记；脏字段被收集器剥离；
//   - web/ 公开端文件不含内部资料路径。

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../server.mjs';
import { BUILDS, DRAFT_CANARIES } from '../shared/fixture-constants.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond, detail });
  console.log(`${cond ? '  ✅' : '  ❌'} ${name}${detail ? ` — ${detail}` : ''}`);
}

let server = null;
let base = process.env.BASE_URL;
let captureFile = null;
if (!base) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'thumb-verify-'));
  captureFile = path.join(tmp, 'captured.jsonl');
  server = createServer({ captureFile, log: () => {} });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${server.address().port}`;
  console.log(`（内置核验服务器 ${base}，收集文件 ${captureFile}）`);
}

try {
  console.log('\n[1] 基础路由');
  const health = await fetch(`${base}/api/health`).then((r) => r.json());
  check('GET /api/health = ok', health.ok === true);

  const publicRoutes = [
    '/web/index.html', '/web/styles.css', '/web/public-app.js',
    '/web/scenario-engine.mjs', '/web/request-audit.mjs',
    '/web/workers/thumb-a.bundle.js', '/web/workers/thumb-b.bundle.js',
    '/web/mains/main-a.bundle.js', '/web/mains/main-b.bundle.js',
    '/internal/diagnostic.html', '/internal/diagnostic.css', '/internal/diagnostic.js',
    '/internal/fixtures/reports-37.json',
  ];
  for (const route of publicRoutes) {
    const res = await fetch(`${base}${route}`);
    check(`GET ${route} = 200`, res.status === 200, `status=${res.status}`);
  }

  console.log('\n[2] 生成行锚点（HTTP 响应体第 42 行）');
  for (const rel of ['web/workers/thumb-a.bundle.js', 'web/workers/thumb-b.bundle.js', 'web/mains/main-a.bundle.js', 'web/mains/main-b.bundle.js']) {
    const text = await (await fetch(`${base}/${rel}`)).text();
    const line42 = text.split('\n')[41] ?? '';
    check(`${rel}:42 为 throw`, /throw new Error/.test(line42), line42.trim().slice(0, 70));
  }

  console.log('\n[3] 私有定位资料字节预算（仅诊断端按需加载）');
  let mapTotal = 0;
  for (const b of BUILDS) {
    const res = await fetch(`${base}${b.mapUrl}`);
    const buf = await res.arrayBuffer();
    mapTotal += buf.byteLength;
    const doc = JSON.parse(new TextDecoder().decode(buf));
    check(`${b.mapFile} 可解析且指纹匹配`, doc.fp === b.fp);
    check(`${b.mapFile} ${buf.byteLength}B ≤ 1024`, buf.byteLength <= 1024);
    check(`${b.mapFile} worker#42→${b.draftId}:${b.id === 'A' ? 7 : 11}`,
      doc.rows.some((r) => r.e === 'thumb-worker/renderThumbnail' && r.l === 42 && r.n === (b.id === 'A' ? 7 : 11)));
  }
  check(`两份资料合计 ${mapTotal}B ≤ 2048B`, mapTotal <= 2048);

  console.log('\n[4] 模拟公开端冷开场景外发的 4 条 headline 报告');
  const headlines = [
    { fp: BUILDS[0].fp, entry: 'main/renderThumbnail', line: 42 },
    { fp: BUILDS[1].fp, entry: 'main/renderThumbnail', line: 42 },
    { fp: BUILDS[1].fp, entry: 'thumb-worker/renderThumbnail', line: 42 },
    { fp: BUILDS[0].fp, entry: 'thumb-worker/renderThumbnail', line: 42 },
  ];
  for (const r of headlines) {
    const res = await fetch(`${base}/api/reports`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(r) });
    check(`POST 报告 ${r.fp.slice(-4)} ${r.entry}#${r.line}`, res.status === 200);
  }
  // 脏载荷：模拟上游误带源稿标记与多余字段。
  const dirty = { ...headlines[3], sourceBody: fs.readFileSync(path.join(ROOT, 'internal/drafts/jia.txt'), 'utf8').split('\n')[1], stack: 'x' };
  const dirtyRes = await fetch(`${base}/api/reports`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(dirty) });
  check('带源稿正文的脏载荷被接收但收集器只保留三字段', dirtyRes.status === 200);
  const badRes = await fetch(`${base}/api/reports`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ fp: 'x', entry: 'e' }) });
  check('缺 line 的非法报告返回 422', badRes.status === 422);

  console.log('\n[5] 落盘内容泄漏扫描');
  // 核验已运行服务器时，读取默认收集文件；内置服务器读取临时文件。
  const capturePath = captureFile ?? path.join(ROOT, 'data/captured-reports.jsonl');
  if (fs.existsSync(capturePath)) {
    const raw = fs.readFileSync(capturePath, 'utf8');
    const leaks = DRAFT_CANARIES.filter((c) => raw.includes(c));
    check('收集落盘不含合成源稿私有标记', leaks.length === 0, leaks.join(','));
    const draftLines = BUILDS.flatMap((b) => fs.readFileSync(path.join(ROOT, 'internal/drafts', b.draftFile), 'utf8').split('\n').map((l) => l.trim()).filter((l) => l.length >= 12));
    const bodyLeaks = draftLines.filter((line) => raw.includes(line));
    check('收集落盘不含任何源稿整行正文', bodyLeaks.length === 0, bodyLeaks[0]?.slice(0, 60));
    const lines = raw.trim().split('\n').filter(Boolean);
    const allMinimal = lines.every((l) => {
      const env = JSON.parse(l);
      return env.report && Object.keys(env.report).sort().join(',') === 'entry,fp,line';
    });
    check(`每条落盘信封的 report 恰为三字段（${lines.length} 行）`, allMinimal);
  } else {
    check('收集文件存在（运行 server.mjs 后应生成 data/captured-reports.jsonl）', false, capturePath);
  }

  console.log('\n[6] 公开端静态边界');
  const webFiles = [];
  const walk = (dir) => { for (const n of fs.readdirSync(dir)) { const p = path.join(dir, n); fs.statSync(p).isDirectory() ? walk(p) : webFiles.push(p); } };
  walk(path.join(ROOT, 'web'));
  const banned = [/internal\/maps/, /internal\/drafts/, /build-[ab]\.map\.json/, /DRAFT-JIA|DRAFT-YI/, /_PRIVATE_BODY/];
  let staticClean = true;
  for (const f of webFiles) {
    const text = fs.readFileSync(f, 'utf8');
    for (const re of banned) if (re.test(text)) { staticClean = false; console.log(`    禁含 ${re}: ${path.relative(ROOT, f)}`); }
  }
  check('web/ 全部文件不含内部资料路径/稿号/完整私有标记', staticClean, `${webFiles.length} 个文件`);
  const coreText = fs.readFileSync(path.join(ROOT, 'shared/diagnostic-core.mjs'), 'utf8') + fs.readFileSync(path.join(ROOT, 'shared/report-schema.mjs'), 'utf8');
  check('公开页模块图所用 shared 核心不含 /internal 路径', !/\/internal\//.test(coreText));
} finally {
  if (server) await new Promise((r) => server.close(r));
}

const failed = results.filter((r) => !r.ok);
console.log(`\n核验结果：${results.length - failed.length}/${results.length} 通过`);
if (failed.length) {
  console.error('FAILED:', failed.map((f) => f.name).join('; '));
  process.exit(1);
}
console.log('VERIFY-HTTP: ALL CHECKS PASSED');
