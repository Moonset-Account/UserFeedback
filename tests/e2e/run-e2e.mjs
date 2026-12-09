/**
 * 真实浏览器端到端核验（零依赖 CDP 驱动本机 Chrome）。
 *
 * 运行：node tests/e2e/run-e2e.mjs   （或 npm run test:e2e）
 * 覆盖：
 *  S1 正常主流程 + 30 张默认展签 + 换位/换色交错（含 Shadow 按钮真实点击、
 *     同一张展签反复换位 30 次、快速连续换色）+ 6 张构造表预算硬约束；
 *  S2 边界数量 24；S3 边界数量 37（各自全新 Chrome 访问，预算独立计数）；
 *  S4 联动关闭后两窗不同主题，换位即取目标文档当轮字色，验证互不串色；
 *  S5 故障基线 legacy/ 的负面对照：证明同样的交错序列能测出“旧色残留 +
 *     样式表对象爆炸”，即测试本身有鉴别力。
 *
 * 只访问 127.0.0.1 静态服务器与本机 Chrome，不联网、不安装任何依赖。
 */

import { rmSync, mkdirSync } from 'node:fs';
import { resolve, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';

import { startStaticServer } from '../../scripts/static-server.mjs';
import {
  launchChrome,
  listTargets,
  createPageTarget,
  connectSession,
  attachConsoleCapture,
} from './cdp.mjs';
import { generateInterleavingSteps } from '../../src/shared/room-model.js';
import { expectedTitleColor, THEMES } from '../../src/shared/themes.js';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../../');
const TMP = join(ROOT, '.test-tmp');
mkdirSync(TMP, { recursive: true });

/** 静态服务器地址，main() 启动后赋值；各场景在其后运行。 */
let BASE_URL = '';

const results = [];
function record(name, ok, detail = '') {
  results.push({ name, ok, detail });
  console.log(`${ok ? '  ✓' : '  ✗'} ${name}${detail ? ` — ${detail}` : ''}`);
}
function check(name, cond, detail) {
  if (!cond) throw new Error(`${name}${detail ? ` :: ${detail}` : ''}`);
  record(name, true);
}

function jsId(id) {
  return JSON.stringify(id);
}

async function auditOnce(main) {
  return main.eval('window.__EXHIBIT__.audit()');
}

function summarizeAudit(a) {
  if (!a) return 'audit 返回空';
  return JSON.stringify({
    ok: a.ok,
    counts: a.counts,
    budget: a.budget,
    missing: a.missing,
    duplicates: a.duplicates,
    textMismatches: a.textMismatches?.slice(0, 5),
    colorMismatches: a.colorMismatches?.slice(0, 5),
    adoptionMismatches: a.adoptionMismatches?.slice(0, 5),
    crossDocSharing: a.crossDocSharing,
  }, null, 2);
}

async function waitAuditOk(main, { timeout = 20000, label = 'audit' } = {}) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    const a = await auditOnce(main);
    if (a?.ok) return a;
    last = a;
    await sleep(120);
  }
  throw new Error(`双窗自检未通过[${label}]:\n${summarizeAudit(last)}`);
}

async function probeCount(session) {
  return session.eval('window.__SHEET_PROBE__ ? window.__SHEET_PROBE__.count : -1', { awaitPromise: false });
}
async function appBudget(session) {
  return session.eval('window.__EXHIBIT__?.budget?.count ?? null', { awaitPromise: false });
}

async function clickShadowMoveButton(session, id) {
  return session.eval(`(() => {
    const el = document.querySelector('exhibit-label[data-label-id="${id}"]');
    if (!el || !el.shadowRoot) return { clicked: false, reason: 'label-not-found' };
    const btn = el.shadowRoot.querySelector('[data-role="move-btn"]');
    if (!btn) return { clicked: false, reason: 'button-not-found' };
    btn.click();
    return { clicked: true, location: el.location };
  })()`, { awaitPromise: false });
}

