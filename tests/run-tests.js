'use strict';
/*
 * 真实浏览器端到端测试（本机 Chrome 无头 + CDP；仅合成输入，仅访问 127.0.0.1）
 * 覆盖：
 *   T1 冷启动缓冲与重放（30 键，默认横排 LTR）
 *   T2 边缘无相邻按钮则停住（37 键）
 *   T3 从右起读 RTL 屏幕方向（24 键）
 *   T4 竖排 column 流（27 键）
 *   T5 模块就绪后的实时导航（再按 24 键，不产生新请求）
 *   T6 遗留页缺陷表征：每次按键重复请求同一脚本
 *   T7 模块正文磁盘体积 <= 2048 字节
 */
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const { launchChrome, sleep } = require('./cdp');

const HOST = '127.0.0.1';
const PORT = Number(process.env.PORT || 8123);
const BASE = `http://${HOST}:${PORT}`;
const MODULE = path.join(__dirname, '..', 'site', 'keyboard-module.js');
const BUDGET = 2048;

let passed = 0;
let failed = 0;
const failures = [];

function check(name, cond, detail) {
  if (cond) {
    passed += 1;
    console.log(`  ✅ ${name}`);
  } else {
    failed += 1;
    failures.push(name + (detail ? ` —— ${detail}` : ''));
    console.log(`  ❌ ${name}${detail ? ` —— ${detail}` : ''}`);
  }
}

