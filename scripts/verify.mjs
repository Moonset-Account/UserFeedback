#!/usr/bin/env node
/**
 * 端到端验收脚本：启动仅绑定 127.0.0.1 的本地静态服务，
 * 用与浏览器相同的核心引擎对 samples/precheck.config.json 的全部 profile 做真实 HTTP 核对，
 * 并按配置中的 expect 断言题面验收口径。
 *
 * 运行：node scripts/verify.mjs        （可用 PORT=8123 指定端口，默认随机端口）
 * 退出码：0 全部验收通过；1 存在失败断言。
 */
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../src/server/static-server.mjs';
import { createNodeHttpAdapter } from '../src/core/http-node.mjs';
import { runProfile } from '../src/core/engine.mjs';

const workspaceRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const results = [];
function check(label, condition, detail = '') {
  results.push({ label, ok: !!condition, detail });
  console.log(`${condition ? '✅' : '❌'} ${label}${detail ? ` —— ${detail}` : ''}`);
}

const server = await createStaticServer({
  root: workspaceRoot,
  host: '127.0.0.1',
  port: Number(process.env.PORT || 0),
  log: () => {},
});
const baseUrl = server.url;
const http = createNodeHttpAdapter();
const configUrl = `${baseUrl}samples/precheck.config.json`;

console.log('════════════════════════════════════════════════════════');
console.log(' 飞书题面 · 双子站发布预检 —— 本地端到端核验');
console.log(` 静态服务：${baseUrl}（仅 127.0.0.1，合成输入）`);
console.log('════════════════════════════════════════════════════════\n');

const configRes = await http.get(configUrl);
check('预检配置可经本地 HTTP 加载', configRes.status === 200, `HTTP ${configRes.status}`);
const config = JSON.parse(configRes.text);

const run = async (id, adapter = http) =>
  runProfile(config.profiles[id], {
    configBaseUrl: configUrl,
    http: adapter,
    allowedHosts: config.originPolicy.allowHosts,
  });

// ---------- 1. 题面主场景：release-bad 恰好四个越界资源 ----------
console.log('\n【1】题面样例发布目录 release-bad（核对前）');
const bad = await run('release-bad');
console.log(`\n${bad.profileTitle}`);
console.log(`  入口页面 ${bad.counts.pagesCrawled} · 引用资源 ${bad.counts.assetsChecked} · 目录文件 ${bad.counts.inventoryFiles} · 探针 ${bad.counts.forbiddenTargets} · 用时 ${bad.elapsedMs}ms`);
for (const fc of bad.forbiddenChecks) {
  console.log(`  - [${fc.code}] ${fc.status} ${fc.bytes}B ${fc.relPath} ${fc.downloadable ? '→ 仍可下载（缺陷复现）' : '→ 不可下载'}`);
}
check('release-bad 错误发现数恰为 4', bad.findings.filter((f) => f.severity === 'error').length === 4, `实际 ${bad.findings.filter((f) => f.severity === 'error').length}`);
const badCodes = bad.findings.reduce((a, f) => ({ ...a, [f.code]: (a[f.code] || 0) + 1 }), {});
check('四个发现 = 2 个同名内部定位包 + 2 个未启用试验件',
  badCodes.FORBIDDEN_LOCATOR_PACKAGE === 2 && badCodes.FORBIDDEN_EXPERIMENT === 2,
  JSON.stringify(badCodes));
const expectedFour = [
  'alpha/assets/shared/widget.js.map',
  'alpha/assets/lab/widget-experiment.js',
  'beta/assets/shared/widget.js.map',
  'beta/assets/lab/widget-experiment.js',
];
check('四个越界路径与题面映射完全一致',
  expectedFour.every((p) => bad.findings.some((f) => f.relPath === p && f.severity === 'error')),
  expectedFour.join(' | '));
check('被页面实际引用的资源全部可下载（无 REF_BROKEN / ENTRY_UNREACHABLE）',
  !bad.findings.some((f) => ['REF_BROKEN', 'ENTRY_UNREACHABLE'].includes(f.code)));
check('双站组件内容均对应当前站点（无 CONTENT_MISMATCH / MARKER_MISSING）',
  !bad.findings.some((f) => ['CONTENT_MISMATCH', 'CONTENT_MARKER_MISSING'].includes(f.code)));
