/**
 * 主入口页面逻辑：把 js/core.js 的纯内核接到浏览器 DOM。
 *  - 左右两块屏分别是“主窗（发送方）”与“校屏副页（接收方）”的真实状态视图；
 *  - 所有报文都经 WireMeter 按 UTF-8 字节计费、经 Receiver 做版本门控与墓碑合并；
 *  - 可选通过 BroadcastChannel 把同一批帧广播给真实的 secondary.html 标签页；
 *  - 页面加载后自动播放题面样例，也可切换正常汇合 / 重发 / 删除边界。
 */
import {
  ROUND_BUDGET_BYTES,
  MIN_MARKER_COUNT,
  MAX_MARKER_COUNT,
  CANONICAL_N,
  SEED_VERSION,
  createSeedMarkers,
  createV8Frame,
  createV9CatchupFrame,
  createCatchupRequest,
  createDeletionV8Frame,
  createDeletionV9Frame,
  Receiver,
  WireMeter,
  frameByteLength,
  markersEqual,
  diffIdsVsSeed,
  baseMarkerText,
  finalMarkerText,
} from './core.js';
import { runChecks } from '../tests/suite.js';

const CHANNEL_NAME = 'fsync-calibration-round-v1';
const $ = (id) => document.getElementById(id);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const state = {
  n: CANONICAL_N,
  runToken: 0,
  myToken: 0,
  playing: false,
  kind: 'ready',
  seed: null,
  main: null,
  sec: null,
  meter: new WireMeter(),
  ledger: [],
  ledgerSeq: 0,
  staleCount: 0,
  dupCount: 0,
  flashMain: new Set(),
  flashSec: new Set(),
  lastRenderMs: 0,
  toastTimer: null,
  channel: null,
};

try {
  if ('BroadcastChannel' in window) state.channel = new BroadcastChannel(CHANNEL_NAME);
} catch {
  state.channel = null;
}

/* ---------------- 小工具 ---------------- */

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function setStatus(text, mode = 'idle') {
  $('status-text').textContent = text;
  const dot = $('status-dot');
  dot.className = 'status-dot' + (mode === 'running' ? ' running' : mode === 'done' ? ' done' : mode === 'warn' ? ' warn' : '');
}

function setScenarioTag(text) {
  $('scenario-tag').textContent = text;
}

function showToast(message, type = 'ok', duration = 7000) {
  const toast = $('toast');
  toast.textContent = message;
  toast.className = `toast${type === 'warn' ? ' warn' : type === 'error' ? ' error' : ''}`;
  toast.hidden = false;
  if (state.toastTimer) clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { toast.hidden = true; }, duration);
}

function setControlsDisabled(disabled) {
  for (const id of ['btn-play', 'btn-ordered', 'btn-dup', 'btn-delete']) {
    $(id).disabled = disabled;
  }
}

/** 把帧广播给真实的 secondary.html 标签页；delay>0 模拟慢链路延迟。 */
function broadcastFrame(frame, delay = 0) {
  if (!state.channel) return;
  const payload = { type: 'fsync-frame', n: state.n, frame, sentAt: Date.now() };
  const token = state.runToken; // 重置会换 token，使被取消轮次的延迟广播失效
  if (delay > 0) {
    setTimeout(() => {
      if (state.runToken !== token) return;
      try { state.channel.postMessage(payload); } catch { /* 通道关闭时忽略 */ }
    }, delay);
  } else {
    try { state.channel.postMessage(payload); } catch { /* ignore */ }
  }
}

function broadcastReset(n) {
  if (!state.channel) return;
  try { state.channel.postMessage({ type: 'fsync-reset', n }); } catch { /* ignore */ }
}

/* ---------------- 台账 ---------------- */

const PHASE_LABEL = {
  request: '追赶请求',
  'catchup-delta': '追赶净差',
  frame: '版本帧',
  retransmit: '重发帧',
  merge: '主窗合并',
};

