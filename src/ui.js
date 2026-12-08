// 界面渲染层：只负责把状态快照渲染成 DOM 字符串 / 写入容器，不含回放控制。
// 所有数据均为本地合成数据；用户自定义 N 经数字校验后才进入场景。

import { bytesToHex, encodeReading } from './codec.js';
import { buildByteCurves } from './scenario.js';
import { REASON_LABEL } from './tracker.js';

export function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

/** 当前代完整序列表（每个更新点都整体重绘，保证显示的是完整序列）。 */
export function renderCurrentSequence(container, state) {
  const cur = state.current;
  if (!cur) {
    container.innerHTML = `<tr class="empty-row"><td colspan="6">等待第 1 个更新… 装载场景后点击「播放」或「单步」。</td></tr>`;
    return;
  }
  const rows = cur.readings.map((r, i) => {
    const isLast = i === cur.readings.length - 1;
    const hex = bytesToHex(encodeReading({ gen: r.gen, seq: r.seq, tick: r.tick, value: r.value }), ' ');
    return `<tr class="${isLast ? 'row-new' : ''}">
      <td class="num seq-cell">${r.seq}</td>
      <td><span class="gen-badge gen-${r.gen}">G${r.gen}</span></td>
      <td class="num mono">${r.tick}</td>
      <td class="num">${r.value.toFixed(3)}</td>
      <td class="mono hex-cell" title="16 字节固定帧（末 2 字节为 CRC-16）">${esc(hex)}</td>
      <td class="state-ok">连续 ✓</td>
    </tr>`;
  }).join('');
  container.innerHTML = rows;
}

/** 代际档案：每一代一张独立完整序列表，视觉与数据上都隔离。 */
export function renderLineageArchive(container, state) {
  if (!state.lineages.length) {
    container.innerHTML = `<p class="muted">尚无代际档案。</p>`;
    return;
  }
  container.innerHTML = state.lineages.map((lin) => {
    const rows = lin.readings.map((r) => `
      <tr>
        <td class="num">${r.seq}</td>
        <td class="num mono">${r.tick}</td>
        <td class="num">${r.value.toFixed(3)}</td>
      </tr>`).join('');
    const status = lin.gen === state.currentGenId
      ? '<span class="pill pill-current">当前代</span>'
      : '<span class="pill pill-closed">已封存 · 旧一代</span>';
    return `
    <section class="lineage-card ${lin.gen === state.currentGenId ? 'is-current' : 'is-closed'}">
      <header class="lineage-head">
        <span class="gen-badge gen-${lin.gen}">G${lin.gen}</span>
        ${status}
        <span class="lineage-count">${lin.readings.length} 条 · 序号 1–${lin.lastSeq}</span>
      </header>
      <div class="lineage-table-wrap">
        <table class="mini-table">
          <thead><tr><th>代内序号</th><th>tick</th><th>测量值</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </section>`;
  }).join('');
}

/** 更新事件日志（按更新点顺序）。 */
export function renderEventLog(container, entries) {
  if (!entries.length) {
    container.innerHTML = `<li class="muted log-empty">回放尚未开始。每个更新点的帧字节、接受条数与拒绝原因会记录在这里。</li>`;
    return;
  }
  container.innerHTML = entries.map((e) => {
    const reasons = e.reasons.map((r) => `<span class="reason-tag reason-${r}">${esc(REASON_LABEL[r] || r)}</span>`).join('');
    const switchTag = e.switched ? `<span class="switch-tag">代际切换 G${e.from} → G${e.to}</span>` : '';
    const matchTag = (e.matched === true || e.matched === false)
      ? (e.matched
        ? '<span class="match-tag match-ok">预期一致 ✓</span>'
        : '<span class="match-tag match-bad">与预期不符 ✗</span>')
      : '';
    const acceptedText = e.acceptedCount > 0 ? `接受 ${e.acceptedCount} 条` : '未接受读数';
    return `
    <li class="log-entry ${e.reasons.length ? 'log-reject' : 'log-ok'}">
      <div class="log-line">
        <span class="log-index">#${e.n}</span>
        <span class="log-title">${esc(e.title)}</span>
        ${switchTag}${matchTag}
      </div>
      <div class="log-meta">
        <span class="mono">帧 ${e.frameBytes} B</span>
        <span>${acceptedText}</span>
        ${reasons}
      </div>
    </li>`;
  }).join('');
}

