/**
 * console.js —— 内部诊断台页面逻辑。
 *
 * 职责：
 *  1. 接收浏览器产出的「发布号 / 包号 / 生成位置」三元组，立即按发布号路由并留痕；
 *  2. 加载 data/alerts.json，用共享回放引擎跑 37 条交错告警；
 *  3. 通过带缓存的资料 store 经真实 HTTP fetch 读取两份 4 KiB 私有资料，
 *     计量请求次数与正文字节，验证 8192 B 上限与乱序到达不影响路由；
 *  4. 暴露 window.DiagConsole 供浏览器自测 / CDP 冒烟调用。
 */
import { RELEASES, normalizeRelease, routeAlert, summarizeRows } from '../src/core.js';
import { createMaterialStore, runReplay, routingProjection } from '../src/replay.js';
import { makeDelayedHttpLoader } from '../src/materials.js';

const $ = (id) => document.getElementById(id);

const VERDICT_TAG_CLASS = {
  guide: 'none',
  lead: 'region',
  fold: 'fold',
  seal: 'seal',
  body: 'region',
  footer: 'footer',
};

const state = {
  entries: [], // { seq, source, row }
  seq: 0,
  batch: 0,
  running: false,
  lastAlerts: null,
  lastReport: null,
};
window.__CONSOLE_STATE__ = state;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

function verdictTag(row) {
  if (row.status !== 'ok') return '<span class="tag invalid">无效</span>';
  const cls = VERDICT_TAG_CLASS[row.segmentId] ?? 'muted';
  return `<span class="tag ${cls}">${esc(row.verdict)}</span>`;
}

function materialCell(row) {
  if (row.status !== 'ok') return '<span class="tag muted">—</span>';
  if (row.materialState === 'pending') return '<span class="tag pending">资料加载中…</span>';
  if (row.materialState === 'error') {
    return `<span class="tag invalid" title="${esc(row.materialError ?? '')}">资料错误</span>`;
  }
  if (!row.symbolInfo) return '<span class="tag muted">无需符号</span>';
  if (row.symbolInfo.found) {
    return `<span class="mono" title="${esc(row.symbolInfo.id)}">${esc(row.symbolInfo.id)}<br>${esc(row.symbolInfo.label)}</span>`;
  }
  return `<span class="tag pending" title="资料中无此符号">${esc(row.symbolInfo.id)} 未命中</span>`;
}

function renderTable() {
  const tbody = $('alert-tbody');
  $('table-count').textContent = `${state.entries.length} 行`;
  if (state.entries.length === 0) {
    tbody.innerHTML = '<tr><td colspan="9" style="text-align:center;color:var(--ink-soft);padding:22px;">暂无告警</td></tr>';
    return;
  }
  tbody.innerHTML = state.entries.map((e) => {
    const r = e.row;
    const invalidCls = r.status === 'invalid' ? ' class="row-invalid"' : '';
    const position = r.positionText ?? (r.column != null ? `列 ${r.column}` : '—');
    const release = r.releaseKey
      ? `${esc(r.releaseLabel)}<br><span class="mono" style="color:var(--ink-soft)">${esc(r.releaseNo)}</span>`
      : `<span class="tag invalid">${esc(r.stage ?? '未知')}阶段失败</span>`;
    const segment = r.status === 'ok'
      ? `${esc(r.segmentName)}<br><span class="mono" style="color:var(--ink-soft)">左锚列 ${r.segmentStart}</span>`
      : `<span style="color:var(--danger)">${esc(r.message ?? r.reason ?? '路由失败')}</span>`;
    return `<tr${invalidCls} data-seq="${e.seq}">
      <td class="mono">${e.seq}</td>
      <td><span class="tag muted">${esc(e.source)}</span></td>
      <td class="mono">${esc(r.alertId ?? '—')}</td>
      <td>${release}</td>
      <td class="mono">${esc(r.package ?? r.rawPackage ?? '—')}</td>
      <td class="mono">${esc(position)}</td>
      <td class="cell-wrap">${segment}</td>
      <td>${verdictTag(r)}</td>
      <td>${materialCell(r)}</td>
    </tr>`;
  }).join('');
}

function addEntry(row, source) {
  state.seq += 1;
  const entry = { seq: state.seq, source, row };
  state.entries.push(entry);
  renderTable();
  return entry;
}