function addLedger(entry) {
  const rec = {
    seq: ++state.ledgerSeq,
    time: new Date().toLocaleTimeString('zh-CN', { hour12: false })
      + '.' + String(Date.now() % 1000).padStart(3, '0'),
    phase: entry.phase || 'frame',
    direction: entry.direction || '主窗 → 副页',
    label: entry.label || '',
    body: entry.frame ? JSON.stringify(entry.frame) : (entry.body || ''),
    bytes: entry.frame ? frameByteLength(entry.frame) : (entry.bytes || 0),
    result: entry.result || '',
    resultText: entry.resultText || '',
  };
  state.ledger.unshift(rec);
  renderLedger();
  return rec;
}

function deliveryBadge(result) {
  if (!result) return { cls: 'result-sent', text: '已发送' };
  if (result.outcome === 'applied') {
    return { cls: 'result-applied', text: `已应用 v${result.v}` };
  }
  if (result.outcome === 'stale') {
    return { cls: 'result-stale', text: `旧帧丢弃 v${result.v}（水位 ${result.highV}）` };
  }
  if (result.outcome === 'duplicate') {
    return { cls: 'result-duplicate', text: `重复忽略 v${result.v}` };
  }
  if (result.outcome === 'invalid') {
    return { cls: 'result-invalid', text: `非法帧 ${result.error || ''}` };
  }
  if (result.outcome === 'base-missing') {
    return { cls: 'result-invalid', text: `基线缺失 ${result.error || ''}` };
  }
  return { cls: 'result-queued', text: result.outcome };
}

function addDeliveryLedger(frame, result, targetLabel) {
  const badge = deliveryBadge(result);
  addLedger({
    phase: 'delivery',
    direction: targetLabel || '主窗 → 副页',
    label: `投递到${targetLabel || '校屏副页'}`,
    frame,
    result: badge.cls.replace('result-', ''),
    resultText: badge.text,
  });
  // 用自定义结果渲染：直接改写刚插入的首行结果展示
  const first = state.ledger[0];
  if (first) {
    first.result = badge.cls.replace('result-', '');
    first.resultText = badge.text;
    renderLedger();
  }
  return badge;
}

function renderLedger() {
  const body = $('ledger-body');
  if (state.ledger.length === 0) {
    body.innerHTML = '<tr class="ledger-empty"><td colspan="7">尚无报文——点击上方按钮播放脚本。</td></tr>';
    return;
  }
  body.innerHTML = state.ledger.map((r) => {
    const phaseKey = r.phase === 'delivery' ? 'frame' : r.phase;
    const phasePill = r.phase === 'delivery'
      ? '<span class="phase-pill phase-frame">投递结果</span>'
      : `<span class="phase-pill phase-${phaseKey}">${PHASE_LABEL[r.phase] || r.phase}</span>`;
    const resultCls = r.result ? `result-${r.result}` : 'result-sent';
    const resultText = r.resultText || (r.result ? r.result : '');
    return `<tr>
      <td class="col-seq">${r.seq}</td>
      <td class="col-time">${escapeHtml(r.time)}</td>
      <td class="col-phase">${phasePill}</td>
      <td class="col-label">${escapeHtml(r.label)}<br><span class="muted" style="color:var(--muted);font-size:11px">${escapeHtml(r.direction)}</span></td>
      <td class="json-cell">${r.body ? `<code>${escapeHtml(r.body)}</code>` : '<span style="color:var(--muted)">—</span>'}</td>
      <td class="col-bytes">${r.bytes > 0 ? `${r.bytes} B` : '—'}</td>
      <td class="col-result">${resultText ? `<span class="result-badge ${resultCls}">${escapeHtml(resultText)}</span>` : '—'}</td>
    </tr>`;
  }).join('');
}

/* ---------------- 双表渲染 ---------------- */

