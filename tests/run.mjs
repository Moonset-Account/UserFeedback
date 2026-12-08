#!/usr/bin/env node
/**
 * 发布预检台测试套件（零依赖，Node >=16 可运行；也可在 Node 24 下运行）。
 *
 * 运行：node tests/run.mjs   （或 npm test）
 *
 * 覆盖：
 *  A. 纯函数单元：相对目录解析（含 ../ 多级）、查询串/页内标记剥离、来源白名单、glob；
 *  B. HTML 解析：可见标签提取、注释不计入、实体还原、无引号属性、内联样式 url()；
 *  C. 真实 HTTP 集成：启动仓库静态服务，对 samples/precheck.config.json 的全部 profile
 *     跑引擎并断言题面验收口径（release-bad 恰好 4 个越界资源；release-clean 0 发现且 404；
 *     四类边界夹具分别命中预期 code；外部引用绝不发起请求）；
 *  D. 目录清点：递归 listing 能发现深层 .map 与 lab 试验件；
 *  E. 性能：运行时生成约 60+ 文件的双站树并经真实 HTTP 核对，断言耗时与请求规模；
 *  F. 防御性数据最小化：浏览器入口表面不含任何外部 URL 字面量。
 *
 * 所有网络访问均为 127.0.0.1 随机端口；不安装依赖、不访问外部。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { createStaticServer } from '../src/server/static-server.mjs';
import { createNodeHttpAdapter } from '../src/core/http-node.mjs';
import { runProfile } from '../src/core/engine.mjs';
import { resolveReference, globMatch } from '../src/core/resolve.mjs';
import { parseHtmlReferences, parseAttributes, extractCssUrls, looksLikePagePath } from '../src/core/parse-html.mjs';
import { listDirectory, parseListingAnchors } from '../src/core/listing.mjs';

const workspaceRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

let passed = 0;
let failed = 0;
const failures = [];
const sectionNames = [];

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (err) {
    failed += 1;
    failures.push({ name, err });
    console.log(`  ✗ ${name}\n    ${String(err && err.stack || err).split('\n').slice(0, 4).join('\n    ')}`);
  }
}

function section(name) {
  sectionNames.push(name);
  console.log(`\n■ ${name}`);
}

// ---------------------------------------------------------------- 启动主服务
const server = await createStaticServer({ root: workspaceRoot, host: '127.0.0.1', port: 0 });
const baseUrl = server.url; // 以 / 结尾
const http = createNodeHttpAdapter();
const configUrl = `${baseUrl}samples/precheck.config.json`;

const configRes = await http.get(configUrl);
assert.equal(configRes.status, 200, '配置应可经 HTTP 获取');
const config = JSON.parse(configRes.text);

console.log(`\n发布预检台测试套件`);
console.log(`静态服务：${baseUrl}（工作区 ${workspaceRoot}）`);

const runProfileById = async (id, adapter = http) =>
  runProfile(config.profiles[id], {
    configBaseUrl: configUrl,
    http: adapter,
    allowedHosts: config.originPolicy.allowHosts,
  });

const codesOf = (report) => report.findings.map((f) => f.code);
const countCodes = (report) => report.findings.reduce((acc, f) => {
  acc[f.code] = (acc[f.code] || 0) + 1;
  return acc;
}, {});

// ---------------------------------------------------------------- A. URL 解析
section('A. 引用解析：相对目录 / 查询串 / 页内标记 / 来源白名单');

await test('同级相对目录 + 查询串：路径正确且保留 search', () => {
  const r = resolveReference({
    pageUrl: `${baseUrl}samples/release-bad/alpha/index.html`,
    ref: './assets/js/app.js?rel=entry&v=1.0.0',
    allowedRoots: [`${baseUrl}samples/release-bad/`],
    allowedHosts: ['127.0.0.1', 'localhost'],
  });
  assert.equal(r.ok, true);
  assert.equal(r.kind, 'relative');
  assert.equal(r.pathname, '/samples/release-bad/alpha/assets/js/app.js');
  assert.equal(r.search, '?rel=entry&v=1.0.0');
  assert.equal(r.requestUrl, `${baseUrl}samples/release-bad/alpha/assets/js/app.js?rel=entry&v=1.0.0`);
  assert.equal(r.relToRoot, 'alpha/assets/js/app.js');
  assert.equal(r.withinRoot, true);
});

await test('深层页面的 ../ 与 ../../ 多级相对目录归一化', () => {
  const page = `${baseUrl}samples/release-bad/alpha/pages/guide.html`;
  const a = resolveReference({ pageUrl: page, ref: '../assets/css/site.css?page=guide', allowedRoots: [`${baseUrl}samples/release-bad/`] });
  assert.equal(a.pathname, '/samples/release-bad/alpha/assets/css/site.css');
  assert.equal(a.relToRoot, 'alpha/assets/css/site.css');

  const b = resolveReference({ pageUrl: page, ref: '../../shared/ui-kit.css?kit=1', allowedRoots: [`${baseUrl}samples/release-bad/`] });
  assert.equal(b.pathname, '/samples/release-bad/shared/ui-kit.css');
  assert.equal(b.relToRoot, 'shared/ui-kit.css');
  assert.equal(b.withinRoot, true);
});

await test('页内标记 #fragment 在请求 URL 中被剥离、路径身份不含 hash', () => {
  const r = resolveReference({
    pageUrl: `${baseUrl}samples/release-bad/alpha/index.html`,
    ref: './img/logo.svg#brand',
    allowedRoots: [`${baseUrl}samples/release-bad/`],
  });
  assert.equal(r.hash, '#brand');
  assert.equal(r.requestUrl, `${baseUrl}samples/release-bad/alpha/img/logo.svg`);
  assert.ok(!r.requestUrl.includes('#'));
  assert.equal(r.pathname, '/samples/release-bad/alpha/img/logo.svg');
});

await test('纯 #anchor 与 ?query-only 引用解析到当前页面路径', () => {
  const page = `${baseUrl}samples/fixtures/boundary/pages/help.html`;
  const hashOnly = resolveReference({ pageUrl: page, ref: '#faq' });
  assert.equal(hashOnly.kind, 'hash-only');
  assert.equal(hashOnly.pathname, '/samples/fixtures/boundary/pages/help.html');
  assert.equal(hashOnly.requestUrl, page);

  const queryOnly = resolveReference({ pageUrl: page, ref: '?x=1' });
  assert.equal(queryOnly.kind, 'query-only');
  assert.equal(queryOnly.pathname, '/samples/fixtures/boundary/pages/help.html');
  assert.equal(queryOnly.search, '?x=1');
});

await test('外部主机引用被来源白名单阻止且不产生 requestUrl', () => {
  const r = resolveReference({ pageUrl: `${baseUrl}site/index.html`, ref: 'https://external.test/synthetic.js' });
  assert.equal(r.blocked, true);
  assert.equal(r.blockReason, 'EXTERNAL_ORIGIN_NOT_ALLOWED');
  assert.equal(r.requestUrl, null);
});

await test('非 http 协议（mailto/data/javascript）标记为跳过而非错误', () => {
  for (const ref of ['mailto:a@b.invalid', 'data:text/plain,hi', 'javascript:void(0)', 'tel:+1000']) {
    const r = resolveReference({ pageUrl: `${baseUrl}a/index.html`, ref });
    assert.equal(r.ok, true, ref);
    assert.equal(r.kind, 'non-http-scheme', ref);
    assert.equal(r.requestUrl, null, ref);
  }
});

await test('glob 规则匹配四类禁止路径且不误伤同名公共资源', () => {
  assert.equal(globMatch('**/*.map', 'alpha/assets/shared/widget.js.map'), true);
  assert.equal(globMatch('**/*.map', 'beta/assets/shared/widget.js'), false);
  assert.equal(globMatch('**/assets/lab/**', 'alpha/assets/lab/widget-experiment.js'), true);
  assert.equal(globMatch('**/assets/lab/**', 'alpha/assets/js/app.js'), false);
  assert.equal(globMatch('**/assets/shared/widget.js', 'beta/assets/shared/widget.js'), true);
});