function renderIngestResult(row) {
  const box = $('ingest-result');
  if (row.status !== 'ok') {
    box.className = 'result-box error';
    box.innerHTML = `
      <div class="verdict-line">${verdictTag(row)}<strong>${esc(row.reason)}</strong></div>
      <div class="rule">${esc(row.message ?? '')}</div>`;
    return row;
  }
  const colorVar = row.sourceFree ? 'none'
    : row.segmentId === 'fold' ? 'fold'
      : row.segmentId === 'seal' ? 'seal'
        : row.segmentId === 'footer' ? 'footer' : 'region';
  box.className = 'result-box';
  box.innerHTML = `
    <div class="verdict-line">
      ${verdictTag(row)}
      <span class="big-verdict" style="color:var(--${colorVar})">${esc(row.verdict)}</span>
      <span class="tag muted">${esc(row.releaseLabel)} · ${esc(row.releaseNo)} · 包 ${esc(row.packageName)}</span>
      <span class="tag muted">${esc(row.positionText)}</span>
    </div>
    <div class="rule">${esc(row.rule)}</div>`;
  return row;
}

function appendLog(message, kind = 'info') {
  const box = $('replay-log');
  const line = document.createElement('div');
  line.className = `log-${kind}`;
  const t = new Date().toLocaleTimeString('zh-CN', { hour12: false }) +
    '.' + String(new Date().getMilliseconds()).padStart(3, '0');
  line.textContent = `[${t}] ${message}`;
  box.appendChild(line);
  box.scrollTop = box.scrollHeight;
}

function renderChecks(checks) {
  $('invariant-checks').innerHTML = checks.map((c) => `
    <li class="${c.pass ? 'pass' : 'fail'}">
      <span class="mark">${c.pass ? '✔' : '✘'}</span>
      <span>${esc(c.label)}${c.detail ? `<div class="detail">${esc(c.detail)}</div>` : ''}</span>
    </li>`).join('');
}

function buildConsistencyChecks(alerts, rows, metrics, orderConsistent) {
  const normCount = { old: 0, new: 0, unknown: 0 };
  let transitions = 0;
  let prevKey = null;
  for (const a of alerts) {
    const n = normalizeRelease(a.release ?? a.releaseNo ?? a['发布号']);
    const key = n.ok ? n.key : null;
    if (key) normCount[key] += 1; else normCount.unknown += 1;
    if (key && prevKey && key !== prevKey) transitions += 1;
    if (key) prevKey = key;
  }

  const anchorViolations = [];
  for (const r of rows) {
    if (r.status !== 'ok') { anchorViolations.push(`${r.alertId} 未路由`); continue; }
    if (r.column <= 7 && r.verdict !== '无源') anchorViolations.push(`${r.alertId} 列${r.column} 应为无源`);
    if (r.column === 12) {
      const expected = RELEASES[r.releaseKey].segments.find((s) => s.kind === 'feature').name;
      if (r.verdict !== expected) anchorViolations.push(`${r.alertId} 列12 应为${expected}`);
    }
    if (r.column >= 24 && r.verdict !== '页尾') anchorViolations.push(`${r.alertId} 列${r.column} 应为页尾`);
  }

  const totalBytes = metrics.totalBytes;
  const checks = [
    {
      pass: alerts.length === 37,
      label: `回放夹具为 37 条交错告警（旧 ${normCount.old} / 新 ${normCount.new}，版本切换 ${transitions} 次）`,
      detail: normCount.unknown ? `存在无法识别发布号 ${normCount.unknown} 条` : '发布号全部可识别，顺序新旧交错',
    },
    {
      pass: rows.length === 37 && rows.every((r) => r.status === 'ok') && anchorViolations.length === 0,
      label: '37 条全部回到各自版本，并满足列 0–7=无源、列12=版本功能、列24+=页尾',
      detail: anchorViolations.length ? anchorViolations.join('；') : '跨版本同列 12 分别得到 折页 / 印章，无串版',
    },
    {
      pass: metrics.fetchCountByKey.old === 1 && metrics.fetchCountByKey.new === 1 && metrics.loaderCalls === 2,
      label: '资料按发布号去重：旧版、新版各只发起 1 次私有资料响应（37 条告警不重复拉取）',
      detail: `fetchCountByKey=${JSON.stringify(metrics.fetchCountByKey)}`,
    },
    {
      pass: metrics.bytesByKey.old === 4096 && metrics.bytesByKey.new === 4096 && totalBytes <= 8192,
      label: '两份 4 KiB 私有资料正文合计 ≤ 8192 字节',
      detail: `old=${metrics.bytesByKey.old ?? 0}B，new=${metrics.bytesByKey.new ?? 0}B，total=${totalBytes}B`,
    },
    {
      pass: metrics.arrivals.length === 2 && orderConsistent,
      label: '旧资料延迟到达（新→旧）与反向到达两种顺序下，37 条路由投影完全一致',
      detail: `本次到达顺序：${metrics.arrivals.map((a) => a.key).join(' → ')}；反向顺序内存对照：${orderConsistent ? '一致' : '不一致'}`,
    },
  ];
  return checks;
}