function markerRowHtml(m, side, flashIds) {
  const isTomb = m.alive === false;
  const isFinal = !isTomb && m.text === finalMarkerText(m.no) && m.rev === 9;
  const isTemp = !isTomb && /^t\d+$/.test(m.text || '') && m.rev === 8;
  const classes = ['marker-row'];
  if (isFinal) classes.push('row-final-diff');
  if (isTemp) classes.push('row-transient');
  if (isTomb) classes.push('row-tombstone');
  if (flashIds.has(m.no)) classes.push('flash');

  const tags = [];
  if (isTomb) tags.push('<span class="tag tag-tomb">墓碑已清除</span>');
  if (isFinal) tags.push('<span class="tag tag-new">最终新值</span>');
  if (isTemp) tags.push('<span class="tag tag-temp">临时值</span>');
  if (!tags.length) tags.push('<span class="tag tag-base">v7 基线</span>');

  const textCell = isTomb ? '（已清除）' : escapeHtml(m.text);
  return `<tr class="${classes.join(' ')}" data-no="${m.no}">
    <td><span class="no-badge">${m.no}</span></td>
    <td class="cell-text">${textCell}</td>
    <td><span class="rev-pill">rev ${m.rev}</span></td>
    <td>${tags.join('')}</td>
  </tr>`;
}

function renderTables() {
  const t0 = performance.now();
  $('main-rows').innerHTML = state.main.markers
    .map((m) => markerRowHtml(m, 'main', state.flashMain))
    .join('');
  $('sec-rows').innerHTML = state.sec.markers
    .map((m) => markerRowHtml(m, 'sec', state.flashSec))
    .join('');
  state.lastRenderMs = performance.now() - t0;
}

function renderMetrics() {
  const secV = state.sec.highV;
  const mainV = state.main.highV;
  $('sec-version').textContent = secV;
  $('main-version').textContent = mainV;
  $('sec-version-head').textContent = secV;
  $('main-version-head').textContent = mainV;

  const diffIds = diffIdsVsSeed(state.sec.markers, state.seed);
  $('diff-count').textContent = diffIds.length;
  $('diff-ids').textContent = `[${diffIds.join(', ')}]`;

  const catchup = state.meter.catchupBytes;
  const pct = Math.min(100, (catchup / ROUND_BUDGET_BYTES) * 100);
  const bar = $('catchup-bar');
  bar.style.width = `${pct}%`;
  bar.className = 'budget-fill' + (catchup > ROUND_BUDGET_BYTES ? ' over' : catchup >= ROUND_BUDGET_BYTES * 0.9 ? ' warn' : '');
  $('catchup-bytes').textContent = catchup;
  $('budget-card').classList.toggle('over', catchup > ROUND_BUDGET_BYTES);
  $('catchup-detail').textContent = catchup > ROUND_BUDGET_BYTES
    ? `已超上限 ${catchup - ROUND_BUDGET_BYTES} B：这是“重发计费”边界实验，样例路径只发一次（65 B）`
    : `上限 ${ROUND_BUDGET_BYTES} B，余量 ${ROUND_BUDGET_BYTES - catchup} B（请求+净差+重发口径）`;

  $('total-bytes').textContent = state.meter.totalBytes;
  const pb = state.meter.phaseBytes;
  $('phase-breakdown').textContent = [
    pb.request ? `请求 ${pb.request}B` : null,
    pb['catchup-delta'] ? `追赶净差 ${pb['catchup-delta']}B` : null,
    pb.frame ? `版本帧 ${pb.frame}B` : null,
    pb.retransmit ? `重发 ${pb.retransmit}B` : null,
  ].filter(Boolean).join(' · ') || '尚无发送';

  const matched = markersEqual(state.sec.markers, state.main.markers);
  const badge = $('match-badge');
  badge.classList.toggle('pending', !matched);
  badge.innerHTML = matched
    ? '<span class="match-icon">●</span> 两屏一致'
    : '<span class="match-icon">◌</span> 汇合中…';

  $('stale-count').textContent = state.staleCount;
  $('dup-count').textContent = state.dupCount;
  $('perf-line').textContent = `性能采样：N=${state.n} 时双表 ${state.n * 2} 行重渲染 ${state.lastRenderMs.toFixed(2)} ms；内核 500 轮重放约 9 ms（见自检第 15 项 / reports/verify-report.json）。`;
}

function renderAll() {
  renderTables();
  renderMetrics();
}

/* ---------------- 重置与场景脚本 ---------------- */