// ---------------------------------------------------------------- B. HTML 解析
section('B. HTML 可见入口解析');

await test('提取 script/link/img/a 引用并保留原始查询串', () => {
  const html = fs.readFileSync(path.join(workspaceRoot, 'samples/release-bad/alpha/index.html'), 'utf8');
  const refs = parseHtmlReferences(html);
  const raw = refs.map((r) => r.rawRef);
  assert.ok(raw.includes('./assets/css/site.css?v=20261209'));
  assert.ok(raw.includes('./assets/shared/widget.js?v=1.4.0-alpha'));
  assert.ok(raw.includes('./img/logo.svg#brand'));
  assert.ok(raw.includes('./pages/guide.html#faq'));
  const pageLink = refs.find((r) => r.rawRef === './pages/guide.html#faq');
  assert.equal(pageLink.role, 'page');
  const script = refs.find((r) => r.tag === 'script' && r.rawRef.includes('widget.js'));
  assert.equal(script.role, 'asset');
});

await test('HTML 注释中的入口不算可见引用', () => {
  const html = '<!-- <script src="commented-experiment.js"></script> -->\n<script src="real.js"></script>';
  const refs = parseHtmlReferences(html);
  assert.equal(refs.length, 1);
  assert.equal(refs[0].rawRef, 'real.js');
});

