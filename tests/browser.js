// 浏览器测试页逻辑：渲染共享套件结果 + 驱动真实 index.html 的 iframe 集成测试。
import { runSuite } from './suite.js';
import { DATASET_KEYS } from '../src/datasets.js';

const summary = document.getElementById('summary');
const summaryText = document.getElementById('summary-text');
const summaryCounts = document.getElementById('summary-counts');
const suiteResult = document.getElementById('suite-result');
const checkList = document.getElementById('check-list');
const perfCards = document.getElementById('perf-cards');
const frame = document.getElementById('app-frame');
const e2eLog = document.getElementById('e2e-log');

const e2eChecks = [];
let e2eDone = false;
function e2eAssert(name, cond, detail = '') {
  e2eChecks.push({ name, ok: !!cond, detail });
  const line = `${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`;
  e2eLog.textContent += `${line}\n`;
  // 同步把失败项打到控制台，便于 headless 采集
  if (!cond) console.error('[e2e]', name, detail);
}
function log(msg) {
  e2eLog.textContent += `${msg}\n`;
}

// ---------- 1. 共享套件 ----------
const report = runSuite();
window.__SUITE_REPORT__ = report;

suiteResult.hidden = false;
suiteResult.dataset.result = report.ok ? 'pass' : 'fail';
suiteResult.textContent = `suite ${report.passed}/${report.total}`;

summaryCounts.textContent = `套件断言 ${report.passed}/${report.total} 通过`;
for (const c of report.checks) {
  const li = document.createElement('li');
  const badge = document.createElement('span');
  badge.className = `check-badge ${c.ok ? 'pass' : 'fail'}`;
  badge.textContent = c.ok ? 'PASS' : 'FAIL';
  const body = document.createElement('div');
  const name = document.createElement('div');
  name.className = 'check-name';
  name.textContent = c.name;
  body.appendChild(name);
  if (c.detail) {
    const detail = document.createElement('div');
    detail.className = 'check-detail';
    detail.textContent = c.detail;
    body.appendChild(detail);
  }
  li.appendChild(badge);
  li.appendChild(body);
  checkList.appendChild(li);
}

for (const key of DATASET_KEYS) {
  const d = report.datasets[key];
  const card = document.createElement('div');
  card.className = 'perf-card';
  card.innerHTML = `
    <h3>${d.label}</h3>
    <table>
      <tr><td>探针点 / 热区</td><td>${d.pointCount} / ${d.zoneCount}</td></tr>
      <tr><td>精确轮廓检查</td><td>${d.exactChecks}</td></tr>
      <tr><td>平均 / 点（预算 2）</td><td>${d.avgPerPoint.toFixed(4)} / ${d.maxPerPoint}</td></tr>
      <tr><td>预算余量（2N−E）</td><td>${2 * d.pointCount - d.exactChecks}</td></tr>
      <tr><td>整轮耗时 / 吞吐</td><td>${d.roundMs} ms · ${d.throughput}/s</td></tr>
      <tr><td>加压 12000 点</td><td>${d.stress.ms} ms · avg ${d.stress.avgPerPoint.toFixed(4)}</td></tr>
      <tr><td>朴素全量对照</td><td>${d.naiveFullScanChecks} 次</td></tr>
    </table>`;
  perfCards.appendChild(card);
}

function refreshSummary() {
  const e2ePassed = e2eChecks.filter((c) => c.ok).length;
  const e2eOk = e2eDone && e2eChecks.length > 0 && e2eChecks.every((c) => c.ok);
  // 套件结论先落盘到 body 与 #suite-result；iframe 集成未完成前总览保持 pending，
  // 避免 headless 提前 dump 时读到瞬时的 fail 标记。
  document.body.dataset.suiteResult = report.ok ? 'pass' : 'fail';
  if (!e2eDone) {
    summary.dataset.result = 'pending';
    summaryText.textContent = report.ok
      ? `套件 ${report.passed}/${report.total} 全部通过；iframe 入口集成进行中…`
      : `套件存在失败：${report.passed}/${report.total}（见下方明细）`;
    summaryCounts.textContent = `suite data-result=${report.ok ? 'pass' : 'fail'}`;
    window.__BROWSER_REPORT__ = { suite: report, e2e: e2eChecks, ok: false, e2ePending: true };
    return;
  }
  const allOk = report.ok && e2eOk;
  summary.dataset.result = allOk ? 'pass' : 'fail';
  summaryText.textContent = allOk
    ? `全部通过：套件 ${report.passed}/${report.total}，入口集成 ${e2ePassed}/${e2eChecks.length}`
    : `存在失败：套件 ${report.passed}/${report.total}，入口集成 ${e2ePassed}/${e2eChecks.length}`;
  summaryCounts.textContent = `data-result=${allOk ? 'pass' : 'fail'}`;
  document.body.dataset.testResult = allOk ? 'pass' : 'fail';
  window.__BROWSER_REPORT__ = { suite: report, e2e: e2eChecks, ok: allOk };
}
refreshSummary(); // 套件结果先落盘，headless 即使提前 dump 也能读到套件结论

// ---------- 2. iframe 真实入口集成 ----------
function waitForFrameLoad(frameEl, url) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('iframe 加载超时')), 15000);
    frameEl.addEventListener('load', () => { clearTimeout(timer); resolve(); }, { once: true });
    frameEl.src = url;
  });
}

