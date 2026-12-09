import { Experiment } from './app.js';
import { RESOURCE_KINDS, KIND_IDS } from './config.js';
import { planWaves } from './wave-runner.js';

const els = {
  itemCount: document.getElementById('itemCount'),
  maxPerWave: document.getElementById('maxPerWave'),
  missingLegend: document.getElementById('missingLegend'),
  runBtn: document.getElementById('runBtn'),
  stepBtn: document.getElementById('stepBtn'),
  resetBtn: document.getElementById('resetBtn'),
  planText: document.getElementById('planText'),
  envCheck: document.getElementById('envCheck'),
  statusBox: document.getElementById('statusBox'),
  totalsGrid: document.getElementById('totalsGrid'),
  grandBox: document.getElementById('grandBox'),
  historyBox: document.getElementById('historyBox'),
  capText: document.getElementById('capText'),
  rawMeta: document.getElementById('rawMeta'),
  rawBody: document.getElementById('rawBody'),
};

const KIND_LABEL = Object.fromEntries(RESOURCE_KINDS.map((k) => [k.id, k.label]));
let experiment = null;
let currentPlan = [];
let nextWave = 1;
let running = false;

function fmtBytes(n) {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(2)} MiB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${n} B`;
}

function setStatus(text, mode = '') {
  els.statusBox.textContent = text;
  els.statusBox.className = `status ${mode}`.trim();
}

function missingMap() {
  return els.missingLegend.checked ? new Set(['legend']) : null;
}

function readParams() {
  const n = Number(els.itemCount.value);
  const k = Number(els.maxPerWave.value);
  if (!Number.isInteger(n) || n < 0) throw new Error('项目总数必须是非负整数');
  if (!Number.isInteger(k) || k <= 0) throw new Error('每波上限必须是正整数');
  return { n, k };
}

function refreshPlan() {
  try {
    const { n, k } = readParams();
    currentPlan = planWaves(n, k);
    nextWave = 1;
    const parts = currentPlan.map(
      (w) => `第${w.wave}波 ${w.itemCount} 项${w.isHalfWave ? '（半波）' : ''}`,
    );
    els.planText.textContent = parts.length
      ? `共 ${parts.length} 波：${parts.join('、')}`
      : 'N=0：没有波次，累计值保持为 0。';
  } catch (err) {
    els.planText.textContent = err.message;
    currentPlan = [];
  }
}

function renderTotals() {
  const store = experiment.store;
  els.totalsGrid.innerHTML = KIND_IDS.map((id) => {
    const t = store.totals[id];
    return `
      <div class="stat">
        <div class="name">${KIND_LABEL[id]}（${id}）</div>
        <div class="num">${t.count} 次</div>
        <div class="bytes">解码 ${fmtBytes(t.decodedBytes)}</div>
      </div>`;
  }).join('');
  const g = store.grandTotal;
  els.grandBox.innerHTML = `
    <div><span class="muted">分类总次数</span><br /><b>${g.count} 次</b></div>
    <div><span class="muted">解码字节合计</span><br /><b>${fmtBytes(g.decodedBytes)}</b></div>
    <div><span class="muted">已完成波次</span><br /><b>${store.waveHistory.length} 波</b></div>`;
  els.capText.textContent = store.rawCap;
}

function renderHistory() {
  const h = experiment.store.waveHistory;
  if (!h.length) {
    els.historyBox.innerHTML = '<p class="muted">尚无波次。</p>';
    return;
  }
  els.historyBox.innerHTML = h.map((s) => {
    const rows = KIND_IDS.map((id) => {
      const c = s.cumulative[id];
      return `<span>${KIND_LABEL[id]}：<b>${c.count}</b> 次 / <b>${fmtBytes(c.decodedBytes)}</b></span>`;
    }).join('');
    return `
      <div class="history-item">
        <div class="head">
          <strong>第 ${s.wave} 波结束（本波 ${s.itemCount} 项）</strong>
          <code>原始条目保留 ${s.rawRetained} 条</code>
        </div>
        <div class="kv">${rows}</div>
      </div>`;
  }).join('');
}

function renderRaw() {
  const store = experiment.store;
  const entries = store.rawEntries;
  const perContext = { main: 0, worker: 0 };
  for (const e of entries) perContext[e.context] += 1;
  els.rawMeta.textContent =
    `当前 ${entries.length} / 上限 ${store.rawCap} 条；其中主文档 ${perContext.main} 条、` +
    `工作线程 ${perContext.worker} 条。FIFO 滚动，同地址重复响应各自独立保留。`;
  els.rawBody.innerHTML = entries.map((e, i) => `
    <tr>
      <td>${i + 1}</td>
      <td>${e.wave}</td>
      <td><span class="tag ${e.context}">${e.context === 'main' ? '主文档' : '工作线程'}</span></td>
      <td>${KIND_LABEL[e.kind] ?? e.kind}</td>
      <td>${e.responseStatus || '—'}</td>
      <td>${e.decodedBodySize} B</td>
      <td>${e.duration.toFixed(2)}</td>
      <td class="urlcell" title="${e.name}">${e.name}</td>
    </tr>`).join('');
}

function renderAll() {
  renderTotals();
  renderHistory();
  renderRaw();
}

function ensureExperiment(k) {
  if (!experiment) experiment = new Experiment(k);
  else experiment.setMaxPerWave(k);
}

async function runRemaining() {
  if (running) return;
  let params;
  try {
    params = readParams();
  } catch (err) {
    setStatus(err.message, 'error');
    return;
  }
  running = true;
  els.runBtn.disabled = true;
  els.stepBtn.disabled = true;
  ensureExperiment(params.k);
  try {
    while (nextWave <= currentPlan.length) {
      const step = currentPlan[nextWave - 1];
      setStatus(`正在执行第 ${step.wave} 波（${step.itemCount} 项，主文档与线程对同样地址各自独立请求）…`, 'running');
      // eslint-disable-next-line no-await-in-loop
      await experiment.runWave(step.wave, step.startIndex, step.itemCount, { missingKinds: missingMap() });
      nextWave += 1;
      renderAll();
    }
    setStatus(`全部 ${currentPlan.length} 波完成。线程已终止，其贡献仍保留在累计值中。`, 'done');
  } catch (err) {
    setStatus(`执行失败：${err.message || err}`, 'error');
  } finally {
    running = false;
    els.runBtn.disabled = false;
    els.stepBtn.disabled = false;
  }
}

async function runOneStep() {
  if (running) return;
  let params;
  try {
    params = readParams();
  } catch (err) {
    setStatus(err.message, 'error');
    return;
  }
  if (nextWave > currentPlan.length) {
    setStatus('计划中的波次已全部完成，可重置后重新开始。', 'error');
    return;
  }
  running = true;
  els.runBtn.disabled = true;
  els.stepBtn.disabled = true;
  ensureExperiment(params.k);
  const step = currentPlan[nextWave - 1];
  try {
    setStatus(`正在执行第 ${step.wave} 波…`, 'running');
    await experiment.runWave(step.wave, step.startIndex, step.itemCount, { missingKinds: missingMap() });
    nextWave += 1;
    renderAll();
    setStatus(
      `第 ${step.wave} 波结束：累计快照已冻结，主文档计时记录已清空（贡献已入账，不丢失）。`,
      'done',
    );
  } catch (err) {
    setStatus(`执行失败：${err.message || err}`, 'error');
  } finally {
    running = false;
    els.runBtn.disabled = false;
    els.stepBtn.disabled = false;
  }
}

function resetAll() {
  experiment = null;
  if (typeof performance.clearResourceTimings === 'function') {
    performance.clearResourceTimings();
  }
  refreshPlan();
  try {
    ensureExperiment(readParams().k);
  } catch (err) {
    setStatus(err.message, 'error');
    return;
  }
  renderAll();
  setStatus('已重置。');
}

function envSelfCheck() {
  const checks = [
    ['Worker 可用', typeof Worker !== 'undefined'],
    ['performance.getEntriesByType 可用', typeof performance.getEntriesByType === 'function'],
    ['performance.clearResourceTimings 可用', typeof performance.clearResourceTimings === 'function'],
    ['ES Module 动态导入可用', typeof import === 'function'],
  ];
  els.envCheck.innerHTML = checks
    .map(([name, ok]) => `${ok ? '✅' : '❌'} ${name}`)
    .join('<br />');
}

els.runBtn.addEventListener('click', runRemaining);
els.stepBtn.addEventListener('click', runOneStep);
els.resetBtn.addEventListener('click', resetAll);
els.itemCount.addEventListener('change', resetAll);
els.maxPerWave.addEventListener('change', resetAll);

refreshPlan();
ensureExperiment(readParams().k);
renderAll();
envSelfCheck();

// 供自动化测试直接驱动
window.__experimentApp = {
  Experiment,
  planWaves,
  get experiment() {
    return experiment;
  },
  resetAll,
};