await test('支持单引号/无引号属性与 HTML 实体还原', () => {
  const attrs = parseAttributes(`href='./a.js?x=1&amp;y=2' src=./b.css`);
  assert.equal(attrs.get('href'), './a.js?x=1&y=2');
  assert.equal(attrs.get('src'), './b.css');
  const refs = parseHtmlReferences(`<link href="./c.css?a=1&amp;b=2"><img src=./d.svg>`);
  assert.ok(refs.some((r) => r.rawRef === './c.css?a=1&b=2'));
  assert.ok(refs.some((r) => r.rawRef === './d.svg'));
});

await test('提取内联 style 块与 style 属性中的 url()', () => {
  const css = extractCssUrls('background: url("/img/bg.png") repeat; url(\'./x.svg\')');
  assert.deepEqual(css, ['/img/bg.png', './x.svg']);
  const refs = parseHtmlReferences('<style>.a{background:url(./inline.png)}</style><div style="background:url(./attr.png)"></div>');
  assert.ok(refs.some((r) => r.rawRef === './inline.png' && r.source === 'inline-style-block'));
  assert.ok(refs.some((r) => r.rawRef === './attr.png'));
});

await test('looksLikePagePath 区分页面与静态资源', () => {
  assert.equal(looksLikePagePath('/a/index.html'), true);
  assert.equal(looksLikePagePath('/a/pages/guide.html#faq'), true);
  assert.equal(looksLikePagePath('/a/pages/'), true);
  assert.equal(looksLikePagePath('/a/assets/app.js'), false);
  assert.equal(looksLikePagePath('/a/logo.svg'), false);
});

await test('目录清单锚点解析（类 Python 清单）', () => {
  const sample = '<html><ul><li><a href="../">../</a></li><li><a href="assets/">assets/</a></li><li><a href="index.html">index.html</a></li></ul></html>';
  const anchors = parseListingAnchors(sample);
  assert.deepEqual(anchors.map((a) => a.href), ['../', 'assets/', 'index.html']);
});

// ---------------------------------------------------------------- C. 真实 HTTP 集成
section('C. 真实 HTTP 端到端：全部 profile');