function resetRound(n) {
  state.runToken += 1; // 使任何在途异步播放失效
  state.playing = false;
  state.kind = 'ready';
  state.n = n;
  $('n-select').value = String(n);
  state.seed = createSeedMarkers(n);
  state.main = new Receiver(state.seed, SEED_VERSION);
  state.sec = new Receiver(state.seed, SEED_VERSION);
  state.meter = new WireMeter();
  state.ledger = [];
  state.ledgerSeq = 0;
  state.staleCount = 0;
  state.dupCount = 0;
  state.flashMain = new Set();
  state.flashSec = new Set();
  renderLedger();
  renderAll();
  setControlsDisabled(false);
  setScenarioTag('就绪 v7');
  broadcastReset(n);
  return state.runToken;
}

/**
 * 题面样例时间线（9 先 8 后）。返回 true 表示完整跑完（未被重置取消）。
 */
async function canonicalTimeline(myToken) {
  const still = () => state.runToken === myToken;
  const v8 = createV8Frame();
  const v9 = createV9CatchupFrame();
  const request = createCatchupRequest(SEED_VERSION);

  await wait(350);
  if (!still()) return false;

  // t0：主窗提交中间帧 v8（3/4/5 临时值），旧帧进入慢链路，延迟投递。
  state.main.apply(v8);
  state.meter.recordSend({ frame: v8, phase: 'frame', label: '主窗提交 v8：3/4/5 临时码 t3/t4/t5；旧帧进入慢链路' });
  addLedger({
    phase: 'frame',
    label: '旧帧 v8 发送 → 慢链路排队（约 2.4s 后投递；题面中它晚于 v9 到达）',
    frame: v8,
    result: 'queued',
    resultText: '排队延迟',
  });
  broadcastFrame(v8, 2400);
  state.flashMain = new Set([3, 4, 5]);
  renderAll();
  setStatus('主窗同一轮把 3/4/5 改了又改回，合并为 v9；慢副页仍停在 v7。', 'running');
  setScenarioTag('样例 · v8 在途');

  await wait(850);
  if (!still()) return false;

  // t1：主窗合并到 v9（净差只剩 0/1/2；3/4/5 净变化为零）。
  state.main.apply(v9);
  state.flashMain = new Set([0, 1, 2, 3, 4, 5]);
  addLedger({
    phase: 'merge',
    label: '主窗合并完成 → 当前版本 9：相对 v7 的净差仅 0、1、2 号；改回的 3/4/5 不进追赶报文',
    body: '合并净差 = expectedFinalMarkers(N) − seed(v7) ⇒ {0:新0,1:新1,2:新2}',
    bytes: 0,
    result: 'sent',
    resultText: '主窗 v9',
  });
  renderAll();
  setScenarioTag('样例 · 主窗 v9');

  await wait(500);
  if (!still()) return false;

  // t2：副页发追赶请求。
  state.meter.recordSend({ frame: request, phase: 'request', label: '副页追赶请求：我持有版本 7' });
  addLedger({
    phase: 'request',
    direction: '校屏副页 → 主窗',
    label: '副页发起追赶，上报高水位 r=7',
    frame: request,
    result: 'sent',
    resultText: '已发送',
  });
  renderMetrics();

  await wait(300);
  if (!still()) return false;

  // t3：主窗回合并净差 v9，立即投递给本页模拟副页；真实副页标签页同步广播。
  state.meter.recordSend({ frame: v9, phase: 'catchup-delta', label: '合并净差追赶报文（仅 0/1/2，UTF-8 JSON）' });
  addLedger({
    phase: 'catchup-delta',
    label: '主窗发送 7→9 合并净差（追赶报文；只含 3 个最终差异）',
    frame: v9,
    result: 'sent',
    resultText: '已发送',
  });
  const resultV9 = state.sec.apply(v9);
  addDeliveryLedger(v9, resultV9, '本页校屏副页');
  broadcastFrame(v9, 0);
  state.flashSec = new Set([0, 1, 2]);
  renderAll();
  setStatus('副页直接收到 v9：版本显示 9，0/1/2 三处取新值；37 枚序号/文字已与主窗一致。等待迟到的旧 v8…', 'running');
  setScenarioTag('样例 · 副页 v9');

  await wait(1500);
  if (!still()) return false;

  // t4：迟到的旧 v8 到达，水位门控丢弃。
  const resultV8Late = state.sec.apply(v8);
  state.staleCount += 1;
  addDeliveryLedger(v8, resultV8Late, '本页校屏副页（迟到）');
  state.flashSec = new Set();
  renderAll();
  setStatus('旧 v8 随后到达：v8 ≤ 高水位 9，判定 stale 并丢弃——画面不倒退，临时标记不复活。', 'done');
  setScenarioTag('样例 · 完成 ✓');
  showToast('题面样例恢复完成：最终显示 v9，0/1/2 取新值；两屏 17–37 枚序号/文字全部一致；追赶轮 65B ≤ 120B（含旧 v8 整轮 117B）。');
  return true;
}