/** 启动一对文档目标：主窗 + 投屏窗，均在页面脚本前注入构造器探针。 */
async function setupPair({ baseUrl, scenario, count, mainPage = 'index.html', castPage = 'cast.html', castNameExpr = "window.name === 'exhibit-cast'" }) {
  const profileDir = join(TMP, `profile-${scenario}-${Date.now()}`);
  const chrome = await launchChrome({ profileDir });
  const logsMain = [];
  const logsCast = [];

  const targets = await listTargets(chrome.baseUrl);
  const mainTarget = targets.find((t) => t.type === 'page');
  if (!mainTarget) throw new Error('Chrome 未提供初始 page 目标');
  const main = await connectSession(mainTarget);
  attachConsoleCapture(main, logsMain);
  await main.enableRuntime();
  await main.installSheetProbe();
  await main.navigate(`${baseUrl}/${mainPage}?count=${count}`);
  await main.waitFor('window.__EXHIBIT__ && window.__EXHIBIT__.ready === true', { label: '主窗就绪', timeout: 25000 });
  await main.waitFor(`document.querySelectorAll('exhibit-label').length === ${count}`, { label: `主窗挂载 ${count} 张` });

  const castTarget = await createPageTarget(chrome.baseUrl, 'about:blank');
  const cast = await connectSession(castTarget);
  attachConsoleCapture(cast, logsCast);
  await cast.enableRuntime();
  await cast.installSheetProbe();
  await cast.navigate(`${baseUrl}/${castPage}?count=${count}`);
  await cast.waitFor('window.__EXHIBIT__ && window.__EXHIBIT__.ready === true', { label: '投屏窗就绪', timeout: 25000 });
  await cast.waitFor(castNameExpr, { label: '投屏窗名字' });

  await main.eval('window.__EXHIBIT__.attachCast()', { awaitPromise: true });
  await main.waitFor('window.__EXHIBIT__.getState().castAttached === true', { label: '主窗附加投屏句柄' });
  await sleep(250);

  return { chrome, main, cast, logsMain, logsCast, profileDir };
}

async function assertCleanConsole(pair, scenario) {
  const bad = [...pair.logsMain, ...pair.logsCast].filter((l) => l.startsWith('[uncaught]') || l.startsWith('[console.error]'));
  check(`${scenario} 两窗无未捕获异常 / console.error`, bad.length === 0, bad.slice(0, 5).join(' || '));
}

/** 应用确定性交错序列，每一步后都做一次全量双窗审计。 */
async function runInterleavingPlan(pair, { count, steps, seed, scenario }) {
  const { main, cast } = pair;
  const plan = generateInterleavingSteps({ count, steps, seed });
  let audited = 0;
  for (let i = 0; i < plan.length; i += 1) {
    const step = plan[i];
    if (step.type === 'move') {
      await main.eval(`window.__EXHIBIT__.moveLabel(${jsId(step.id)}, ${jsId(step.to)})`, { awaitPromise: true });
    } else if (step.type === 'theme') {
      if (step.source === 'cast') {
        await cast.eval(`window.__EXHIBIT__.setTheme(${jsId(step.theme)})`, { awaitPromise: true });
      } else {
        await main.eval(`window.__EXHIBIT__.setTheme(${jsId(step.theme)})`, { awaitPromise: true });
      }
    } else if (step.type === 'link') {
      await main.eval(`window.__EXHIBIT__.setLinked(${step.linked})`, { awaitPromise: true });
    }
    const a = await waitAuditOk(main, { label: `${scenario} step#${i + 1} ${JSON.stringify(step)}` });
    audited += 1;
    if (i % 12 === 0 || i === plan.length - 1) {
      const pm = await probeCount(main);
      const pc = await probeCount(cast);
      check(`${scenario} step#${i + 1} 构造计数不随操作增长（探针 main=${pm} cast=${pc}）`, pm === 3 && pc === 3,
        `期望各 3，实际 main=${pm} cast=${pc}`);
    }
    // 审计对象本身必须报告 ok（waitAuditOk 已保证），这里记录最终一次摘要。
    if (i === plan.length - 1) return a;
  }
  return null;
}