await test('服务根入口 index.html 与核心模块可经 HTTP 加载且 MIME 正确', async () => {
  const idx = await http.get(`${baseUrl}index.html`);
  assert.equal(idx.status, 200);
  assert.ok(idx.contentType.includes('text/html'));
  assert.ok(idx.text.includes('发布预检台'));
  const mod = await http.get(`${baseUrl}src/core/engine.mjs`);
  assert.equal(mod.status, 200);
  assert.ok(mod.contentType.includes('text/javascript'));
  assert.ok(mod.text.includes('runProfile'));
});

await test('release-bad：恰好 4 个错误发现，且正是题面四个越界资源', async () => {
  const report = await runProfileById('release-bad');
  assert.equal(report.ok, false);
  assert.equal(report.findings.length, 4, `实际发现：${JSON.stringify(report.findings.map((f) => [f.code, f.relPath]), null, 2)}`);
  assert.deepEqual(countCodes(report), {
    FORBIDDEN_LOCATOR_PACKAGE: 2,
    FORBIDDEN_EXPERIMENT: 2,
  });
  assert.deepEqual(report.findings.map((f) => f.relPath).sort(), [
    'alpha/assets/lab/widget-experiment.js',
    'alpha/assets/shared/widget.js.map',
    'beta/assets/lab/widget-experiment.js',
    'beta/assets/shared/widget.js.map',
  ].sort());
  for (const forbiddenCode of [
    'REF_BROKEN', 'CONTENT_MISMATCH', 'CONTENT_MARKER_MISSING', 'ENTRY_UNREACHABLE',
    'ORPHAN_RESOURCE', 'EXTERNAL_REFERENCE_BLOCKED', 'LISTING_ERROR', 'CHECK_LIMIT',
  ]) {
    assert.ok(!codesOf(report).includes(forbiddenCode), `不应出现 ${forbiddenCode}`);
  }
  // 页面实际引用的资源全部 2xx
  const badAssets = report.resources.filter((r) => r.kind === 'asset');
  assert.ok(badAssets.length >= 12, `应核验足够多的引用资源，实际 ${badAssets.length}`);
  assert.deepEqual(badAssets.filter((r) => r.status >= 400 || r.status === 0).map((r) => r.relPath), []);
  // 内容对应站点
  const alphaWidget = report.resources.find((r) => r.relPath === 'alpha/assets/shared/widget.js');
  const betaWidget = report.resources.find((r) => r.relPath === 'beta/assets/shared/widget.js');
  assert.ok(alphaWidget && alphaWidget.stamps.includes('alpha'));
  assert.ok(betaWidget && betaWidget.stamps.includes('beta'));
  // 四个负向目标都真实 GET 到 200
  assert.equal(report.forbiddenChecks.length, 4);
  assert.ok(report.forbiddenChecks.every((c) => c.downloadable && c.status === 200));
  // 四个可见入口页面都成功解析
  assert.equal(report.pageReports.length, 4);
  assert.ok(report.pageReports.every((p) => p.status === 200));
});

await test('release-clean：0 发现通过，四个探针均 404', async () => {
  const report = await runProfileById('release-clean');
  assert.equal(report.findings.length, 0, JSON.stringify(report.findings, null, 2));
  assert.equal(report.ok, true);
  assert.equal(report.probes.length, 4);
  assert.ok(report.probes.every((p) => p.status === 404 && p.downloadable === false));
  assert.equal(report.inventory.files.length, 15);
  assert.ok(report.inventory.every((f) => f.reachable), '整改目录每个文件都应在引用闭包内');
});

await test('fixture-boundary：多级相对目录/查询串/标记/实体全部正确，0 发现', async () => {
  const report = await runProfileById('fixture-boundary');
  assert.equal(report.findings.length, 0, JSON.stringify(report.findings, null, 2));
  assert.equal(report.ok, true);
  const app = report.resources.find((r) => r.relPath === 'assets/app.js');
  assert.ok(app, 'app.js 应被引用并核验');
  assert.equal(app.status, 200);
  assert.ok(app.stamps.includes('boundary'));
  const common = report.resources.find((r) => r.relPath === 'shared/common.css');
  assert.ok(common && common.status === 200, '../../shared 相对路径应解析到夹具根 shared');
  // 深层页面被链接闭包展开
  assert.ok(report.pageReports.some((p) => p.relPath === 'pages/help.html'));
});