async function playCanonical() {
  const my = resetRound(state.n);
  state.kind = 'canonical';
  state.playing = true;
  setControlsDisabled(true);
  setStatus('播放题面样例：接收者持有 7，主窗合并到 9，旧 8 迟到。', 'running');
  const ok = await canonicalTimeline(my);
  state.playing = false;
  setControlsDisabled(false);
  if (!ok) setStatus('播放已被重置/切换取消。', 'idle');
}

async function playOrdered() {
  const n = Number($('n-select').value);
  const my = resetRound(n);
  state.kind = 'ordered';
  state.playing = true;
  setControlsDisabled(true);
  setStatus('正常链路：按帧交付 v8 → v9，观察 v8 临时值被合并净差覆盖。', 'running');
  setScenarioTag('正常按帧汇合');

  await wait(350);
  if (state.runToken !== my) return finishCancel();

  const v8 = createV8Frame();
  state.main.apply(v8);
  state.meter.recordSend({ frame: v8, phase: 'frame', label: 'v8 按帧发送' });
  addLedger({ phase: 'frame', label: 'v8 帧发送（3/4/5 临时值 t3/t4/t5）', frame: v8, result: 'sent', resultText: '已发送' });
  const r8 = state.sec.apply(v8);
  addDeliveryLedger(v8, r8, '本页校屏副页');
  broadcastFrame(v8);
  state.flashMain = new Set([3, 4, 5]);
  state.flashSec = new Set([3, 4, 5]);
  renderAll();
  setStatus('副页按帧收到 v8：3/4/5 显示临时值；这是正常链路的中间态。', 'running');

  await wait(1200);
  if (state.runToken !== my) return finishCancel();

  const v9 = createV9CatchupFrame();
  state.main.apply(v9);
  state.meter.recordSend({ frame: v9, phase: 'frame', label: 'v9 合并净差按帧发送' });
  addLedger({ phase: 'frame', label: 'v9 合并净差按帧发送（相对 v7 的净差）', frame: v9, result: 'sent', resultText: '已发送' });
  const r9 = state.sec.apply(v9);
  addDeliveryLedger(v9, r9, '本页校屏副页');
  broadcastFrame(v9);
  state.flashMain = new Set([0, 1, 2]);
  state.flashSec = new Set([0, 1, 2]);
  renderAll();
  setStatus('v9 到达：按基线重建并套用净差，v8 的临时值被清除，终态与题面样例完全相同。', 'done');
  setScenarioTag('正常汇合 · 完成 ✓');
  showToast('正常按帧汇合通过：7→8→9 后两屏同样收敛到 v9，仅 0/1/2 三处差异。');
  state.playing = false;
  setControlsDisabled(false);

  function finishCancel() {
    state.playing = false;
    setControlsDisabled(false);
    setStatus('播放已被重置/切换取消。', 'idle');
  }
}

