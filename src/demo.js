// demo.js — 浏览器入口页接线：演示两种模式、绘制布局次数曲线、运行测试套件。

import { ReadingList } from './reading-list.js';
import { mulberry32, generateChanges, snapshotHeights } from './scenarios.js';
import { runAllTests } from './tests.js';

const mount = document.getElementById('readerMount');
const modeSelect = document.getElementById('modeSelect');
const changeCountInput = document.getElementById('changeCount');
const runOnceBtn = document.getElementById('runOnceBtn');
const runFiveBtn = document.getElementById('runFiveBtn');
const runTestsBtn = document.getElementById('runTestsBtn');
const testResults = document.getElementById('testResults');
const testSummary = document.getElementById('testSummary');
const anchorBadge = document.getElementById('anchorBadge');
const anchorIdText = document.getElementById('anchorIdText');

const TOTAL = 80;
const ANCHOR = 50;

const list = new ReadingList(mount, {
  count: TOTAL,
  anchorId: ANCHOR,
  rng: mulberry32(42),
});
list.placeAnchorAt(140);
anchorBadge.hidden = false;
anchorIdText.textContent = String(ANCHOR);

let roundSeed = 7000;

function readMode() {
  return modeSelect.value === 'naive' ? 'naive' : 'batched';
}

function readChangeCount() {
  const n = Number.parseInt(changeCountInput.value, 10);
  const maxN = ANCHOR - 1; // 演示轮只修改锚点上方段落
  if (!Number.isFinite(n) || n < 1 || n > maxN) {
    throw new Error(`变更段数需为 1…${maxN} 之间的整数（锚点上方段落数）`);
  }
  return n;
}

function runOneRound() {
  const mode = readMode();
  const n = readChangeCount();
  const heights = snapshotHeights(list);
  const changes = generateChanges({
    rng: mulberry32(roundSeed += 137),
    count: TOTAL,
    anchorId: ANCHOR,
    changeCount: n,
    area: 'above',
    currentHeights: heights,
  });
  const started = performance.now();
  const report = list.applyChanges(changes, mode);
  report.durationMs = Math.round((performance.now() - started) * 100) / 100;
  list.flash(changes.map((c) => c.pid));
  renderRoundStats(report);
  return report;
}

function renderRoundStats(r) {
  const stats = {
    layouts: `${r.layouts} 次（${r.mode === 'naive' ? '朴素 2n+1' : '批处理常数'}）`,
    drift: `${round2(r.anchorOffsetBefore)}px → ${round2(r.anchorOffsetAfter)}px，变化 ${round2(r.anchorDrift)}px`,
    applied: r.allApplied
      ? `全部 ${r.changedCount} 段生效（最大误差 ${round2(r.maxHeightError)}px）`
      : '存在未生效段落',
    correction: `scrollTop=${round2(r.scrollTopAfter)}px；触界=${r.clamped}`,
    duration: `${r.durationMs} ms`,
  };
  document.querySelectorAll('#roundStats b').forEach((b) => {
    const key = b.dataset.k;
    if (key in stats) b.textContent = stats[key];
  });
}

runOnceBtn.addEventListener('click', () => {
  try {
    runOneRound();
  } catch (err) {
    window.alert(err.message);
  }
});

runFiveBtn.addEventListener('click', () => {
  try {
    let last;
    for (let i = 0; i < 5; i += 1) last = runOneRound();
    window.console.info('[demo] 连续 5 轮完成，末轮报告：', last);
  } catch (err) {
    window.alert(err.message);
  }
});

// ---------------- 布局次数曲线（真实测量，非公式绘制） ----------------

function measureCurve() {
  const ns = [];
  const naive = [];
  const batched = [];
  for (let n = 1; n <= 45; n += 1) {
    ns.push(n);
    for (const mode of ['naive', 'batched']) {
      const engine = new ReadingList(detachedMount(), {
        count: TOTAL, anchorId: ANCHOR, rng: mulberry32(9000 + n),
      });
      engine.placeAnchorAt(140);
      const heights = snapshotHeights(engine);
      const changes = generateChanges({
        rng: mulberry32(9500 + n), count: TOTAL, anchorId: ANCHOR,
        changeCount: n, area: 'above', currentHeights: heights,
      });
      const r = engine.applyChanges(changes, mode);
      (mode === 'naive' ? naive : batched).push(r.layouts);
      engine.mount.remove();
    }
  }
  return { ns, naive, batched };
}

function detachedMount() {
  const el = document.createElement('div');
  el.style.cssText =
    'position:fixed;left:-10000px;top:0;width:560px;height:560px;';
  document.body.appendChild(el);
  return el;
}

