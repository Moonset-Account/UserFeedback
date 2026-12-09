#!/usr/bin/env node
/*!
 * tools/verify-deliverable.js —— 交付物防御性核验（可重复运行）。
 *
 * 核验项：
 *   1. 构建产物与两个 buildId 隔离；
 *   2. 公开摘要文件 <= 2048 字节，且结构仅含允许字段；
 *   3. dist/public 全目录不含校准原文（标记/中文段落/源码字面量），不含 sourcesContent；
 *   4. 阳性对照：fixtures/customer-sample-7057.json 恰好 7057 字节且确实含校准原文；
 *   5. 启动仅回环的本地静态服务，对【真实 HTTP 响应体】重复 2/3/4 检查
 *      （即“公开下载的响应里不得出现校准原文”），并检查入口页可达；
 *   6. 内部包按设计包含原文（边界对照）。
 * 退出码 0 全部通过；否则 1。
 */
const fs = require('fs');
const path = require('path');
const http = require('http');
const M = require('../src/mapping/mapper');
const { buildAll, ROOT } = require('./build');
const { makeLeakySample, TARGET_BYTES } = require('./make-leaky-sample');
const { startStaticServer } = require('./http-server');

const results = [];
function check(name, cond, detail) {
  results.push({ name: name, ok: !!cond, detail: detail || '' });
  console.log((cond ? '  ✓ ' : '  ✗ ') + name + (detail ? ' — ' + detail : ''));
}

function walkFiles(dir, predicate, out) {
  out = out || [];
  if (!fs.existsSync(dir)) return out;
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const abs = path.join(dir, ent.name);
    if (ent.isDirectory()) walkFiles(abs, predicate, out);
    else if (!predicate || predicate(ent.name)) out.push(abs);
  }
  return out;
}

function sensitiveTokens() {
  const tokens = new Set();
  for (const ch of ['a', 'b']) {
    const file = path.join(ROOT, 'src', 'build-' + ch, 'units', 'calibration-core.js');
    const content = fs.readFileSync(file, 'utf8');
    const marker = content.match(/CALIB_ORIGINAL_TEXT_MARKER\s*=\s*'([^']+)'/);
    if (marker) tokens.add(marker[1]);
    const lit = /'([^'\n]{6,})'/g;
    let m;
    while ((m = lit.exec(content)) !== null) {
      const t = m[1];
      if (/[一-鿿]/.test(t) || t.includes('CALIB_') || t.includes('MARKER')) tokens.add(t);
    }
  }
  return Array.from(tokens);
}

function hitToken(text, tokens) {
  for (const t of tokens) if (t && text.includes(t)) return t;
  return null;
}

function httpGet(baseUrl, urlPath) {
  return new Promise((resolve, reject) => {
    const req = http.get(baseUrl + urlPath, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
    });
    req.on('error', reject);
    req.setTimeout(10000, () => req.destroy(new Error('HTTP 超时: ' + urlPath)));
  });
}