async function scenarioFixed({ name, count, steps, seed }) {
  console.log(`\n[S] ${name}（count=${count}, steps=${steps}, seed=${seed}）`);
  const pair = await setupPair({ baseUrl: BASE_URL, scenario: name, count });
  try {
    const { main, cast } = pair;

    // —— 初次挂载后的基线断言 ——
    const initial = await auditOnce(main);
    check(`${name} 初始自检通过`, initial.ok, summarizeAudit(initial));
    check(`${name} 初始分布为主窗 ${count} / 投屏 0`, initial.counts.main === count && initial.counts.cast === 0,
      JSON.stringify(initial.counts));
    check(`${name} 初始文字与目录逐张一致（audit 无 textMismatches）`, initial.textMismatches.length === 0);
    check(`${name} 初始颜色全部为红`, initial.colorMismatches.length === 0, JSON.stringify(initial.colorMismatches.slice(0, 3)));

    const pm0 = await probeCount(main);
    const pc0 = await probeCount(cast);
    const bm0 = await appBudget(main);
    const bc0 = await appBudget(cast);
    check(`${name} CDP 探针计数：主窗 3 / 投屏 3`, pm0 === 3 && pc0 === 3, `probe main=${pm0} cast=${pc0}`);
    check(`${name} 应用记账计数：主窗 3 / 投屏 3`, bm0 === 3 && bc0 === 3, `app budget main=${bm0} cast=${bc0}`);
    check(`${name} 两窗合计构造表 = 6（≤ 预算上限）`, pm0 + pc0 === 6 && initial.budget.total === 6,
      `probe=${pm0 + pc0}, audit.budget.total=${initial.budget.total}, limit=${initial.budget.limit}`);
    check(`${name} 两窗同主题表是不同对象（不跨文档共享）`,
      Object.values(initial.sheetIdentity).every((x) => x.mainIsCast === false),
      JSON.stringify(initial.sheetIdentity));

    // —— 真实 Shadow 按钮点击：主窗 → 投屏 ——
    const clickMain = await clickShadowMoveButton(main, 'EL-001');
    check(`${name} 主窗 Shadow 内按钮可点击`, clickMain.clicked === true, JSON.stringify(clickMain));
    await main.waitFor(`window.__EXHIBIT__.model.locations.get('EL-001') === 'cast'`, { label: 'EL-001 移到投屏' });
    let a = await waitAuditOk(main, { label: `${name} 点击主窗按钮后` });
    check(`${name} 点击换位后 EL-001 在投屏且红色`,
      a.labels.find((l) => l.id === 'EL-001')?.doc === 'cast' && a.labels.find((l) => l.id === 'EL-001')?.color === expectedTitleColor('red'),
      JSON.stringify(a.colorMismatches));

    // —— 真实 Shadow 按钮点击：投屏 → 主窗（经稳定窗口名找到主窗协调器）——
    const clickCast = await clickShadowMoveButton(cast, 'EL-001');
    check(`${name} 投屏 Shadow 内按钮可点击`, clickCast.clicked === true, JSON.stringify(clickCast));
    await main.waitFor(`window.__EXHIBIT__.model.locations.get('EL-001') === 'main'`, { label: 'EL-001 收回主窗' });
    a = await waitAuditOk(main, { label: `${name} 点击投屏按钮后` });
    check(`${name} 投屏按钮收回路径生效且颜色正确`, a.ok, summarizeAudit(a));

    // —— 确定性交错序列，逐步全量审计 ——
    const finalAudit = await runInterleavingPlan(pair, { count, steps, seed, scenario: name });
    check(`${name} 交错序列终态全量自检通过`, finalAudit?.ok === true, summarizeAudit(finalAudit));
    check(`${name} 终态节点总数仍为 ${count}（无丢失/复制）`,
      finalAudit.counts.main + finalAudit.counts.cast === count, JSON.stringify(finalAudit.counts));
    check(`${name} 终态无缺失 / 重复`, finalAudit.missing.length === 0 && finalAudit.duplicates.length === 0);

    // —— 换位 churn 压力：同一张展签来回 30 次，表计数必须纹丝不动 ——
    for (let k = 0; k < 30; k += 1) {
      await main.eval(`window.__EXHIBIT__.moveLabel('EL-002', ${k % 2 === 0 ? "'cast'" : "'main'"})`, { awaitPromise: true });
    }
    a = await waitAuditOk(main, { label: `${name} 30 次反复换位后` });
    const pm = await probeCount(main);
    const pc = await probeCount(cast);
    check(`${name} 30 次反复换位后自检仍通过`, a.ok, summarizeAudit(a));
    check(`${name} 30 次换位后构造表仍为 3+3=6（无整份重建）`, pm === 3 && pc === 3, `probe main=${pm} cast=${pc}`);

    // —— 快速连续换色（红→蓝→绿→红→绿），最终收敛绿 ——
    for (const t of ['red', 'blue', 'green', 'red', 'green']) {
      await main.eval(`window.__EXHIBIT__.setTheme(${jsId(t)})`, { awaitPromise: false });
    }
    a = await waitAuditOk(main, { label: `${name} 快速换色后` });
    check(`${name} 快速连续换色后全部展签为绿`, a.ok && a.colorMismatches.length === 0, summarizeAudit(a));
    const greenLabels = a.labels.filter((l) => l.color === expectedTitleColor('green'));
    check(`${name} 绿色 computed color 覆盖全部 ${count} 张`, greenLabels.length === count,
      `green=${greenLabels.length}/${count}`);
    const pmEnd = await probeCount(main);
    const pcEnd = await probeCount(cast);
    check(`${name} 全部操作结束后两窗构造表合计仍为 6`, pmEnd + pcEnd === 6 && pmEnd === 3 && pcEnd === 3,
      `main=${pmEnd} cast=${pcEnd}`);

    await assertCleanConsole(pair, name);
  } finally {
    await pair.main.close();
    await pair.cast.close();
    await pair.chrome.close();
    rmSync(pair.profileDir, { recursive: true, force: true });
  }
}