await test('fixture-broken：精确报出 assets/missing.js 的 REF_BROKEN', async () => {
  const report = await runProfileById('fixture-broken');
  assert.ok(codesOf(report).includes('REF_BROKEN'));
  const broken = report.findings.find((f) => f.code === 'REF_BROKEN');
  assert.equal(broken.relPath, 'assets/missing.js');
  assert.equal(report.findings.filter((f) => f.code === 'REF_BROKEN').length, 1);
});

await test('fixture-mismatch：alpha 页面拿到 beta 标识组件 → CONTENT_MISMATCH', async () => {
  const report = await runProfileById('fixture-mismatch');
  const mm = report.findings.filter((f) => f.code === 'CONTENT_MISMATCH');
  assert.equal(mm.length, 1, JSON.stringify(report.findings, null, 2));
  assert.equal(mm[0].relPath, 'assets/widget.js');
  assert.ok(mm[0].message.includes('beta') && mm[0].message.includes('alpha'));
});

await test('fixture-external：外部引用被拦截且适配器从未请求 external.test', async () => {
  const extHttp = createNodeHttpAdapter();
  const report = await runProfileById('fixture-external', extHttp);
  assert.ok(codesOf(report).includes('EXTERNAL_REFERENCE_BLOCKED'));
  assert.ok(extHttp.requests.length > 0, '本地资源仍应被核验');
  assert.ok(
    extHttp.requests.every((u) => !u.includes('external.test')),
    `存在对外部目标的请求：${extHttp.requests.join(', ')}`,
  );
  assert.ok(extHttp.requests.every((u) => u.startsWith(baseUrl)));
  const localOk = report.resources.find((r) => r.relPath === 'assets/ok.js');
  assert.equal(localOk.status, 200);
});

// ---------------------------------------------------------------- D. 目录清点
section('D. 递归目录清点（真实 HTTP listing）');

await test('listDirectory 递归发现 alpha 深层的 map 与 lab 试验件', async () => {
  const listing = await listDirectory(http, `${baseUrl}samples/release-bad/alpha/`);
  assert.equal(listing.errors.length, 0);
  const rels = listing.files.map((f) => f.rel).sort();
  assert.ok(rels.includes('assets/shared/widget.js.map'));
  assert.ok(rels.includes('assets/lab/widget-experiment.js'));
  assert.ok(rels.includes('index.html'));
  assert.ok(rels.includes('pages/guide.html'));
  assert.equal(listing.files.length, 9);
});

await test('release-bad 根清点共 19 个文件，其中恰好 4 个命中禁止模式', async () => {
  const listing = await listDirectory(http, `${baseUrl}samples/release-bad/`);
  assert.equal(listing.files.length, 19);
  const forbidden = listing.files.filter((f) => globMatch('**/*.map', f.rel) || globMatch('**/assets/lab/**', f.rel));
  assert.equal(forbidden.length, 4);
});

await test('磁盘层断言：release-bad 四件齐备、release-clean 四件缺席', () => {
  const badPaths = [
    'samples/release-bad/alpha/assets/shared/widget.js.map',
    'samples/release-bad/alpha/assets/lab/widget-experiment.js',
    'samples/release-bad/beta/assets/shared/widget.js.map',
    'samples/release-bad/beta/assets/lab/widget-experiment.js',
  ];
  for (const p of badPaths) assert.ok(fs.existsSync(path.join(workspaceRoot, p)), `缺陷样例应存在 ${p}`);
  const cleanPaths = badPaths.map((p) => p.replace('release-bad', 'release-clean'));
  for (const p of cleanPaths) assert.ok(!fs.existsSync(path.join(workspaceRoot, p)), `整改目录不应含 ${p}`);
});