async function playDuplicate() {
  const my = resetRound(state.n);
  state.kind = 'duplicate';
  state.playing = true;
  setControlsDisabled(true);
  setStatus('边界实验：先跑完题面样例，再故意重发一次相同版本 v9（重送同样计费）。', 'warn');
  setScenarioTag('边界 · 重发计费');
  const ok = await canonicalTimeline(my);
  if (!ok) { state.playing = false; setControlsDisabled(false); return; }

  await wait(500);
  const v9 = createV9CatchupFrame();
  const rec = state.meter.recordSend({ frame: v9, phase: 'retransmit', label: '边界：相同 v9 重发，正文再次计费' });
  addLedger({
    phase: 'retransmit',
    label: `重发相同版本 v9（${rec.bytes} B，按约定累积计费）`,
    frame: v9,
    result: 'sent',
    resultText: '重发已计费',
  });
  const dup = state.sec.apply(v9);
  state.dupCount += 1;
  addDeliveryLedger(v9, dup, '本页校屏副页（重发）');
  broadcastFrame(v9);
  renderAll();
  setStatus(`重发的 v9 被幂等判为 duplicate 并忽略，画面不变；追赶口径累计 ${state.meter.catchupBytes} B（样例只发一次时为 65 B）。`, 'warn');
  setScenarioTag('边界 · 重发已计费');
  showToast(`重发计费验证：第二次 v9 再计 ${rec.bytes} B，追赶口径变为 ${state.meter.catchupBytes} B（>120 仅出现在这个故意重发的边界实验；样例路径不重发，为 65 B）；接收方状态不变。`, 'warn', 10000);
  state.playing = false;
  setControlsDisabled(false);
}

async function playDelete() {
  const n = Number($('n-select').value);
  const my = resetRound(n);
  state.kind = 'delete';
  state.playing = true;
  setControlsDisabled(true);
  setStatus('边界场景：v9 净差含 10 号删除墓碑，带旧文字的 v8 迟到——验证标记不复活。', 'running');
  setScenarioTag('边界 · 删除防复活');

  await wait(350);
  if (state.runToken !== my) { state.playing = false; setControlsDisabled(false); return; }

  const v8d = createDeletionV8Frame();
  const v9d = createDeletionV9Frame();

  state.meter.recordSend({ frame: v8d, phase: 'frame', label: '旧 v8：10 号仍存活，文字 旧10' });
  addLedger({ phase: 'frame', label: '旧 v8 发送（10 号旧存活记录）→ 延迟排队', frame: v8d, result: 'queued', resultText: '排队延迟' });
  broadcastFrame(v8d, 2200);

  // 主窗先合并出含墓碑的 v9。
  state.main.apply(v9d);
  addLedger({
    phase: 'merge',
    label: '主窗合并到 v9：10 号清除（墓碑 null），0/1/2 取新值',
    body: 'u = [[0,9,"新0"],[1,9,"新1"],[2,9,"新2"],[10,9,null]]',
    bytes: 0,
    result: 'sent',
    resultText: '主窗 v9',
  });
  state.flashMain = new Set([0, 1, 2, 10]);
  renderAll();

  await wait(750);
  if (state.runToken !== my) { state.playing = false; setControlsDisabled(false); return; }

  state.meter.recordSend({ frame: v9d, phase: 'catchup-delta', label: '删除边界追赶净差 v9（含墓碑）' });
  addLedger({ phase: 'catchup-delta', label: '发送含 10 号墓碑的 v9 净差', frame: v9d, result: 'sent', resultText: '已发送' });
  const r9 = state.sec.apply(v9d);
  addDeliveryLedger(v9d, r9, '本页校屏副页');
  broadcastFrame(v9d);
  state.flashSec = new Set([0, 1, 2, 10]);
  renderAll();
  setStatus('副页应用 v9：10 号显示“墓碑已清除”；等待旧 v8…', 'running');

  await wait(1400);
  if (state.runToken !== my) { state.playing = false; setControlsDisabled(false); return; }

  const r8 = state.sec.apply(v8d);
  state.staleCount += 1;
  addDeliveryLedger(v8d, r8, '本页校屏副页（迟到）');
  state.flashSec = new Set();
  renderAll();
  const m10 = state.sec.get(10);
  const safe = m10 && m10.alive === false && m10.text !== '旧10';
  setStatus(safe
    ? '旧 v8 迟到被丢弃：10 号保持墓碑清除，旧文字“旧10”未复活。'
    : '警告：删除防护未通过，请查看自检！', safe ? 'done' : 'error');
  setScenarioTag(safe ? '删除边界 · 通过 ✓' : '删除边界 · 失败 ✗');
  showToast(safe ? '删除防复活边界通过：v9 墓碑先到、旧 v8 后到，10 号始终清除。' : '删除防复活失败！', safe ? 'ok' : 'error', 9000);
  state.playing = false;
  setControlsDisabled(false);
}