function drawChart() {
  const canvas = document.getElementById('chart');
  const ctx = canvas.getContext('2d');
  const { ns, naive, batched } = measureCurve();
  const W = canvas.width;
  const H = canvas.height;
  const pad = { l: 46, r: 14, t: 16, b: 30 };
  const maxY = Math.max(...naive) + 4;

  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = '#1f2440';
  ctx.fillRect(0, 0, W, H);

  // 网格 + 纵轴刻度
  ctx.strokeStyle = '#2c3355';
  ctx.fillStyle = '#9aa3c7';
  ctx.font = '11px ui-monospace, Menlo, monospace';
  ctx.textAlign = 'right';
  for (let gy = 0; gy <= maxY; gy += 15) {
    const y = pad.t + (H - pad.t - pad.b) * (1 - gy / maxY);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(W - pad.r, y);
    ctx.stroke();
    ctx.fillText(String(gy), pad.l - 6, y + 4);
  }

  // 横轴刻度
  ctx.textAlign = 'center';
  for (let n = 5; n <= 45; n += 5) {
    const x = pad.l + (W - pad.l - pad.r) * (n / 45);
    ctx.fillText(String(n), x, H - 10);
  }
  ctx.fillText('变更段数 n', (pad.l + W - pad.r) / 2, H - 2);

  const xy = (arr, i) => [
    pad.l + (W - pad.l - pad.r) * (ns[i] / 45),
    pad.t + (H - pad.t - pad.b) * (1 - arr[i] / maxY),
  ];

  drawLine(ctx, naive, xy, '#ffb86b', 'naive');
  drawLine(ctx, batched, xy, '#7ef0c0', 'batched');

  // 题面参考点标注：n=32 → 65
  const i32 = ns.indexOf(32);
  const [x32, y32] = xy(naive, i32);
  ctx.fillStyle = '#ffb86b';
  ctx.beginPath();
  ctx.arc(x32, y32, 4, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#e8eaf6';
  ctx.textAlign = 'left';
  ctx.fillText('n=32 → 65 次', x32 + 7, y32 - 6);
}

function drawLine(ctx, arr, xy, color, key) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  arr.forEach((_, i) => {
    const [x, y] = xy(arr, i);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
  if (key === 'batched') {
    ctx.fillStyle = color;
    arr.forEach((_, i) => {
      const [x, y] = xy(arr, i);
      ctx.beginPath();
      ctx.arc(x, y, 2.2, 0, Math.PI * 2);
      ctx.fill();
    });
  }
}

// ---------------- 测试套件渲染 ----------------

runTestsBtn.addEventListener('click', () => runAndRenderTests());

async function runAndRenderTests() {
  runTestsBtn.disabled = true;
  testSummary.textContent = '运行中…';
  testSummary.className = 'test-summary';
  const results = await runAllTests();
  renderResults(results);
  runTestsBtn.disabled = false;
  return results;
}

function renderResults(results) {
  const passed = results.filter((r) => r.pass).length;
  const total = results.length;
  testSummary.textContent = `${passed}/${total} 通过`;
  testSummary.className = `test-summary ${passed === total ? 'ok' : 'fail'}`;

  const rows = results.map((r) => `
    <tr>
      <td class="num">${r.id}</td>
      <td>${r.name}<div class="detail">${escapeHtml(r.detail)}</div></td>
      <td>${r.kind}</td>
      <td class="${r.pass ? 'ok' : 'fail'}">${r.pass ? 'PASS' : 'FAIL'}</td>
      <td class="num">${r.durationMs} ms</td>
    </tr>`).join('');

  testResults.innerHTML = `
    <table>
      <thead><tr><th>编号</th><th>用例 / 实测指标</th><th>类型</th><th>结果</th><th>耗时</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function round2(v) {
  return Math.round(v * 100) / 100;
}

// 暴露给无头测试脚本（headless-runner.js）调用
window.__anchorTest = {
  runAllTests,
  runAndRenderTests,
  getEnvironment: () => ({
    userAgent: window.navigator.userAgent,
    totalParagraphs: TOTAL,
    anchorId: ANCHOR,
  }),
};

// 无头模式（URL 带 ?headless=1）：自动运行并把结果挂到 window 上
if (new URLSearchParams(window.location.search).get('headless') === '1') {
  window.__headlessResults = null;
  window.__headlessError = null;
  runAllTests()
    .then((results) => {
      window.__headlessResults = results;
    })
    .catch((err) => {
      window.__headlessError = err && err.stack ? err.stack : String(err);
    });
}

drawChart();