// ---------------------------------------------------------------- E. 性能
section('E. 性能与规模边界（运行时生成合成双站树 + 真实 HTTP）');

await test('约 60+ 文件双站树全量核对在阈值内完成且请求规模合理', async () => {
  const perfDir = path.join(workspaceRoot, 'tests', '.cache', 'perf-tree');
  fs.rmSync(perfDir, { recursive: true, force: true });
  fs.mkdirSync(perfDir, { recursive: true });

  const siteDefs = [
    { id: 'site-a', accent: '#123' },
    { id: 'site-b', accent: '#456' },
  ];
  const PAGE_COUNT = 6;
  const ASSET_COUNT = 12;

  for (const site of siteDefs) {
    const root = path.join(perfDir, site.id);
    fs.mkdirSync(path.join(root, 'pages'), { recursive: true });
    fs.mkdirSync(path.join(root, 'assets', 'js'), { recursive: true });
    fs.mkdirSync(path.join(root, 'assets', 'css'), { recursive: true });
    fs.mkdirSync(path.join(root, 'assets', 'shared'), { recursive: true });
    fs.mkdirSync(path.join(root, 'assets', 'lab'), { recursive: true });

    let indexRefs = '';
    for (let i = 0; i < ASSET_COUNT; i += 1) {
      fs.writeFileSync(path.join(root, 'assets/js', `lib-${i}.js`), `/* @site: ${site.id} */\nwindow.__p${i}=${i};\n`);
      fs.writeFileSync(path.join(root, 'assets/css', `theme-${i}.css`), `/* @site: ${site.id} */\n.${site.id}-${i}{color:${site.accent}}\n`);
      indexRefs += `  <script src="./assets/js/lib-${i}.js?v=${i}"></script>\n`;
      indexRefs += `  <link rel="stylesheet" href="./assets/css/theme-${i}.css?v=${i}">\n`;
    }
    fs.writeFileSync(path.join(root, 'assets/shared/widget.js'), `/* @site: ${site.id} */\nwindow.W={site:'${site.id}'};\n`);
    fs.writeFileSync(path.join(root, 'assets/shared/widget.js.map'), JSON.stringify({ version: 3, synthetic: true }));
    fs.writeFileSync(path.join(root, 'assets/lab/exp.js'), `/* @site: ${site.id} @experiment: x */\nwindow.EXP=1;\n`);

    let pageLinks = '';
    for (let p = 1; p <= PAGE_COUNT; p += 1) {
      const name = `page-${String(p).padStart(2, '0')}.html`;
      fs.writeFileSync(path.join(root, 'pages', name),
        `<!doctype html><html><head><link rel="stylesheet" href="../assets/css/theme-0.css"></head><body>` +
        `<h1>${site.id} page ${p}</h1><script src="../assets/js/lib-0.js?page=${p}"></script></body></html>`);
      pageLinks += `<a href="./pages/${name}#section">${name}</a>\n`;
    }

    fs.writeFileSync(path.join(root, 'index.html'),
      `<!doctype html><html><head><title>${site.id}</title>` +
      `<link rel="stylesheet" href="./assets/shared/widget.css">` +
      `</head><body><h1>${site.id}</h1>\n${indexRefs}\n${pageLinks}\n` +
      `<script src="./assets/shared/widget.js"></script></body></html>`);
    fs.writeFileSync(path.join(root, 'assets/shared/widget.css'), `/* @site: ${site.id} */\n.w{}\n`);
  }

  const perfServer = await createStaticServer({ root: perfDir, host: '127.0.0.1', port: 0 });
  const perfHttp = createNodeHttpAdapter();
  const perfProfile = {
    id: 'perf-generated',
    title: '性能生成夹具',
    releaseRoot: './',
    entries: [
      { siteId: 'site-a', name: 'a 首页', url: 'site-a/index.html', expectToken: 'site-a' },
      { siteId: 'site-b', name: 'b 首页', url: 'site-b/index.html', expectToken: 'site-b' },
    ],
    requireStampGlobs: ['**/assets/shared/widget.js'],
    forbiddenRules: [
      { code: 'FORBIDDEN_LOCATOR_PACKAGE', label: 'map', glob: '**/*.map' },
      { code: 'FORBIDDEN_EXPERIMENT', label: 'lab', glob: '**/assets/lab/**' },
    ],
    negativeProbes: [],
  };

  const started = Date.now();
  const report = await runProfile(perfProfile, {
    configBaseUrl: `${perfServer.url}perf.config.json`,
    http: perfHttp,
    allowedHosts: ['127.0.0.1', 'localhost'],
  });
  const elapsed = Date.now() - started;

  assert.equal(report.findings.length, 4, `性能夹具应发现 4 个禁止资源，实际 ${report.findings.length}`);
  // 每站：1 首页 + 6 页面 + 12 js + 12 css + 3 shared(widget.js/css/map) + 1 lab 试验件 = 35；两站 70
  assert.equal(report.counts.inventoryFiles, 2 * (1 + PAGE_COUNT + ASSET_COUNT * 2 + 3 + 1), '文件计数应符合生成规模');
  assert.ok(report.counts.requests >= 70, `请求规模应真实覆盖树，实际 ${report.counts.requests}`);
  assert.ok(elapsed < 10000, `全量核对耗时 ${elapsed}ms 超过 10s 阈值`);
  console.log(`    性能夹具：${report.counts.inventoryFiles} 文件 / ${report.counts.requests} 请求 / 引擎 ${report.elapsedMs}ms / 含装配 ${elapsed}ms`);

  await perfServer.close();
  fs.rmSync(perfDir, { recursive: true, force: true });
});