async function driveEntryE2E() {
  try {
    log('加载 ../index.html …');
    await waitForFrameLoad(frame, '../index.html');
    const win = frame.contentWindow;
    const doc = frame.contentDocument;
    if (!win || !doc) throw new Error('无法访问 iframe 文档（需经 HTTP 同源打开）');
    await win.__board.ready;
    // 等待首屏数据集就绪
    await new Promise((r) => setTimeout(r, 60));

    const canvas = doc.getElementById('board');
    const badge = doc.getElementById('hover-badge');
    const hbNo = doc.getElementById('hb-no');
    const hbMeta = doc.getElementById('hb-meta');

    function dispatchAtDesign(p) {
      const rect = canvas.getBoundingClientRect();
      const { W, H } = win.__board.api.state.ds.layout;
      const cx = rect.left + (p.x / W) * rect.width;
      const cy = rect.top + (p.y / H) * rect.height;
      const evt = new win.PointerEvent('pointermove', {
        bubbles: true, cancelable: true, composed: true,
        pointerId: 1, pointerType: 'mouse', isPrimary: true,
        clientX: cx, clientY: cy,
      });
      canvas.dispatchEvent(evt);
      return { cx, cy };
    }
    function badgeState() {
      return { no: hbNo.textContent.trim(), state: badge.dataset.state, meta: hbMeta.textContent };
    }
    function curatedPoint(id) {
      return win.__board.api.state.round.curated.find((q) => q.id === id).p;
    }

    // 用例 1：32 栏第 1 栏缺口中心 -> 下层 #01（真实 PointerEvent 走完整 handler）
    const gap32 = curatedPoint('c01-anchor-gap-center');
    const c1 = dispatchAtDesign(gap32);
    await new Promise((r) => setTimeout(r, 20));
    let b = badgeState();
    e2eAssert('32 栏缺口中心悬停编号为下层 #01', b.no === '#01' && b.state === 'hit', JSON.stringify(b));
    e2eAssert('32 栏缺口处徽标文案包含“下层”', b.meta.includes('下层'), b.meta);

    // 用例 2：同栏上层深部 -> 上层 #02（叠放顺序正确）
    dispatchAtDesign(curatedPoint('c01-anchor-upper-deep'));
    await new Promise((r) => setTimeout(r, 20));
    b = badgeState();
    e2eAssert('32 栏上层深部悬停编号为上层 #02', b.no === '#02' && b.state === 'hit', JSON.stringify(b));

    // 用例 3：第 7 栏缺口中心 -> 下层 #13（32 样本中段栏，验证逐栏编号）
    dispatchAtDesign(curatedPoint('c07-anchor-gap-center'));
    await new Promise((r) => setTimeout(r, 20));
    b = badgeState();
    e2eAssert('32 栏第 7 栏缺口穿透到下层 #13', b.no === '#13', JSON.stringify(b));

    // 用例 4：栏间沟槽空白 -> 清空为 —
    dispatchAtDesign(curatedPoint('gutter-1-upper-band'));
    await new Promise((r) => setTimeout(r, 20));
    b = badgeState();
    e2eAssert('移入栏间空白后编号清空（— 且 state=empty）', b.no === '—' && b.state === 'empty', JSON.stringify(b));

    // 用例 5：派发 pointerleave -> 清空
    canvas.dispatchEvent(new win.PointerEvent('pointerleave', { bubbles: false, pointerId: 1, pointerType: 'mouse' }));
    await new Promise((r) => setTimeout(r, 20));
    b = badgeState();
    e2eAssert('pointerleave 后清空', b.no === '—' && b.state === 'empty', JSON.stringify(b));

    // 用例 6：切换到 45 栏（改变缺口位置），第 7 栏缺口 -> 下层 #13
    win.__board.api.loadDataset('wide45');
    await new Promise((r) => setTimeout(r, 30));
    const gap45 = curatedPoint('c07-anchor-gap-center');
    const off45 = win.__board.api.state.ds.columns[6].upper.gap.offsetFrac;
    // 与 32 样本同栏（第 7 栏，i=6）归一化缺口偏移必须不同
    const off32Col7 = report.gapOffsetPairs.find((q) => q.i === 7).a;
    e2eAssert('45 栏第 7 栏缺口位置相对 32 样本已改变', Math.abs(off45 - off32Col7) > 1e-9, `32 offset=${off32Col7} -> 45 offset=${Number(off45).toFixed(3)}`);
    dispatchAtDesign(gap45);
    await new Promise((r) => setTimeout(r, 20));
    b = badgeState();
    e2eAssert('45 栏移位后缺口中心仍穿透到下层 #13', b.no === '#13' && b.state === 'hit', JSON.stringify(b));

    // 用例 7：45 栏第 45 栏（末栏）上层 -> #90（编号边界）
    dispatchAtDesign(curatedPoint('c45-anchor-upper-deep'));
    await new Promise((r) => setTimeout(r, 20));
    b = badgeState();
    e2eAssert('45 栏末栏上层编号为 #90', b.no === '#90', JSON.stringify(b));

    // 用例 8：坐标映射确实把事件送到了画布（客户端坐标在 rect 内）
    const rect = canvas.getBoundingClientRect();
    e2eAssert('合成客户端坐标落在画布可视矩形内',
      c1.cx >= rect.left && c1.cx <= rect.right && c1.cy >= rect.top && c1.cy <= rect.bottom,
      `client=(${c1.cx.toFixed(1)},${c1.cy.toFixed(1)}) rect=[${rect.left.toFixed(0)},${rect.top.toFixed(0)},${rect.right.toFixed(0)},${rect.bottom.toFixed(0)}]`);

    log(`集成测试完成：${e2eChecks.filter((c) => c.ok).length}/${e2eChecks.length} 通过`);
  } catch (err) {
    e2eAssert('集成测试执行无异常', false, err && err.stack ? err.stack : String(err));
    console.error('[e2e] fatal', err);
  } finally {
    e2eDone = true;
    refreshSummary();
  }
}

driveEntryE2E();
