/**
 * 真实第二标签页（secondary.html）逻辑：
 * 通过同源 BroadcastChannel 接收主入口广播的 fsync/1 帧，
 * 使用与主页面、Node 测试完全相同的 Receiver 内核渲染。
 * 仅用于本地 localhost 双窗口演示；不访问网络。
 */
import {
  SEED_VERSION,
  CANONICAL_N,
  createSeedMarkers,
  Receiver,
  frameByteLength,
  diffIdsVsSeed,
  finalMarkerText,
} from './core.js';

const CHANNEL_NAME = 'fsync-calibration-round-v1';
const $ = (id) => document.getElementById(id);

const ui = {
  n: CANONICAL_N,
  seed: createSeedMarkers(CANONICAL_N),
  receiver: null,
  receivedBytes: 0,
  stale: 0,
  log: [],
  channel: null,
};
ui.receiver = new Receiver(ui.seed, SEED_VERSION);

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function rowHtml(m) {
  const isTomb = m.alive === false;
  const isFinal = !isTomb && m.text === finalMarkerText(m.no) && m.rev === 9;
  const isTemp = !isTomb && /^t\d+$/.test(m.text || '') && m.rev === 8;
  const cls = ['marker-row'];
  if (isFinal) cls.push('row-final-diff');
  if (isTemp) cls.push('row-transient');
  if (isTomb) cls.push('row-tombstone');
  const tag = isTomb
    ? '<span class="tag tag-tomb">墓碑已清除</span>'
    : isFinal ? '<span class="tag tag-new">最终新值</span>'
      : isTemp ? '<span class="tag tag-temp">临时值</span>'
        : '<span class="tag tag-base">v7 基线</span>';
  return `<tr class="${cls.join(' ')}">
    <td><span class="no-badge">${m.no}</span></td>
    <td class="cell-text">${isTomb ? '（已清除）' : escapeHtml(m.text)}</td>
    <td><span class="rev-pill">rev ${m.rev}</span></td>
    <td>${tag}</td>
  </tr>`;
}

function render() {
  $('s-rows').innerHTML = ui.receiver.markers.map(rowHtml).join('');
  $('s-version').textContent = ui.receiver.highV;
  const diffs = diffIdsVsSeed(ui.receiver.markers, ui.seed);
  $('s-diff').textContent = diffs.length;
  $('s-diff-ids').textContent = `[${diffs.join(', ')}]`;
  $('s-bytes').textContent = ui.receivedBytes;
  $('s-stale').textContent = ui.stale;
  $('s-note').textContent = `N=${ui.n} · 高水位 v${ui.receiver.highV}`;
  $('s-match').textContent = ui.receiver.highV === 9
    ? (diffs.length === 3 ? '已收敛到题面 v9：0/1/2 三处差异' : `当前差异 ${diffs.length} 处`)
    : '状态：v7 基线 / 等待追赶';
}

function renderLog() {
  const body = $('s-log');
  if (ui.log.length === 0) {
    body.innerHTML = '<tr class="ledger-empty"><td colspan="4">等待报文…</td></tr>';
    return;
  }
  body.innerHTML = ui.log.map((r) => `<tr>
    <td class="col-time">${escapeHtml(r.time)}</td>
    <td class="json-cell"><code>${escapeHtml(r.body)}</code></td>
    <td class="col-bytes">${r.bytes} B</td>
    <td class="col-result"><span class="result-badge result-${r.resultCls}">${escapeHtml(r.resultText)}</span></td>
  </tr>`).join('');
}

function logFrame(frame, result, bytes) {
  const time = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    + '.' + String(Date.now() % 1000).padStart(3, '0');
  let resultCls = 'sent';
  let resultText = '已接收';
  if (result.outcome === 'applied') { resultCls = 'applied'; resultText = `已应用 v${result.v}`; }
  else if (result.outcome === 'stale') { resultCls = 'stale'; resultText = `旧帧丢弃 v${result.v}（水位 ${result.highV}）`; ui.stale += 1; }
  else if (result.outcome === 'duplicate') { resultCls = 'duplicate'; resultText = `重复忽略 v${result.v}`; }
  else if (!result.ok) { resultCls = 'invalid'; resultText = `拒绝：${result.error || result.outcome}`; }
  ui.log.unshift({ time, body: JSON.stringify(frame), bytes, resultCls, resultText });
  if (ui.log.length > 30) ui.log.pop();
  renderLog();
}

function handleReset(n) {
  ui.n = Number.isInteger(n) && n >= 17 && n <= 37 ? n : CANONICAL_N;
  ui.seed = createSeedMarkers(ui.n);
  ui.receiver = new Receiver(ui.seed, SEED_VERSION);
  ui.receivedBytes = 0;
  ui.stale = 0;
  ui.log = [];
  $('sec-title').textContent = `校屏副页 · 已重置到 v7（N=${ui.n}）`;
  $('sec-status').textContent = '已收到主页重置广播，等待题面帧（v9 先到、旧 v8 迟到）。';
  renderLog();
  render();
}

function handleFrame(msg) {
  const { frame, n } = msg || {};
  if (!frame || typeof frame !== 'object') return;
  if (Number.isInteger(n) && n !== ui.n) handleReset(n);
  const bytes = frameByteLength(frame);
  ui.receivedBytes += bytes; // 到达即计费（与主页 Meter 同口径）
  const result = ui.receiver.apply(frame);
  logFrame(frame, result, bytes);
  render();
  if (ui.receiver.highV === 9 && result.outcome === 'applied') {
    const diffs = diffIdsVsSeed(ui.receiver.markers, ui.seed);
    if (JSON.stringify(diffs) === '[0,1,2]') {
      $('sec-title').textContent = '校屏副页 · 已恢复到 v9 ✓';
      $('sec-status').textContent = '最终显示 9，0/1/2 取新值；等待可能迟到的旧 v8（会被门控丢弃）。';
    } else {
      $('sec-title').textContent = `校屏副页 · v9（差异 ${diffs.length} 处）`;
      $('sec-status').textContent = `v9 已应用，差异序号 [${diffs.join(', ')}]。`;
    }
  }
  if (result.outcome === 'stale' && frame.v === 8) {
    $('sec-status').textContent = '旧 v8 迟到：已被高水位 9 门控丢弃，画面保持 v9，无标记复活。';
  }
}

function init() {
  render();
  renderLog();
  if (!('BroadcastChannel' in window)) {
    $('sec-status').textContent = '当前浏览器不支持 BroadcastChannel；请使用主页面内的双屏演练（同一内核）。';
    return;
  }
  ui.channel = new BroadcastChannel(CHANNEL_NAME);
  ui.channel.addEventListener('message', (ev) => {
    const msg = ev.data || {};
    if (msg.type === 'fsync-reset') handleReset(msg.n);
    else if (msg.type === 'fsync-frame') handleFrame(msg);
  });
  // 通知主页“真实副页已打开”（主页无需应答；仅作调试句柄）。
  try { ui.channel.postMessage({ type: 'fsync-secondary-hello', n: ui.n }); } catch { /* ignore */ }
  window.__FSYNC_SECONDARY__ = ui;
}

init();