// ---------------------------------------------------------------- F. 防御性最小化
section('F. 防御性数据最小化与入口完整性');

await test('浏览器入口表面（index.html + src/web）不含任何外部 URL 字面量', () => {
  const surface = [
    path.join(workspaceRoot, 'index.html'),
    path.join(workspaceRoot, 'src/web/app.mjs'),
    path.join(workspaceRoot, 'src/web/styles.css'),
  ];
  for (const file of surface) {
    const text = fs.readFileSync(file, 'utf8');
    assert.ok(!/https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(text), `${path.relative(workspaceRoot, file)} 含外部 URL 字面量`);
  }
});

await test('核心引擎不直接依赖任何 Node 内置模块（可被浏览器复用）', () => {
  const engineSrc = fs.readFileSync(path.join(workspaceRoot, 'src/core/engine.mjs'), 'utf8');
  assert.ok(!/from ['"]node:/.test(engineSrc));
  for (const mod of ['resolve.mjs', 'parse-html.mjs', 'listing.mjs']) {
    const src = fs.readFileSync(path.join(workspaceRoot, 'src/core', mod), 'utf8');
    assert.ok(!/from ['"]node:/.test(src), `${mod} 不应依赖 node: 内置模块`);
  }
});

await test('全部 JSON 样例配置可解析且 profile 期望字段结构完整', () => {
  for (const [id, p] of Object.entries(config.profiles)) {
    assert.ok(p.releaseRoot && Array.isArray(p.entries) && p.entries.length > 0, `${id} 缺 entries`);
    for (const e of p.entries) {
      assert.ok(e.siteId && e.url && e.expectToken, `${id} entry 字段不完整`);
    }
  }
  const pkg = JSON.parse(fs.readFileSync(path.join(workspaceRoot, 'package.json'), 'utf8'));
  assert.equal(pkg.type, 'module');
});

// ---------------------------------------------------------------- 收尾
await server.close();

console.log(`\n════════════════════════════════════════`);
console.log(`测试结果：${passed} 通过 / ${failed} 失败（共 ${passed + failed} 项）`);
if (failed > 0) {
  console.log('\n失败项：');
  for (const f of failures) console.log(`  - ${f.name}: ${f.err && f.err.message}`);
  process.exit(1);
}
console.log('全部测试通过 ✅');