async function scenarioIsolation() {
  const name = 'S4-独立主题互不串色';
  console.log(`\n[S] ${name}`);
  const count = 24;
  const pair = await setupPair({ baseUrl: BASE_URL, scenario: 'isolation', count });
  try {
    const { main, cast } = pair;
    // 先在联动红色下把 12 张移到投屏。
    await main.eval(`window.__EXHIBIT__.moveIds(${JSON.stringify(Array.from({ length: 12 }, (_, i) => `EL-${String(i + 1).padStart(3, '0')}`))}, 'cast')`, { awaitPromise: true });
    let a = await waitAuditOk(main, { label: '隔离前置：12 张投屏' });
    check(`${name} 前置分布 12/12 且全红`, a.counts.cast === 12 && a.colorMismatches.length === 0, summarizeAudit(a));

    // 关闭联动（主窗发起，广播到投屏）。
    await main.eval('window.__EXHIBIT__.setLinked(false)');
    await cast.waitFor('window.__EXHIBIT__.linkEnabled === false', { label: '投屏收到联动关闭' });

    // 主窗本地换绿（不广播换色）。
    await main.eval(`window.__EXHIBIT__.setTheme('green')`);
    // 投屏窗本地换蓝（默认会发 linked=false 状态汇报，主窗更新 oracle）。
    await cast.eval(`window.__EXHIBIT__.setTheme('blue')`);

    a = await waitAuditOk(main, { timeout: 10000, label: '两窗异色收敛' });
    const mainGreen = a.labels.filter((l) => l.doc === 'main' && l.color === expectedTitleColor('green'));
    const castBlue = a.labels.filter((l) => l.doc === 'cast' && l.color === expectedTitleColor('blue'));
    check(`${name} 主窗 12 张为绿、投屏 12 张为蓝`, mainGreen.length === 12 && castBlue.length === 12,
      `mainGreen=${mainGreen.length}, castBlue=${castBlue.length}; ${summarizeAudit(a)}`);
    check(`${name} 审计确认无跨文档表共享`, a.crossDocSharing === false);
    check(`${name} 预算仍为 6`, a.budget.total === 6, JSON.stringify(a.budget));

    // 异色状态下换位：EL-001 从蓝的投屏移到绿的主窗 → 应立即变绿；
    // EL-013 从绿的主窗移到蓝的投屏 → 应立即变蓝。
    await main.eval(`window.__EXHIBIT__.moveLabel('EL-001','main')`, { awaitPromise: true });
    await main.eval(`window.__EXHIBIT__.moveLabel('EL-013','cast')`, { awaitPromise: true });
    a = await waitAuditOk(main, { label: '异色交错换位后' });
    const el1 = a.labels.find((l) => l.id === 'EL-001');
    const el13 = a.labels.find((l) => l.id === 'EL-013');
    check(`${name} EL-001 进入主窗后取主窗绿色（旧蓝不残留）`, el1?.doc === 'main' && el1?.color === expectedTitleColor('green'),
      JSON.stringify(el1));
    check(`${name} EL-013 进入投屏后取投屏蓝色（旧绿不残留）`, el13?.doc === 'cast' && el13?.color === expectedTitleColor('blue'),
      JSON.stringify(el13));

    // 重新联动：以主窗绿色收敛两窗。
    await main.eval('window.__EXHIBIT__.setLinked(true)');
    a = await waitAuditOk(main, { label: '重新联动收敛绿色' });
    const allGreen = a.labels.filter((l) => l.color === expectedTitleColor('green'));
    check(`${name} 重新联动后 ${count} 张全部为绿`, allGreen.length === count && a.ok, `${allGreen.length}/${count}; ${summarizeAudit(a)}`);

    const pm = await probeCount(main);
    const pc = await probeCount(cast);
    check(`${name} 全程构造表合计 6`, pm + pc === 6, `main=${pm} cast=${pc}`);
    await assertCleanConsole(pair, name);
  } finally {
    await pair.main.close();
    await pair.cast.close();
    await pair.chrome.close();
    rmSync(pair.profileDir, { recursive: true, force: true });
  }
}