/* ---------------- 页面内自检 ---------------- */

function renderSelfCheck(result) {
  const summary = $('selfcheck-summary');
  summary.innerHTML = `<span class="check-badge ${result.ok ? 'ok' : 'bad'}">${result.passed}/${result.total} 通过${result.ok ? ' · 全绿' : ' · 有失败'}</span>`;
  $('selfcheck-list').innerHTML = result.results.map((r) => `
    <li class="${r.ok ? 'ok' : 'bad'}">
      <span class="mark">${r.ok ? '✓' : '✗'}</span>
      <span class="sc-name">${escapeHtml(r.name)}</span>
      <span class="sc-detail" title="${escapeHtml(r.detail)}">${escapeHtml(r.detail)}</span>
    </li>`).join('');
}

function runPageSelfCheck() {
  try {
    const result = runChecks();
    renderSelfCheck(result);
    document.documentElement.dataset.selfcheck = result.ok ? 'pass' : 'fail';
    window.__FSYNC_SELFCHECK__ = result;
    return result;
  } catch (err) {
    $('selfcheck-summary').innerHTML = '<span class="check-badge bad">自检执行异常</span>';
    $('selfcheck-list').innerHTML = `<li class="bad"><span class="mark">✗</span><span class="sc-name">runChecks 抛出异常</span><span class="sc-detail">${escapeHtml(err && err.message ? err.message : String(err))}</span></li>`;
    document.documentElement.dataset.selfcheck = 'error';
    return null;
  }
}

/* ---------------- 初始化与事件绑定 ---------------- */

function initNSelect() {
  const select = $('n-select');
  for (let n = MIN_MARKER_COUNT; n <= MAX_MARKER_COUNT; n += 1) {
    const opt = document.createElement('option');
    opt.value = String(n);
    opt.textContent = `${n} 枚`;
    if (n === CANONICAL_N) opt.selected = true;
    select.appendChild(opt);
  }
  select.addEventListener('change', () => {
    const n = Number(select.value);
    resetRound(n);
    setStatus(`已切换为 ${n} 枚合成标记并重置到 v7；题面脚本的最终差异恒为 0/1/2 三处。`, 'idle');
    setScenarioTag(`就绪 N=${n}`);
  });
}

function bindEvents() {
  $('btn-play').addEventListener('click', () => { playCanonical(); });
  $('btn-ordered').addEventListener('click', () => { playOrdered(); });
  $('btn-dup').addEventListener('click', () => { playDuplicate(); });
  $('btn-delete').addEventListener('click', () => { playDelete(); });
  $('btn-reset').addEventListener('click', () => {
    const n = Number($('n-select').value);
    resetRound(n);
    setStatus('已重置：主窗与校屏副页均回到版本 7，字节台账清空。', 'idle');
    setScenarioTag('就绪 v7');
    $('toast').hidden = true;
  });
  $('btn-secondary').addEventListener('click', () => {
    window.open('./secondary.html', 'fsync-secondary', 'width=1120,height=840');
  });
  $('btn-rerun-checks').addEventListener('click', () => {
    const btn = $('btn-rerun-checks');
    btn.disabled = true;
    btn.textContent = '运行中…';
    setTimeout(() => {
      runPageSelfCheck();
      btn.disabled = false;
      btn.textContent = '重新运行自检';
    }, 30);
  });
}

function init() {
  initNSelect();
  bindEvents();
  resetRound(CANONICAL_N);
  runPageSelfCheck();
  // 供无头浏览器/核验脚本读取的句柄（不依赖任何外部服务）。
  window.__FSYNC_APP__ = {
    state,
    playCanonical,
    playOrdered,
    playDuplicate,
    playDelete,
    resetRound,
    runChecks,
  };
  const params = new URLSearchParams(location.search);
  if (params.get('autoplay') !== '0') {
    setTimeout(() => { playCanonical(); }, 700);
  }
}

init();