/* 确定性伪随机：同一种子每次生成完全相同的方向键序列（合成输入） */
function mulberry32(seed) {
  return function () {
    seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const DIRS = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'];
function makeSequence(seed, n) {
  const rnd = mulberry32(seed);
  return Array.from({ length: n }, () => DIRS[Math.floor(rnd() * 4)]);
}

/* 独立测试预言机：直接读取真实屏幕坐标，按题目规则独立推演落点 */
function oracleMove(geo, current, key) {
  const a = geo.find((g) => g.cell === current);
  let best = null, bd = Infinity;
  for (const g of geo) {
    if (g.cell === current) continue;
    const dx = g.x - a.x, dy = g.y - a.y;
    let ok = false;
    if (key === 'ArrowRight') ok = dx > 1 && Math.abs(dy) < a.h / 2;
    else if (key === 'ArrowLeft') ok = dx < -1 && Math.abs(dy) < a.h / 2;
    else if (key === 'ArrowDown') ok = dy > 1 && Math.abs(dx) < a.w / 2;
    else if (key === 'ArrowUp') ok = dy < -1 && Math.abs(dx) < a.w / 2;
    if (!ok) continue;
    const d = Math.abs(dx) + Math.abs(dy);
    if (d < bd) { bd = d; best = g.cell; }
  }
  return best === null ? current : best; /* 边缘：停住 */
}
function expectedCell(geo, start, seq) {
  let cur = start;
  for (const k of seq) cur = oracleMove(geo, cur, k);
  return cur;
}

async function resetStats() {
  await (await fetch(`${BASE}/__reset`)).json();
}
async function getStats() {
  return (await fetch(`${BASE}/__stats`)).json();
}

async function getGeometry(cdp) {
  return cdp.eval(`(() => Array.from(document.querySelectorAll('[data-cell]')).map(el => {
    const r = el.getBoundingClientRect();
    return { cell: el.getAttribute('data-cell'), x: r.left + r.width / 2,
             y: r.top + r.height / 2, w: r.width, h: r.height };
  }))()`);
}
async function activeCell(cdp) {
  return cdp.eval(`document.activeElement && document.activeElement.getAttribute('data-cell') || null`);
}
async function waitReady(cdp, timeout = 8000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    const ready = await cdp.eval('!!(window.__gridKbd && window.__gridKbd.flushed)');
    if (ready) return;
    await sleep(50);
  }
  throw new Error('模块就绪超时');
}

/* 收集 CDP 网络记录：请求 URL 映射 + 完成时的线上字节 */
function trackNetwork(cdp) {
  const requests = new Map();
  const finished = [];
  cdp.on('Network.requestWillBeSent', (p) => requests.set(p.requestId, p.request.url));
  cdp.on('Network.loadingFinished', (p) =>
    finished.push({ url: requests.get(p.requestId), encoded: p.encodedDataLength, requestId: p.requestId }));
  return { requests, finished };
}

async function coldStartCase(cdp, name, query, seed, n, extraChecks) {
  console.log(`\n[${name}] ${query || '/'} 冷启动 ${n} 键`);
  await resetStats();
  const net = trackNetwork(cdp);

  await cdp.navigate(`${BASE}/${query}`);
  const cellCount = await cdp.eval(`document.querySelectorAll('[data-cell]').length`);
  check('首屏渲染 4 列 × 3 行共 12 个按钮', cellCount === 12, `实际 ${cellCount}`);
  check('初始焦点落在屏幕第一格（按钮 1）', await activeCell(cdp) === '1');

  const seq = makeSequence(seed, n);
  check(`按键数落在题目区间 24–37（${n}）`, n >= 24 && n <= 37);

  /* 先按 10 键，立刻检查模块仍未就绪且缓冲完整保留 */
  for (let i = 0; i < 10; i++) await cdp.press(seq[i]);
  await sleep(30);
  const mid = await cdp.eval(`({ phase: window.__gridKbd.phase, buf: window.__gridKbd.buffer.slice() })`);
  check('模块到达期间按键进入缓冲而不是丢弃', mid.phase !== 'ready' && mid.buf.length === 10,
    `phase=${mid.phase}, buf=${mid.buf.length}`);
  check('缓冲内容与实际按键顺序一致', JSON.stringify(mid.buf) === JSON.stringify(seq.slice(0, 10)));

  /* 发完剩余按键（全部发生在模块就绪前） */
  for (let i = 10; i < n; i++) await cdp.press(seq[i]);

  await waitReady(cdp);
  const replayInfo = await cdp.eval(`({ replayed: window.__gridKbd.replayed, left: window.__gridKbd.buffer.length,
                                      loaded: !!window.__gridModuleLoaded })`);
  check('整串按键全部被重放，缓冲清空', replayInfo.replayed === n && replayInfo.left === 0,
    `replayed=${replayInfo.replayed}, left=${replayInfo.left}`);

  const geo = await getGeometry(cdp);
  const want = expectedCell(geo, '1', seq);
  const got = await activeCell(cdp);
  check('就绪后焦点恰好落在整串操作对应的最后一格', got === want, `期望 ${want}，实际 ${got}`);

  if (extraChecks) await extraChecks(cdp, geo, seq, got);

  /* 网络核验：仅本地、模块只请求一次、正文合计 <= 2048 */
  const urls = [...net.requests.values()];
  check('所有请求均指向 localhost', urls.every((u) => u.startsWith(BASE)), urls.find((u) => !u.startsWith(BASE)) || '');
  const stats = await getStats();
  const moduleFinished = net.finished.filter((f) => f.url && f.url.startsWith(`${BASE}/keyboard-module.js`));
  check('键盘模块只产生 1 次请求（CDP 视角）', moduleFinished.length === 1, `实际 ${moduleFinished.length}`);
  check('键盘模块只产生 1 次请求（服务端计数）', stats.moduleRequests === 1, `实际 ${stats.moduleRequests}`);
  check('模块正文传输合计 <= 2048 字节（服务端正文计量）',
    stats.moduleBodyBytesTotal <= BUDGET, `${stats.moduleBodyBytesTotal} 字节`);
  console.log('    网络明细：', moduleFinished.map((f) => `${f.url.replace(BASE, '')} -> 线上 ${f.encoded} 字节`));
  console.log(`    服务端正文合计 ${stats.moduleBodyBytesTotal} 字节 / 预算 ${BUDGET} 字节`);
  return stats;
}

async function main() {
  /* 自启本地静态服务器（模块延迟 2000ms，保证整串按键都落在冷启动窗口） */
  const server = spawn(process.execPath, [path.join(__dirname, '..', 'server', 'server.js')], {
    env: { ...process.env, PORT: String(PORT), MODULE_DELAY_MS: '2000' },
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  for (let i = 0; i < 50; i++) {
    try {
      const r = await fetch(`${BASE}/__stats`);
      if (r.ok) break;
    } catch { /* 未就绪 */ }
    await sleep(100);
  }

  let cdp;
  try {
    cdp = await launchChrome();

    /* T7 先做静态体积检查 */
    console.log('\n[T7] 模块正文体积');
    const size = fs.statSync(MODULE).size;
    check('keyboard-module.js 磁盘体积 <= 2048 字节', size <= BUDGET, `${size} 字节`);

    /* T1 默认横排 LTR 冷启动 */
    await coldStartCase(cdp, 'T1', '', 49681, 30, async (_c, geo) => {
      const sameRow = ['1', '2', '3', '4'].map((c) => geo.find((g) => g.cell === c));
      const xs = sameRow.map((g) => g.x);
      check('横排 LTR：同排屏幕 x 随 DOM 顺序递增', xs[1] > xs[0] && xs[2] > xs[1] && xs[3] > xs[2]);
    });

    /* T2 边缘停住（确定性序列：冲到右边缘、下边缘再验证 no-op） */
    console.log('\n[T2] 边缘无相邻按钮则停住（37 键）');
    await resetStats();
    const net2 = trackNetwork(cdp);
    await cdp.navigate(`${BASE}/`);
    const edgeSeq = [
      ...Array(3).fill('ArrowRight'),          /* 1 -> 4（右边缘） */
      ...Array(6).fill('ArrowRight'),          /* 边缘 no-op ×6 */
      ...Array(2).fill('ArrowDown'),           /* 4 -> 8 -> 12（下边缘） */
      ...Array(6).fill('ArrowDown'),           /* 边缘 no-op ×6 */
      ...Array(3).fill('ArrowLeft'),           /* 12 -> 9 */
      ...Array(8).fill('ArrowUp'),             /* 9 -> 5 -> 1，之后 no-op ×6 */
      ...Array(9).fill('ArrowLeft'),           /* 1 已在左边缘，全部 no-op */
    ];
    check(`T2 按键数 ${edgeSeq.length} 落在 24–37`, edgeSeq.length >= 24 && edgeSeq.length <= 37);
    for (const k of edgeSeq) await cdp.press(k);
    await waitReady(cdp);
    check('连续越界后焦点停在最后可达格（按钮 1）', await activeCell(cdp) === '1');
    const geo2 = await getGeometry(cdp);
    check('独立预言机推演一致', expectedCell(geo2, '1', edgeSeq) === '1');
    const s2 = await getStats();
    check('T2 冷启动模块仍只请求一次', s2.moduleRequests === 1, `${s2.moduleRequests} 次`);
    check('T2 正文 <= 2048 字节', s2.moduleBodyBytesTotal <= BUDGET, `${s2.moduleBodyBytesTotal} 字节`);

    /* T3 RTL */
    await coldStartCase(cdp, 'T3', '?dir=rtl', 20261209, 24, async (_c, geo) => {
      const row1 = ['1', '2', '3', '4'].map((c) => geo.find((g) => g.cell === c));
      check('RTL：同排屏幕 x 随 DOM 顺序递减（方向以屏幕为准）',
        row1[1].x < row1[0].x && row1[2].x < row1[1].x && row1[3].x < row1[2].x);
    });

    /* T4 竖排 column 流 */
    await coldStartCase(cdp, 'T4', '?flow=column', 112358, 27, async (_c, geo) => {
      const c1 = ['1', '2', '3'].map((c) => geo.find((g) => g.cell === c));
      const c2 = geo.find((g) => g.cell === '4');
      check('竖排：同列屏幕 y 随 DOM 顺序递增，换列后 x 才变化',
        c1[1].y > c1[0].y && c1[2].y > c1[1].y && Math.abs(c1[0].x - c1[1].x) < 1 && c2.x > c1[0].x);
    });

    /* T5 模块就绪后的实时导航 */
    console.log('\n[T5] 模块就绪后实时导航（再按 24 键，不得新增模块请求）');
    await resetStats();
    const net5 = trackNetwork(cdp);
    await cdp.navigate(`${BASE}/?t=live`);
    await cdp.press('ArrowRight'); /* 触发加载 */
    await waitReady(cdp);
    const before = await getStats();
    const liveSeq = makeSequence(777, 24);
    const geo5 = await getGeometry(cdp);
    const liveStart = await activeCell(cdp);
    for (const k of liveSeq) await cdp.press(k);
    const want5 = expectedCell(geo5, liveStart, liveSeq);
    const got5 = await activeCell(cdp);
    check('实时阶段焦点逐键移动且落点正确', got5 === want5, `期望 ${want5}，实际 ${got5}`);
    const after = await getStats();
    check('实时按键不产生新的模块请求', after.moduleRequests === before.moduleRequests,
      `before=${before.moduleRequests}, after=${after.moduleRequests}`);
    check('实时阶段模块请求总数仍为 1', after.moduleRequests === 1);

    /* T6 遗留页缺陷表征 */
    console.log('\n[T6] 遗留实现缺陷表征（每次按键重复请求同一脚本）');
    await resetStats();
    const net6 = trackNetwork(cdp);
    await cdp.navigate(`${BASE}/legacy.html?cb=${Date.now()}`);
    for (let i = 0; i < 5; i++) await cdp.press(DIRS[i % 4]);
    await sleep(800);
    const s6 = await getStats();
    check('遗留页 5 次按键产生 5 次模块请求（复现缺陷）', s6.moduleRequests === 5, `实际 ${s6.moduleRequests}`);
    const legacyUrls = net6.finished
      .filter((f) => f.url && f.url.includes('/keyboard-module.js?bug='))
      .map((f) => f.url.replace(BASE, ''));
    check('每次请求都是同一个 2KiB 脚本（仅缓存破坏参数不同）',
      legacyUrls.length === 5 && new Set(legacyUrls.map((u) => u.split('?')[0])).size === 1,
      JSON.stringify(legacyUrls));
    check('模块在遗留页被完整执行了 5 次（同一脚本重复传输/执行）',
      await cdp.eval('window.__gridLegacyLoaded') === 5);
    check('遗留实现下焦点未被键盘模块移动（缺陷后果）', await activeCell(cdp) === '1');

    /* 全程无外部地址 */
    const allUrls = [...net2.requests.values(), ...net5.requests.values(), ...net6.requests.values()];
    check('全程无任何 localhost 之外的请求', allUrls.every((u) => u.startsWith(BASE)),
      allUrls.find((u) => !u.startsWith(BASE)) || '');
  } catch (err) {
    failed += 1;
    failures.push('测试运行异常: ' + err.stack);
    console.error(err);
  } finally {
    if (cdp) await cdp.close();
    server.kill('SIGTERM');
  }

  console.log(`\n========== 结果：${passed} 通过 / ${failed} 失败 ==========`);
  if (failed) {
    failures.forEach((f) => console.log('  - ' + f));
    process.exit(1);
  }
}

main();