/** S5：故障基线负面对照——必须复现题面描述的两类症状。 */
async function scenarioLegacyBaseline() {
  const name = 'S5-故障基线负面对照';
  console.log(`\n[S] ${name}（legacy/ 朴素实现，预期被测试测出问题）`);
  const count = 24;
  const profileDir = join(TMP, `profile-legacy-${Date.now()}`);
  const chrome = await launchChrome({ profileDir });
  const logs = [];
  try {
    const targets = await listTargets(chrome.baseUrl);
    const mainTarget = targets.find((t) => t.type === 'page');
    const main = await connectSession(mainTarget);
    attachConsoleCapture(main, logs);
    await main.enableRuntime();
    await main.installSheetProbe();
    await main.navigate(`${BASE_URL}/legacy/legacy-main.html?count=${count}`);
    await main.waitFor('window.__LEGACY_MAIN__ && window.__LEGACY_MAIN__.ready === true', { label: 'legacy 主窗就绪', timeout: 25000 });

    const castTarget = await createPageTarget(chrome.baseUrl, 'about:blank');
    const cast = await connectSession(castTarget);
    attachConsoleCapture(cast, logs);
    await cast.enableRuntime();
    await cast.installSheetProbe();
    await cast.navigate(`${BASE_URL}/legacy/legacy-cast.html?count=${count}`);
    await cast.waitFor('window.__LEGACY_CAST__ && window.__LEGACY_CAST__.ready === true', { label: 'legacy 投屏就绪' });
    await cast.waitFor(`window.name === 'legacy-cast'`, { label: 'legacy 投屏名字' });
    await main.eval('window.__LEGACY_MAIN__.attachCast()', { awaitPromise: true });
    await main.waitFor('window.__LEGACY_MAIN__.castAttached === true', { label: 'legacy 附加投屏' });
    await sleep(200);

    const probeMain0 = await probeCount(main);
    // 朴素实现：每张展签挂载时各自 new 一张整份样式表 → 仅初次挂载就已 24 张。
    record(`${name} 基线初次挂载即违反 6 张预算（main 探针=${probeMain0}）`, probeMain0 > 6,
      `probeMain=${probeMain0}`);

    // 把前 8 张移到投屏（每次换位都重建该展签整份表）。
    for (let i = 1; i <= 8; i += 1) {
      const id = `EL-${String(i).padStart(3, '0')}`;
      await main.eval(`window.__LEGACY_MAIN__.move(${jsId(id)}, 'cast')`, { awaitPromise: true });
    }
    // 主窗切蓝：只重建主窗内在驻展签的表；投屏 8 张仍保留挂载/换位时的红色旧表。
    await main.eval(`window.__LEGACY_MAIN__.setTheme('blue')`);
    await sleep(300);
    // 再切绿并移动几张，制造更多交错。
    await main.eval(`window.__LEGACY_MAIN__.setTheme('green')`);
    await main.eval(`window.__LEGACY_MAIN__.move('EL-009', 'cast')`, { awaitPromise: true });
    await sleep(300);

    const scan = await main.eval(`window.__LEGACY_MAIN__.scanColors()`);
    const probeMain = await probeCount(main);
    const probeCast = await probeCount(cast);
    const totalConstructed = probeMain + probeCast;

    // Node 侧按操作序列计算“房间当轮主题”= 最后一次主窗换色 green。
    const expected = expectedTitleColor('green');
    const stale = scan.labels.filter((l) => l.color !== expected);
    const castStale = stale.filter((l) => l.doc === 'cast');

    record(`${name} 基线复现“旧颜色残留”（投屏侧存在非当前绿色展签 ${castStale.length} 张）`,
      castStale.length >= 1,
      `castLabels=${scan.labels.filter((l) => l.doc === 'cast').length}, stale=${JSON.stringify(castStale.slice(0, 4))}`);
    record(`${name} 基线复现“每次换位重建整份样式”导致构造对象爆炸（合计 ${totalConstructed} > 6）`,
      totalConstructed > 6,
      `probe main=${probeMain} cast=${probeCast}`);

    // 负面对照的意义：如果基线没有表现出症状，说明我们的测试场景没有鉴别力，应失败。
    check(`${name} 鉴别力自检：两类症状均被观测到`, castStale.length >= 1 && totalConstructed > 6);

    const hardErrors = logs.filter((l) => l.startsWith('[uncaught]'));
    if (hardErrors.length) {
      console.log('    基线页面未捕获异常（可能是跨 realm 采用所致，仅记录）:\n' + hardErrors.slice(0, 3).map((l) => '      ' + l).join('\n'));
    }
    await main.close();
    await cast.close();
    await chrome.close();
    rmSync(profileDir, { recursive: true, force: true });
  } catch (err) {
    console.log(`    负面对照执行异常: ${err.message}`);
    rmSync(profileDir, { recursive: true, force: true });
    throw err;
  }
}