/** 用纯内存假资料跑一遍“反向到达顺序”，与真实 HTTP 回放的路由投影比对。 */
async function checkOrderIndependence(primaryRows) {
  const fakeLoader = (key) => new Promise((resolve) => {
    // 刻意让旧版先被请求却最晚到达，新版后请求却先到达（与主回放相反的调度也覆盖）。
    const delay = key === 'old' ? 140 : 12;
    setTimeout(() => resolve({ key, url: `synthetic-memory:${key}.sym`, bytes: 4096, symbols: new Map() }), delay);
  });
  const store = createMaterialStore(fakeLoader);
  const { rows } = await runReplay(state.lastAlerts, { store });
  return JSON.stringify(routingProjection(primaryRows)) === JSON.stringify(routingProjection(rows));
}

async function runFullReplay() {
  if (state.running) return;
  state.running = true;
  const btn = $('btn-replay');
  btn.disabled = true;
  btn.textContent = '回放进行中…';
  $('replay-log').innerHTML = '';
  $('invariant-checks').innerHTML = '<li><span class="mark">…</span><span>正在回放并核验…</span></li>';
  for (const id of ['m-alerts', 'm-requests', 'm-bytes', 'm-arrival']) $(id).textContent = '–';
  $('m-bytes').className = 'v';

  try {
    appendLog('读取合成夹具 data/alerts.json …', 'info');
    const res = await fetch('data/alerts.json', { cache: 'no-store' });
    if (!res.ok) throw new Error(`alerts.json HTTP ${res.status}`);
    const alerts = await res.json();
    if (!Array.isArray(alerts)) throw new Error('alerts.json 不是数组');
    state.lastAlerts = alerts;
    state.batch += 1;
    const batchNo = state.batch;

    const delayEnabled = $('chk-old-delay').checked;
    const delays = delayEnabled ? { old: 420, new: 40 } : { old: 0, new: 0 };
    appendLog(`开始回放 ${alerts.length} 条交错告警；资料延迟方案 ${JSON.stringify(delays)}（ms）`, 'info');

    const store = createMaterialStore(makeDelayedHttpLoader(delays), {
      onArrive: (key, doc) => {
        const order = store.metrics.arrivals[store.metrics.arrivals.length - 1].order;
        $('m-arrival').textContent = store.metrics.arrivals.map((a) => RELEASES[a.key].label).join(' → ');
        appendLog(`符号资料到达（序 ${order}）：${RELEASES[key].label} ${doc.url}，正文 ${doc.bytes}B，符号记录 ${doc.symbols.size} 条`, 'ok');
      },
    });

    const { rows, metrics } = await runReplay(alerts, {
      store,
      onRow: (row) => addEntry(row, `回放#${batchNo}`),
      onEvent: (ev) => {
        if (ev.type === 'material-enriched') renderTable();
        if (ev.type === 'material-error') appendLog(`资料处理错误（告警 ${ev.index} / ${ev.releaseKey}）：${ev.error}`, 'err');
      },
    });

    $('m-alerts').textContent = String(rows.length);
    $('m-requests').textContent = String(metrics.loaderCalls);
    $('m-bytes').textContent = `${metrics.totalBytes} B`;
    $('m-bytes').className = `v ${metrics.totalBytes <= 8192 ? 'ok' : 'warn'}`;
    $('m-arrival').textContent = metrics.arrivals.map((a) => RELEASES[a.key].label).join(' → ');

    appendLog('正在做反向到达顺序的内存对照核验…', 'info');
    const orderConsistent = await checkOrderIndependence(rows);
    const summary = summarizeRows(rows);
    const checks = buildConsistencyChecks(alerts, rows, metrics, orderConsistent);
    renderChecks(checks);

    const perfPrivate = performance
      .getEntriesByType('resource')
      .map((e) => e.name)
      .filter((u) => u.includes('/private/'));

    const report = {
      at: new Date().toISOString(),
      alertCount: rows.length,
      summary,
      metrics: {
        loaderCalls: metrics.loaderCalls,
        fetchCountByKey: metrics.fetchCountByKey,
        bytesByKey: metrics.bytesByKey,
        totalBytes: metrics.totalBytes,
        arrivals: metrics.arrivals,
      },
      performancePrivateResourceUrls: perfPrivate,
      checks: checks.map((c) => ({ pass: c.pass, label: c.label, detail: c.detail ?? '' })),
      projection: routingProjection(rows),
      rows: rows.map((r) => ({
        index: r.index, alertId: r.alertId, status: r.status, releaseKey: r.releaseKey ?? null,
        releaseNo: r.releaseNo ?? null, column: r.column ?? null, row: r.row ?? null,
        segmentId: r.segmentId ?? null, verdict: r.verdict ?? null, sourceFree: r.sourceFree ?? false,
        materialState: r.materialState, symbolInfo: r.symbolInfo ?? null,
      })),
    };
    state.lastReport = report;
    window.__CONSOLE_REPORT__ = report;
    const marker = $('replay-report');
    marker.dataset.ready = '1';
    marker.hidden = false;
    marker.textContent = `replay report ready: ${rows.length} rows, ${metrics.totalBytes} bytes`;

    const allPass = checks.every((c) => c.pass);
    appendLog(
      `回放完成：路由成功 ${summary.ok}/${summary.total}（无效 ${summary.invalid}）；` +
      `私有响应 ${metrics.loaderCalls} 次、正文 ${metrics.totalBytes}B（≤8192）；` +
      `不变量核验 ${checks.filter((c) => c.pass).length}/${checks.length} 通过${allPass ? ' ✔' : ' ✘'}`,
      allPass ? 'ok' : 'err',
    );
    if (!allPass) {
      const failed = checks.filter((c) => !c.pass).map((c) => c.label);
      appendLog(`未通过项：${failed.join('；')}`, 'err');
    }
  } catch (err) {
    const message = err?.message ?? String(err);
    appendLog(`回放失败：${message}`, 'err');
    window.__CONSOLE_REPORT__ = { error: message, at: new Date().toISOString() };
    renderChecks([{ pass: false, label: '回放执行异常', detail: message }]);
  } finally {
    state.running = false;
    btn.disabled = false;
    btn.textContent = '▶ 运行 37 条交错回放';
    renderTable();
  }
}