async function main() {
  console.log('=== 交付核验：重建确定性产物 ===');
  const built = buildAll();
  makeLeakySample();
  const tokens = sensitiveTokens();
  check('敏感词表非空且含校准标记', tokens.some((t) => t.includes('CALIB_ORIGINAL_TEXT_MARKER')), tokens.length + ' 个片段');

  const [A, B] = built.results;
  check('A/B buildId 不同', A.buildId !== B.buildId, A.buildId + ' vs ' + B.buildId);

  // ---- 磁盘：公开摘要大小与内容 ----
  for (const r of [A, B]) {
    const file = path.join(ROOT, 'dist/public', 'public-summary.' + r.cfg.label + '.json');
    const raw = fs.readFileSync(file, 'utf8');
    const bytes = M.byteLength(raw);
    check('公开摘要 ' + r.cfg.label + ' <= 2048B', bytes <= M.PUBLIC_SUMMARY_MAX_BYTES, bytes + ' B');
    const json = JSON.parse(raw);
    check('摘要 ' + r.cfg.label + ' 格式与 buildId 自洽',
      json.format === 'location-summary/1' && json.buildId === r.buildId && Array.isArray(json.lines),
      json.buildId);
    check('摘要 ' + r.cfg.label + ' 无 sourcesContent/sources 字段',
      !('sourcesContent' in json) && !('sources' in json));
    const hit = hitToken(raw, tokens);
    check('摘要 ' + r.cfg.label + ' 不含校准原文', hit === null, hit ? '命中: ' + hit : 'clean');
  }

  const publicFiles = walkFiles(path.join(ROOT, 'dist/public'), (n) => /\.(json|txt|js|html|map)$/.test(n));
  let publicLeak = null;
  for (const f of publicFiles) {
    const text = fs.readFileSync(f, 'utf8');
    const hit = hitToken(text, tokens);
    if (hit) { publicLeak = path.relative(ROOT, f) + ' => ' + hit; break; }
    if (text.includes('sourcesContent')) { publicLeak = path.relative(ROOT, f) + ' => sourcesContent'; break; }
  }
  check('dist/public 全目录无校准原文/无 sourcesContent', publicLeak === null, publicLeak || publicFiles.length + ' 个文件均干净');

  // ---- 阳性对照 ----
  const samplePath = path.join(ROOT, 'fixtures', 'customer-sample-7057.json');
  const sampleRaw = fs.readFileSync(samplePath, 'utf8');
  const sampleBytes = M.byteLength(sampleRaw);
  check('客户样例恰好 7057 字节', sampleBytes === TARGET_BYTES, sampleBytes + ' B');
  check('7057 样例可读出国标校准标记（阳性对照）', sampleRaw.includes('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057'));
  check('7057 样例含中文校准原文（阳性对照）', sampleRaw.includes('【内部校准原文·第2段】'));
  check('扫描器能命中 7057 样例', hitToken(sampleRaw, tokens) !== null);
  const internalRaw = fs.readFileSync(path.join(ROOT, 'dist/internal/location-package.buildA.json'), 'utf8');
  check('内部包按设计包含校准原文（边界对照）', internalRaw.includes('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057'));

  // ---- 真实 HTTP 响应核验 ----
  console.log('\n=== 启动回环静态服务并核验 HTTP 响应体 ===');
  const srv = await startStaticServer({ port: 0, host: '127.0.0.1' });
  console.log('静态服务: ' + srv.baseUrl + '/');
  try {
    const indexResp = await httpGet(srv.baseUrl, '/dist/packages.json');
    check('GET /dist/packages.json 200', indexResp.status === 200, String(indexResp.status));
    const indexJson = JSON.parse(indexResp.body.toString('utf8'));

    const entry = await httpGet(srv.baseUrl, '/web/index.html');
    check('GET /web/index.html 200 且为实验入口',
      entry.status === 200 && entry.body.toString('utf8').includes('LocationLab'), String(entry.status));

    for (const key of ['A', 'B']) {
      const meta = indexJson.packages[key];
      const pub = await httpGet(srv.baseUrl, meta.publicSummary);
      const bodyText = pub.body.toString('utf8');
      check('HTTP 公开摘要 build' + key + ' 状态 200', pub.status === 200, String(pub.status));
      check('HTTP 公开摘要 build' + key + ' 响应体 <= 2048B', pub.body.length <= M.PUBLIC_SUMMARY_MAX_BYTES,
        pub.body.length + ' B，Content-Length=' + pub.headers['content-length']);
      check('HTTP 公开摘要 build' + key + ' 响应体无校准原文', hitToken(bodyText, tokens) === null,
        hitToken(bodyText, tokens) || 'clean');

      const internal = await httpGet(srv.baseUrl, meta.internalPackage);
      check('HTTP 内部包 build' + key + ' 200 且含校准原文（内部边界）',
        internal.status === 200 && internal.body.toString('utf8').includes('CALIB_ORIGINAL_TEXT_MARKER'),
        internal.status + ' / ' + internal.body.length + 'B');
    }

    const sampleResp = await httpGet(srv.baseUrl, '/fixtures/customer-sample-7057.json');
    check('HTTP 7057 样例响应体恰为 7057B 且含原文（复现题面证据）',
      sampleResp.status === 200 && sampleResp.body.length === TARGET_BYTES &&
      sampleResp.body.toString('utf8').includes('【内部校准原文·第2段】'),
      sampleResp.status + ' / ' + sampleResp.body.length + 'B');

    const mapperResp = await httpGet(srv.baseUrl, '/src/mapping/mapper.js');
    check('共享映射核心可经 HTTP 加载（浏览器入口依赖）',
      mapperResp.status === 200 && mapperResp.body.toString('utf8').includes('mapStackWithSummary'),
      String(mapperResp.status));
  } finally {
    await new Promise((resolve) => srv.server.close(resolve));
  }

  const failed = results.filter((r) => !r.ok);
  console.log('\n================ 核验汇总 ================');
  console.log('通过 ' + (results.length - failed.length) + ' / 失败 ' + failed.length);
  if (failed.length) {
    console.log('VERIFY FAILED:');
    for (const f of failed) console.log('  - ' + f.name + (f.detail ? ' (' + f.detail + ')' : ''));
    process.exitCode = 1;
  } else {
    console.log('VERIFY OK：公开下载响应无校准原文，公开摘要 <= 2KiB，构建指纹隔离就绪。');
  }
}

main().catch((e) => {
  console.error('核验脚本异常:', e && e.stack ? e.stack : e);
  process.exit(1);
});