async function main() {
  console.log('=== 展签双窗方案 · 真实 Chrome E2E 核验（零依赖 CDP）===');
  const { server, baseUrl } = await startStaticServer(ROOT, 0);
  BASE_URL = baseUrl;
  console.log(`静态服务: ${baseUrl}（根目录 ${ROOT}）`);

  let hadFailure = false;
  const scenarios = [
    { name: 'S1-默认30张交错主流程', run: () => scenarioFixed({ name: 'S1-默认30张交错主流程', count: 30, steps: 56, seed: 20261209 }) },
    { name: 'S2-下界24张边界', run: () => scenarioFixed({ name: 'S2-下界24张边界', count: 24, steps: 40, seed: 24 }) },
    { name: 'S3-上界37张边界', run: () => scenarioFixed({ name: 'S3-上界37张边界', count: 37, steps: 40, seed: 37 }) },
    { name: 'S4-独立主题互不串色', run: scenarioIsolation },
    { name: 'S5-故障基线负面对照', run: scenarioLegacyBaseline },
  ];

  for (const scenario of scenarios) {
    try {
      await scenario.run();
    } catch (err) {
      hadFailure = true;
      record(scenario.name, false, (err.stack ?? err.message).split('\n').slice(0, 5).join(' / '));
      console.error(err);
    }
  }

  server.close();

  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  console.log('\n=== 核验汇总 ===');
  console.log(`断言通过 ${passed} / ${results.length}，失败 ${failed}`);
  if (failed > 0 || hadFailure) {
    console.log('\n失败项：');
    for (const r of results.filter((x) => !x.ok)) console.log(`  - ${r.name}${r.detail ? `\n    ${r.detail}` : ''}`);
    process.exitCode = 1;
  } else {
    console.log('全部场景断言通过：功能、边界、性能（样式表构造预算）与负面对照均符合题面要求。');
  }
  // 给服务器关闭一点时间。
  setTimeout(() => process.exit(process.exitCode ?? 0), 200).unref();
}

main().catch((err) => {
  console.error('E2E 运行器致命错误:', err);
  process.exit(2);
});