const alphaW = bad.resources.find((r) => r.relPath === 'alpha/assets/shared/widget.js');
const betaW = bad.resources.find((r) => r.relPath === 'beta/assets/shared/widget.js');
check('Alpha widget 内容标识 @site:alpha', !!alphaW && alphaW.stamps.includes('alpha'), `stamps=${JSON.stringify(alphaW?.stamps)}`);
check('Beta widget 内容标识 @site:beta', !!betaW && betaW.stamps.includes('beta'), `stamps=${JSON.stringify(betaW?.stamps)}`);

// ---------- 2. 整改目录：release-clean 全通过，负向探针 404 ----------
console.log('\n【2】整改后目录 release-clean（移除四个越界资源）');
const clean = await run('release-clean');
console.log(`  发现 ${clean.findings.length} 项 · 目录文件 ${clean.counts.inventoryFiles} · 用时 ${clean.elapsedMs}ms`);
for (const p of clean.probes) console.log(`  - 负向探针 ${p.status} ${p.relPath}`);
check('release-clean 零发现通过', clean.findings.length === 0, clean.findings.map((f) => f.code).join(','));
check('四个应缺席资源在整改目录均返回 404', clean.probes.every((p) => p.status === 404), clean.probes.map((p) => p.status).join(','));
check('整改目录全部文件位于可见入口闭包内', clean.inventory.every((f) => f.reachable));

// ---------- 3. 边界夹具 ----------
console.log('\n【3】正常与边界条件夹具');
const boundary = await run('fixture-boundary');
check('边界夹具（多级相对目录/查询串/标记/实体）0 发现', boundary.findings.length === 0, boundary.findings.map((f) => `${f.code}:${f.relPath}`).join('; '));
check('边界夹具深层 shared 资源经 ../../ 解析后 200',
  boundary.resources.some((r) => r.relPath === 'shared/common.css' && r.status === 200));

const broken = await run('fixture-broken');
check('断链夹具命中 REF_BROKEN 且路径为 assets/missing.js',
  broken.findings.some((f) => f.code === 'REF_BROKEN' && f.relPath === 'assets/missing.js'));

const mismatch = await run('fixture-mismatch');
check('串站夹具命中 CONTENT_MISMATCH（beta 内容用于 alpha 入口）',
  mismatch.findings.some((f) => f.code === 'CONTENT_MISMATCH' && f.relPath === 'assets/widget.js'));

const extHttp = createNodeHttpAdapter();
const external = await run('fixture-external', extHttp);
check('外部引用夹具命中 EXTERNAL_REFERENCE_BLOCKED',
  external.findings.some((f) => f.code === 'EXTERNAL_REFERENCE_BLOCKED'));
check('外部目标 external.test 从未被实际请求（数据最小化/来源白名单）',
  extHttp.requests.length > 0 && extHttp.requests.every((u) => !u.includes('external.test')),
  `共 ${extHttp.requests.length} 个本地请求`);

// ---------- 4. 浏览器入口与静态资源可服务性 ----------
console.log('\n【4】浏览器入口与模块资源');
const index = await http.get(`${baseUrl}index.html`);
check('浏览器入口 index.html 返回 200 且引用控制台模块',
  index.status === 200 && index.text.includes('./src/web/app.mjs'));
const app = await http.get(`${baseUrl}src/web/app.mjs`);
check('控制台 ES 模块以正确 MIME 提供', app.status === 200 && app.contentType.includes('text/javascript'));

await server.close();

// ---------- 汇总 ----------
const failedChecks = results.filter((r) => !r.ok);
console.log('\n════════════════════════════════════════════════════════');
console.log(` 核验断言：${results.length - failedChecks.length}/${results.length} 通过`);
if (failedChecks.length > 0) {
  console.log(' 失败项：');
  for (const r of failedChecks) console.log(`   - ${r.label}${r.detail ? `（${r.detail}）` : ''}`);
  console.log('════════════════════════════════════════════════════════');
  process.exit(1);
}
console.log(' 全部核验通过：题面“四个本应缺席资源仍可下载”已被准确复现并检出，');
console.log(' 整改目录与全部边界夹具符合预期。浏览器入口：node scripts/serve.mjs 后访问 /index.html');
console.log('════════════════════════════════════════════════════════');