/** 拒绝明细列表。 */
export function renderRejectionList(container, rejections) {
  if (!rejections.length) {
    container.innerHTML = `<p class="muted rejection-empty">暂无拒绝记录：到达的帧全部满足“上一序号 +1”的连续规则。</p>`;
    return;
  }
  container.innerHTML = `
    <table class="mini-table rejection-table">
      <thead><tr><th>#</th><th>更新点</th><th>代/序号</th><th>原因</th><th>明细</th></tr></thead>
      <tbody>
        ${rejections.map((r) => `
          <tr>
            <td class="num">${r.id}</td>
            <td class="num">${r.updateIndex ?? '—'}</td>
            <td class="mono">${r.gen == null ? '—' : `G${r.gen} / #${r.seq ?? '?'}`}</td>
            <td><span class="reason-tag reason-${r.reason}">${esc(REASON_LABEL[r.reason] || r.reason)}</span></td>
            <td class="detail-cell">${esc(r.detail || '')}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

/** 不变量核验条。 */
export function renderInvariants(container, checks) {
  container.innerHTML = checks.map((c) => `
    <span class="check-chip ${c.ok ? 'check-ok' : 'check-bad'}">
      <b>${c.ok ? '✓' : '✗'}</b> ${esc(c.label)}
    </span>`).join('');
}

function niceCeil(value) {
  if (value <= 0) return 1;
  const pow = Math.pow(10, Math.floor(Math.log10(value)));
  const norm = value / pow;
  const step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  return step * pow;
}

/** 生成一张纯 SVG 折线图。 */
function lineChartSvg({ width = 720, height = 230, padL = 62, padR = 24, padT = 18, padB = 38, xValues, series, yMax, yFormatter = (v) => String(v), markerX = null, markerLabel = '' }) {
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const n = xValues.length;
  const xMax = Math.max(1, xValues[n - 1]);
  const X = (x) => padL + ((x - xValues[0]) / Math.max(1, xMax - xValues[0])) * plotW;
  const Y = (y) => padT + plotH - (y / yMax) * plotH;

  const gridCount = 4;
  let grid = '';
  for (let i = 0; i <= gridCount; i += 1) {
    const yVal = (yMax / gridCount) * i;
    const y = Y(yVal);
    grid += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${width - padR}" y2="${y.toFixed(1)}" class="chart-grid"/>`;
    grid += `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="chart-axis">${esc(yFormatter(yVal))}</text>`;
  }

  const tickCount = Math.min(8, n);
  let xTicks = '';
  for (let i = 0; i < tickCount; i += 1) {
    const idx = Math.round((i * (n - 1)) / Math.max(1, tickCount - 1));
    const xVal = xValues[idx];
    const x = X(xVal);
    xTicks += `<text x="${x.toFixed(1)}" y="${height - padB + 20}" text-anchor="middle" class="chart-axis">${xVal}</text>`;
  }

  let marker = '';
  if (markerX != null) {
    const mx = X(markerX);
    marker += `<line x1="${mx.toFixed(1)}" y1="${padT}" x2="${mx.toFixed(1)}" y2="${padT + plotH}" class="chart-marker"/>`;
    marker += `<text x="${(mx + 6).toFixed(1)}" y="${padT + 12}" class="chart-marker-label">${esc(markerLabel)}</text>`;
  }

  const paths = series.map((s) => {
    const d = s.values.map((v, i) => `${i === 0 ? 'M' : 'L'}${X(xValues[i]).toFixed(1)},${Y(v).toFixed(1)}`).join(' ');
    const last = s.values[s.values.length - 1];
    const lx = X(xValues[n - 1]);
    const ly = Y(last);
    return `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2.4}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} stroke-linejoin="round" stroke-linecap="round"/>
      <circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.4" fill="${s.color}"/>
      <text x="${(lx - 8).toFixed(1)}" y="${(ly - 8).toFixed(1)}" text-anchor="end" class="chart-end-label" fill="${s.color}">${esc(s.endLabel || yFormatter(last))}</text>`;
  }).join('');

  return `<svg viewBox="0 0 ${width} ${height}" role="img" class="chart-svg" xmlns="http://www.w3.org/2000/svg">
    <title>传输字节对比折线图</title>
    ${grid}${xTicks}${marker}${paths}
    <line x1="${padL}" y1="${padT + plotH}" x2="${width - padR}" y2="${padT + plotH}" class="chart-axis-line"/>
  </svg>`;
}

/** 传输对比双图：累计字节 + 单次更新载荷字节。 */
export function renderByteCharts(container, scenario) {
  const curves = buildByteCurves(scenario);
  const xValues = curves.map((c) => c.update);
  const cumMax = niceCeil(Math.max(...curves.map((c) => c.snapshotBytes)));
  const deltaMax = niceCeil(Math.max(...curves.map((c) => c.snapshotDelta)));
  const markerAt = scenario.renumberAt > 0 && scenario.renumberAt < scenario.updates.length
    ? scenario.renumberAt + 0.5
    : null;

  const cumulativeSvg = lineChartSvg({
    xValues,
    yMax: cumMax,
    yFormatter: (v) => `${Math.round(v)}`,
    markerX: markerAt,
    markerLabel: `第 ${scenario.renumberAt + 1} 次更新换号`,
    series: [
      { name: '增量（正确）', color: '#16a34a', values: curves.map((c) => c.incrementalBytes), endLabel: `${curves[curves.length - 1].incrementalBytes} B` },
      { name: '全序列快照（题面旧做法）', color: '#d97706', values: curves.map((c) => c.snapshotBytes), dash: '7 5', endLabel: `${curves[curves.length - 1].snapshotBytes} B` },
    ],
  });

  const deltaSvg = lineChartSvg({
    height: 200,
    xValues,
    yMax: deltaMax,
    yFormatter: (v) => `${Math.round(v)}B`,
    markerX: markerAt,
    markerLabel: '换号',
    series: [
      { name: '增量单帧', color: '#16a34a', values: curves.map((c) => c.incrementalDelta), endLabel: `${curves[curves.length - 1].incrementalDelta} B/更新` },
      { name: '快照单帧', color: '#d97706', values: curves.map((c) => c.snapshotDelta), dash: '7 5', endLabel: `${curves[curves.length - 1].snapshotDelta} B/更新` },
    ],
  });

  container.innerHTML = `
    <div class="chart-legend">
      <span><i class="legend-line" style="background:#16a34a"></i>增量传输（每个更新只带新读数，正确）</span>
      <span><i class="legend-line legend-dash" style="background:repeating-linear-gradient(90deg,#d97706 0 7px,transparent 7px 12px)"></i>全序列快照（每次重发当前代前缀，题面 4352 来源）</span>
    </div>
    <h4>累计接收字节（随更新点）</h4>
    ${cumulativeSvg}
    <h4>单次更新载荷字节（是否随历史长度放大）</h4>
    ${deltaSvg}`;
}