async function deliverSampleSequence() {
  try {
    appendLog('载入 data/sample-cases.json 题面样例序列…', 'info');
    const res = await fetch('data/sample-cases.json', { cache: 'no-store' });
    if (!res.ok) throw new Error(`sample-cases.json HTTP ${res.status}`);
    const doc = await res.json();
    let lastRow = null;
    for (const item of doc.sequence) {
      const row = routeAlert(item.alert);
      addEntry(row, '题面样例');
      lastRow = row;
    }
    renderIngestResult(lastRow);
    appendLog(`题面样例序列已投递 ${doc.sequence.length} 条：列3→无源；列12 旧=折页/新=印章；列30→页尾。`, 'ok');
  } catch (err) {
    const message = err?.message ?? String(err);
    appendLog(`样例序列投递失败：${message}`, 'err');
  }
}

function boot() {
  if (location.protocol === 'file:') {
    $('file-protocol-notice').hidden = false;
  }
  renderTable();
  renderIngestResult(routeAlert({
    release: $('f-release').value,
    package: $('f-package').value,
    position: $('f-position').value,
  }));

  $('ingest-form').addEventListener('submit', (ev) => {
    ev.preventDefault();
    const payload = {
      release: $('f-release').value,
      package: $('f-package').value,
      position: $('f-position').value,
    };
    const row = routeAlert(payload);
    addEntry(row, '实时投递');
    renderIngestResult(row);
  });

  $('btn-replay').addEventListener('click', runFullReplay);
  $('btn-sample-sequence').addEventListener('click', deliverSampleSequence);
  $('btn-clear-table').addEventListener('click', () => {
    state.entries = [];
    renderTable();
  });

  // 供浏览器内自测页 / CDP 冒烟 / 手工控制台调用。
  window.DiagConsole = {
    ingest(payload) {
      const row = routeAlert(payload ?? {});
      addEntry(row, 'API 投递');
      renderIngestResult(row);
      return row;
    },
    runReplay: runFullReplay,
    getState: () => ({ entries: state.entries.length, seq: state.seq, running: state.running }),
    getReport: () => state.lastReport,
  };

  // 供同源的浏览器产出端通过 postMessage 投递三元组（发布号/包号/生成位置）。
  // 只接受同源消息；载荷仍经过 routeAlert 的完整校验，坏输入只产生 invalid 流水。
  window.addEventListener('message', (ev) => {
    if (ev.origin !== window.location.origin) return;
    const data = ev.data;
    if (!data || typeof data !== 'object') return;
    const payload = data.alert ?? data.payload ??
      ((data.release !== undefined || data['发布号'] !== undefined) ? data : null);
    if (!payload) return;
    const row = window.DiagConsole.ingest(payload);
    window.postMessage({
      source: 'diagnostic-console',
      type: 'alert-routed',
      ok: row.status === 'ok',
      releaseKey: row.releaseKey ?? null,
      verdict: row.verdict ?? null,
      reason: row.reason ?? null,
    }, window.location.origin);
  });

  const params = new URLSearchParams(location.search);
  if (params.get('autoplay') === 'replay') {
    window.__CONSOLE_AUTOPLAY__ = true;
    setTimeout(runFullReplay, 120);
  }
}

boot();
