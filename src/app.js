// src/app.js —— 浏览器工作台交互层。
// 协议与场景编排全部来自 src/protocol.js 与 src/sim.js（与 Node 测试同一份代码），
// 本文件只负责 DOM 渲染、动画步进与用户交互。
import {
  CHUNK_SIZE,
  INCIDENT_EXTRA_BYTES,
  TWO_VERSIONS_BUDGET_BYTES,
  PreviewReceiver,
  encodeFrame,
  splitIntoSegments,
} from './protocol.js';
import { SAMPLE_OPTIONS, SAMPLE_A_TEXT, SAMPLE_B_TEXT } from './samples.js';
import {
  TransferDriver,
  summarizeDriver,
  runCheckpointCounterpart,
  runTwoVersionAcceptance,
  buildReplay45Trace,
  verifyHeadlineScenarios,
  verifyReplay45,
  runIncidentReplay,
} from './sim.js';

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const fmtB = (n) => `${Number(n).toLocaleString('zh-CN')} B`;
const pad2 = (n) => String(n).padStart(2, '0');
const lastEvent = (driver) => driver.events[driver.events.length - 1] ?? null;

// 每个 step() 可能连续产生 ACK + interrupted/complete 两个事件，
// 因此按游标把新事件全部应用到 DOM，避免断点/完成帧的 ACK 被漏掉。
function drainEvents(driver, receiver, fromIndex) {
  let index = fromIndex;
  while (index < driver.events.length) {
    applyDriverEvent(driver.events[index], driver, receiver);
    index += 1;
  }
  return index;
}

const ui = {
  sampleSelect: $('sample-select'),
  draftText: $('draft-text'),
  breakAfter: $('break-after'),
  speedSelect: $('speed-select'),
  btnSend: $('btn-send'),
  btnResume: $('btn-resume'),
  btnIncident: $('btn-incident'),
  btnTwo: $('btn-two'),
  btnReplay45: $('btn-replay45'),
  btnPerf: $('btn-perf'),
  btnClearLog: $('btn-clear-log'),
  budgetCard: $('budget-card'),
  budgetBody: $('budget-body'),
  perfCard: $('perf-card'),
  perfBody: $('perf-body'),
  mOriginal: $('m-original'),
  mSegments: $('m-segments'),
  mWire: $('m-wire'),
  mUnique: $('m-unique'),
  mDup: $('m-dup'),
  mExtra: $('m-extra'),
  gridVersion: $('grid-version'),
  segmentGrid: $('segment-grid'),
  breakBanner: $('break-banner'),
  eventLog: $('event-log'),
  versionTabs: $('version-tabs'),
  previewStatus: $('preview-status'),
  previewMeta: $('preview-meta'),
  previewText: $('preview-text'),
  isolationCheck: $('isolation-check'),
};

const GRID_CAP = 600;
const state = {
  runToken: 0,
  demoSeq: 0,
  driver: null,
  receiver: null,
  cells: new Map(),
  previewVersions: new Map(),
};

/* ---------------- 日志 / 横幅 / 指标 ---------------- */

function log(message, kind = 'info') {
  const line = document.createElement('div');
  line.className = `log-line ${kind}`;
  const now = new Date();
  const time = `${pad2(now.getHours())}:${pad2(now.getMinutes())}:${pad2(now.getSeconds())}`;
  const timeSpan = document.createElement('span');
  timeSpan.className = 'log-time';
  timeSpan.textContent = time;
  const msgSpan = document.createElement('span');
  msgSpan.textContent = message;
  line.append(timeSpan, msgSpan);
  ui.eventLog.appendChild(line);
  while (ui.eventLog.children.length > 500) ui.eventLog.removeChild(ui.eventLog.firstChild);
  ui.eventLog.scrollTop = ui.eventLog.scrollHeight;
}

function showBanner(text, kind) {
  ui.breakBanner.hidden = false;
  ui.breakBanner.className = `break-banner ${kind}`;
  ui.breakBanner.textContent = text;
}
function hideBanner() {
  ui.breakBanner.hidden = true;
  ui.breakBanner.textContent = '';
  ui.breakBanner.className = 'break-banner';
}

function setMetrics(m) {
  ui.mOriginal.textContent = m.original;
  ui.mSegments.textContent = m.segments;
  ui.mWire.textContent = m.wire;
  ui.mUnique.textContent = m.unique;
  ui.mDup.textContent = m.dup;
  ui.mExtra.textContent = m.extra;
  ui.mExtra.className = `metric-value ${m.extraKind ?? ''}`;
}

function metricsFromDriver(driver, receiver) {
  const version = receiver.versions.get(driver.versionId);
  const unique = receiver.uniqueBodyBytes(driver.versionId);
  const duplicates = version?.duplicates ?? 0;
  const rejected = version?.rejected ?? 0;
  const extra = driver.wireBodyBytes - driver.plan.totalBytes;
  return {
    original: fmtB(driver.plan.totalBytes),
    segments: String(driver.plan.segmentCount),
    wire: `${fmtB(driver.wireBodyBytes)} · ${driver.framesSent} 帧`,
    unique: fmtB(unique),
    dup: `${duplicates} / ${rejected}`,
    extra: extra > 0 ? `+${fmtB(extra)}` : '+0 B',
    extraKind: extra > 0 ? 'extra-bad' : 'extra-good',
  };
}

function renderChecks(items) {
  ui.isolationCheck.innerHTML = '';
  for (const item of items) {
    const row = document.createElement('div');
    row.className = `check-item ${item.pass ? 'pass' : 'fail'}`;
    const icon = document.createElement('span');
    icon.className = 'icon';
    icon.textContent = item.pass ? '✓' : '✕';
    const text = document.createElement('span');
    text.textContent = item.text;
    row.append(icon, text);
    ui.isolationCheck.appendChild(row);
  }
}

/* ---------------- 段位图 / 预览端 ---------------- */

function renderGrid(plan, versionId) {
  state.cells.clear();
  ui.segmentGrid.innerHTML = '';
  ui.gridVersion.textContent = versionId;
  const shown = Math.min(plan.segmentCount, GRID_CAP);
  const frag = document.createDocumentFragment();
  for (let i = 0; i < shown; i += 1) {
    const cell = document.createElement('div');
    cell.className = 'seg-cell pending';
    cell.dataset.i = String(i);
    cell.title = `段 #${i} · ${plan.segments[i].length} 字节`;
    const index = document.createElement('span');
    index.className = 'seg-index';
    index.textContent = `#${pad2(i)}`;
    const len = document.createElement('span');
    len.className = 'seg-len';
    len.textContent = `${plan.segments[i].length}B`;
    cell.append(index, len);
    frag.appendChild(cell);
    state.cells.set(i, cell);
  }
  ui.segmentGrid.appendChild(frag);
  if (plan.segmentCount > GRID_CAP) {
    const note = document.createElement('div');
    note.className = 'grid-note';
    note.textContent = `共 ${plan.segmentCount} 段，图中仅渲染前 ${GRID_CAP} 个；统计与拼回覆盖全部段。`;
    ui.segmentGrid.appendChild(note);
  }
}

function setCell(index, stateName) {
  const cell = state.cells.get(index);
  if (!cell) return;
  cell.classList.remove('pending', 'state-sent', 'state-ack', 'state-dup', 'state-nak', 'flash');
  const cls = {
    pending: 'pending',
    sent: 'state-sent',
    ack: 'state-ack',
    dup: 'state-dup',
    nak: 'state-nak',
  }[stateName] ?? 'pending';
  cell.classList.add(cls);
  void cell.offsetWidth; // 重启动画
  cell.classList.add('flash');
}

function setPreviewIdle(message) {
  ui.previewStatus.textContent = '等待发送';
  ui.previewStatus.className = 'status-pill idle';
  ui.previewMeta.textContent = '';
  ui.previewText.textContent = message ?? '拼回的草稿正文将显示在这里。\n请选择样本并点击「发送并在中断点断开」。';
}

function showPreview(versionId, receiverArg) {
  const record = state.previewVersions.get(versionId);
  const receiver = record?.receiver ?? receiverArg ?? state.receiver;
  if (!receiver) return;
  const version = receiver.versions.get(versionId);
  if (receiver.isComplete(versionId)) {
    ui.previewText.textContent = receiver.assembleText(versionId);
    ui.previewStatus.textContent = '已拼回 · 完整';
    ui.previewStatus.className = 'status-pill done';
    ui.previewMeta.textContent = `${versionId} · ${fmtB(receiver.uniqueBodyBytes(versionId))} · ${version?.chunks.size ?? 0}/${version?.total ?? '?'} 段`;
  } else {
    const count = receiver.receivedCount(versionId);
    const total = version?.total ?? '?';
    ui.previewStatus.textContent = '接收中';
    ui.previewStatus.className = 'status-pill running';
    ui.previewMeta.textContent = `${versionId} · ${count}/${total} 段`;
    ui.previewText.textContent = `（${versionId} 尚未拼回：已接收 ${count}/${total} 段，等待缺失段）`;
  }
}

function clearVersionTabs() {
  ui.versionTabs.innerHTML = '';
  state.previewVersions.clear();
}

function addVersionTab(versionId, label, receiver) {
  state.previewVersions.set(versionId, { label, receiver });
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'version-tab';
  button.dataset.v = versionId;
  button.textContent = label;
  button.addEventListener('click', () => activateTab(versionId));
  ui.versionTabs.appendChild(button);
  activateTab(versionId);
}

function activateTab(versionId) {
  for (const tab of ui.versionTabs.children) {
    tab.classList.toggle('active', tab.dataset.v === versionId);
  }
  showPreview(versionId);
}

/* ---------------- 事件 → UI ---------------- */

function applyDriverEvent(ev, driver, receiver) {
  if (!ev) return;
  switch (ev.type) {
    case 'leg-start':
      log(
        `链路建立：第 ${ev.leg} 次连接 · ${ev.mode === 'checkpoint' ? '检查点同步（正式策略）' : '朴素整版重开（缺陷对照）'} · 起点 #${ev.cursor}`,
        'ctrl',
      );
      if (ev.mode === 'checkpoint' && ev.leg > 1 && ev.checkpoint) {
        log(
          `恢复同步：接收端已有 ${ev.checkpoint.received.length} 段，缺失 ${ev.checkpoint.missing.length} 段 → 从 #${ev.cursor} 续传`,
          'info',
        );
      }
      break;
    case 'ack':
      setCell(ev.index, ev.duplicate ? 'dup' : 'ack');
      log(
        `ACK #${pad2(ev.index)} · ${ev.frameLen} B${ev.duplicate ? ' · 重复帧去重' : ''}（累计确认事件 ${ev.ackEvents}）`,
        ev.duplicate ? 'warn' : 'ok',
      );
      setMetrics(metricsFromDriver(driver, receiver));
      break;
    case 'nak':
      setCell(ev.index, 'nak');
      log(`NAK #${pad2(ev.index)} · ${ev.reason}：游标不前进，重发同序段`, 'err');
      setMetrics(metricsFromDriver(driver, receiver));
      break;
    case 'interrupted':
      setMetrics(metricsFromDriver(driver, receiver));
      showBanner(
        `连接中断：接收端已确认 ${ev.afterAckEvents} 次（最后入库 #${ev.lastConfirmedIndex}，共 ${ev.receivedCount} 段）。检查点已保存。`,
        'broken',
      );
      log(
        `⚠ 连接中断：第 ${ev.afterAckEvents} 次确认后断开；接收端已存 ${ev.receivedCount} 段；下一缺失段 ${ev.nextMissing.slice(0, 6).map(pad2).join(', ')}`,
        'err',
      );
      ui.previewStatus.textContent = '连接中断 · 等待恢复';
      ui.previewStatus.className = 'status-pill broken';
      break;
    case 'complete':
      setMetrics(metricsFromDriver(driver, receiver));
      log(`传输完成：共上线 ${ev.framesSent} 帧 / ${fmtB(ev.wireBodyBytes)}`, 'ok');
      break;
    default:
      break;
  }
}

function beginScenario() {
  state.runToken += 1;
  ui.btnResume.disabled = true;
  state.driver = null;
  hideBanner();
  ui.isolationCheck.innerHTML = '';
  ui.budgetCard.hidden = true;
  ui.perfCard.hidden = true;
  return state.runToken;
}

async function animateDriverAuto(driver, receiver, { token, speed, breakPause = 700 }) {
  driver.start();
  let eventCursor = drainEvents(driver, receiver, 0);
  while (driver.phase !== 'done') {
    while (driver.phase === 'running') {
      driver.step();
      eventCursor = drainEvents(driver, receiver, eventCursor);
      await sleep(speed);
      if (token !== state.runToken) return false;
      if (driver.phase === 'broken' || driver.phase === 'done') break;
    }
    if (driver.phase === 'broken') {
      showBanner(`链路中断（第 ${driver.link.ackEvents} 次确认后），按场景脚本自动重建并同步检查点…`, 'resume');
      await sleep(breakPause);
      if (token !== state.runToken) return false;
      driver.reconnect();
      eventCursor = drainEvents(driver, receiver, eventCursor);
      hideBanner();
    }
  }
  return true;
}

/* ---------------- 场景 1：单版本交互发送 + 手动恢复 ---------------- */

async function runInteractiveSend() {
  const token = (state.runToken += 1);
  ui.btnResume.disabled = true;
  hideBanner();
  clearVersionTabs();
  ui.isolationCheck.innerHTML = '';
  ui.budgetCard.hidden = true;
  ui.perfCard.hidden = true;

  const text = ui.draftText.value;
  const breakN = Math.max(0, Number.parseInt(ui.breakAfter.value, 10) || 0);
  const plan = splitIntoSegments(text, CHUNK_SIZE);
  const speed = Number(ui.speedSelect.value);

  if (plan.segmentCount === 0) {
    const receiver = new PreviewReceiver();
    receiver.beginVersion('empty-draft', 0);
    state.receiver = receiver;
    state.driver = null;
    renderGrid(plan, 'empty-draft');
    setMetrics({ original: '0 B', segments: '0', wire: '0 B · 0 帧', unique: '0 B', dup: '0 / 0', extra: '+0 B', extraKind: 'extra-good' });
    ui.previewText.textContent = '';
    ui.previewStatus.textContent = '空草稿 · 完整';
    ui.previewStatus.className = 'status-pill done';
    ui.previewMeta.textContent = 'empty-draft · 0 B · 0/0 段';
    renderChecks([{ pass: true, text: '空草稿边界：0 段即完整，拼回为空字符串。' }]);
    log('空草稿：0 个分段，预览端立即处于完整态。', 'warn');
    return;
  }

  state.demoSeq += 1;
  const versionId = `draft-demo-${state.demoSeq}`;
  const receiver = new PreviewReceiver();
  state.receiver = receiver;
  state.driver = null;
  const breaks = breakN > 0 && breakN < plan.segmentCount ? [breakN] : [];
  if (breakN >= plan.segmentCount) {
    log(`中断点 ${breakN} ≥ 段数 ${plan.segmentCount}：本次不触发中断。`, 'warn');
  }

  const driver = new TransferDriver({ receiver, versionId, text, strategy: 'checkpoint', breaks });
  state.driver = driver;
  driver.start();
  renderGrid(driver.plan, versionId);
  setMetrics(metricsFromDriver(driver, receiver));
  setPreviewIdle('正在分段发送，拼回结果将在完成后显示…');
  log(
    `开始发送 ${versionId}：${plan.segmentCount} 段，原文 ${fmtB(plan.totalBytes)}；` +
      (breaks.length ? `接收端确认 ${breakN} 段后中断。` : '本次无中断。'),
    'ctrl',
  );

  let eventCursor = drainEvents(driver, receiver, 0); // 应用 initial leg-start
  state.eventCursor = eventCursor;
  ui.btnSend.disabled = true;
  try {
    while (driver.phase === 'running') {
      driver.step();
      eventCursor = drainEvents(driver, receiver, eventCursor);
      state.eventCursor = eventCursor;
      await sleep(speed);
      if (token !== state.runToken) return;
      if (driver.phase === 'broken') {
        ui.btnResume.disabled = false;
        return; // 等待用户点击「恢复」
      }
      if (driver.phase === 'done') break;
    }
    finishInteractive(driver, receiver);
  } catch (error) {
    log(`发送异常：${error.message}`, 'err');
    console.error(error);
  } finally {
    ui.btnSend.disabled = false;
  }
}

function finishInteractive(driver, receiver) {
  ui.btnResume.disabled = true;
  hideBanner();
  const ok = receiver.isComplete(driver.versionId) && receiver.assembleText(driver.versionId) === driver.plan.text;
  showPreview(driver.versionId, receiver);
  renderChecks([
    { pass: ok, text: `逐段拼回校验：${ok ? '与原文逐字符一致 ✓' : '不一致 ✕'}（${driver.plan.segmentCount} 段 / ${fmtB(driver.plan.totalBytes)}）` },
    {
      pass: driver.wireBodyBytes === driver.plan.totalBytes,
      text: `线路零冗余：上线 ${driver.framesSent} 帧 / ${fmtB(driver.wireBodyBytes)} = 原文 ${fmtB(driver.plan.totalBytes)}`,
    },
  ]);
  log(ok ? `✓ 拼回成功，${driver.plan.segmentCount} 段全部还原。` : '✗ 拼回结果与原文不一致！', ok ? 'ok' : 'err');
}

async function onResume() {
  const driver = state.driver;
  if (!driver || driver.phase !== 'broken') return;
  const token = state.runToken;
  const receiver = state.receiver;
  const speed = Number(ui.speedSelect.value);
  ui.btnResume.disabled = true;
  hideBanner();
  driver.reconnect();
  let eventCursor = drainEvents(driver, receiver, state.eventCursor ?? driver.events.length);
  state.eventCursor = eventCursor;
  ui.btnSend.disabled = true;
  try {
    while (driver.phase === 'running') {
      driver.step();
      eventCursor = drainEvents(driver, receiver, eventCursor);
      state.eventCursor = eventCursor;
      await sleep(speed);
      if (token !== state.runToken) return;
      if (driver.phase === 'broken') {
        ui.btnResume.disabled = false;
        return;
      }
      if (driver.phase === 'done') break;
    }
    finishInteractive(driver, receiver);
  } catch (error) {
    log(`恢复异常：${error.message}`, 'err');
    console.error(error);
  } finally {
    ui.btnSend.disabled = false;
  }
}

/* ---------------- 场景 2：1824 事故线路对照 ---------------- */

function incidentBudgetHtml(summary, counterpart) {
  const match = summary.extraWireBytes === INCIDENT_EXTRA_BYTES && counterpart.extraWireBytes === 0;
  return `
    <div class="budget-row bad"><span>朴素从头重传（事故复现）</span><span class="num">${summary.framesSent} 帧 · ${fmtB(summary.wireBodyBytes)} · 多传 +${fmtB(summary.extraWireBytes)}</span></div>
    <div class="budget-row good"><span>检查点续传（本实现）</span><span class="num">${counterpart.framesSent} 帧 · ${fmtB(counterpart.wireBodyBytes)} · 多传 +${fmtB(counterpart.extraWireBytes)}</span></div>
    <div class="budget-verdict ${match ? 'pass' : 'fail'}">题面 1824 B 数字${summary.extraWireBytes === INCIDENT_EXTRA_BYTES ? '精确复现 ✓' : '未复现 ✕'}；正式协议在同一故障脚本下零正文冗余。</div>`;
}

async function runIncidentDemo() {
  const token = beginScenario();
  ui.budgetCard.hidden = false;
  ui.budgetBody.innerHTML = '<div class="budget-row">正在回放 70 帧事故线路（20 + 18 + 32）…</div>';
  const receiver = new PreviewReceiver();
  const driver = new TransferDriver({
    receiver,
    versionId: 'incident-naive-a',
    text: SAMPLE_A_TEXT,
    strategy: 'naive-restart',
    breaks: [20, 38],
  });
  state.receiver = receiver;
  renderGrid(driver.plan, driver.versionId);
  setMetrics(metricsFromDriver(driver, receiver));
  log('事故线路合成复现：朴素策略每次重连都从 #00 整版重发；中断 ACK 脚本 [20, 38]。', 'ctrl');

  const speed = Math.min(Number(ui.speedSelect.value), 40);
  const completed = await animateDriverAuto(driver, receiver, { token, speed, breakPause: 900 });
  if (!completed) return;

  const summary = summarizeDriver(driver);
  const counterpart = runCheckpointCounterpart();
  showPreview(driver.versionId, receiver);
  renderChecks([
    { pass: summary.roundTripOk, text: `接收端按版本去重后仍拼回正确原文（唯一 32 段 / ${fmtB(summary.uniqueAcceptedBodyBytes)}）` },
    { pass: summary.extraWireBytes === INCIDENT_EXTRA_BYTES, text: `线路多传精确为 ${summary.extraWireBytes} B = 38×48（上线 ${summary.framesSent} 帧 / ${fmtB(summary.wireBodyBytes)}，重复帧 ${summary.duplicateFrames}）` },
  ]);
  ui.budgetBody.innerHTML = incidentBudgetHtml(summary, counterpart);
  showBanner(
    `事故复现完成：朴素重传多传 ${summary.extraWireBytes} B（题面 1824）；检查点策略仅 ${counterpart.framesSent} 帧、额外 ${counterpart.extraWireBytes} B。`,
    'done',
  );
  log(
    `核算：朴素 ${summary.framesSent} 帧 / ${fmtB(summary.wireBodyBytes)}，多传 ${summary.extraWireBytes} B；检查点对照 ${counterpart.framesSent} 帧 / 多传 ${counterpart.extraWireBytes} B。`,
    summary.extraWireBytes === INCIDENT_EXTRA_BYTES ? 'ok' : 'err',
  );
}

/* ---------------- 场景 3：两版本各中断一次 ---------------- */

async function runTwoVersionDemo() {
  const token = beginScenario();
  ui.budgetCard.hidden = false;
  ui.budgetBody.innerHTML = '<div class="budget-row">两版本演练：v1 确认 12 段后中断；v2 确认 27 段后中断…</div>';
  const receiver = new PreviewReceiver();
  clearVersionTabs();

  const definitions = [
    { id: 'draft-v1', label: '版本一 · 样本 A（32 段）', text: SAMPLE_A_TEXT, breaks: [12] },
    { id: 'draft-v2', label: '版本二 · 样本 B（32 段 · 不同正文）', text: SAMPLE_B_TEXT, breaks: [27] },
  ];
  const drivers = [];

  for (const def of definitions) {
    if (token !== state.runToken) return;
    const driver = new TransferDriver({ receiver, versionId: def.id, text: def.text, strategy: 'checkpoint', breaks: def.breaks });
    drivers.push(driver);
    renderGrid(driver.plan, def.id);
    setMetrics(metricsFromDriver(driver, receiver));
    log(`══ 版本 ${def.id} 开始：32 段 / ${fmtB(driver.plan.totalBytes)}，中断点 ACK=${def.breaks[0]} ══`, 'ctrl');
    const completed = await animateDriverAuto(driver, receiver, {
      token,
      speed: Number(ui.speedSelect.value),
      breakPause: 800,
    });
    if (!completed) return;
    addVersionTab(def.id, def.label, receiver);
    const s = summarizeDriver(driver);
    log(`版本 ${def.id} 完成：${s.framesSent} 帧 / ${fmtB(s.wireBodyBytes)}，中断 ${s.interruptions} 次，拼回一致=${s.roundTripOk}`, 'ok');
  }

  const s1 = summarizeDriver(drivers[0]);
  const s2 = summarizeDriver(drivers[1]);
  const totalUnique = receiver.allUniqueBodyBytes();
  const totalWire = drivers.reduce((sum, d) => sum + d.wireBodyBytes, 0);
  const isolationOk =
    receiver.assembleText('draft-v1') === SAMPLE_A_TEXT && receiver.assembleText('draft-v2') === SAMPLE_B_TEXT;
  const pass = isolationOk && totalUnique === TWO_VERSIONS_BUDGET_BYTES && totalWire === TWO_VERSIONS_BUDGET_BYTES;

  renderChecks([
    { pass: isolationOk, text: '版本隔离：v1/v2 使用独立 (versionId, index) 命名空间，上一版同序段不进入新版。' },
    { pass: totalUnique <= TWO_VERSIONS_BUDGET_BYTES, text: `成功传输正文合计 ${fmtB(totalUnique)} ≤ 两份原文 ${fmtB(TWO_VERSIONS_BUDGET_BYTES)}` },
    { pass: totalWire === TWO_VERSIONS_BUDGET_BYTES, text: `线路帧载荷合计 ${fmtB(totalWire)}：每版 32 帧，中断恢复按检查点零重发。` },
  ]);
  ui.budgetBody.innerHTML = `
    <div class="budget-row good"><span>draft-v1（中断@12）</span><span class="num">${s1.framesSent} 帧 · ${fmtB(s1.wireBodyBytes)}</span></div>
    <div class="budget-row good"><span>draft-v2（中断@27）</span><span class="num">${s2.framesSent} 帧 · ${fmtB(s2.wireBodyBytes)}</span></div>
    <div class="budget-row ${pass ? 'good' : 'bad'}"><span>成功传输正文总量</span><span class="num">${fmtB(totalUnique)} / 预算 ${fmtB(TWO_VERSIONS_BUDGET_BYTES)}</span></div>
    <div class="budget-verdict ${pass ? 'pass' : 'fail'}">${pass ? '两版本验收通过：恰好两份原文大小，且两版正文互不串用。' : '两版本验收未通过，请查看事件日志。'}</div>`;
  showBanner(pass ? '两版本验收通过：3072 B = 2 × 1536 B，版本隔离正确。' : '两版本验收未通过。', pass ? 'done' : 'broken');
}

/* ---------------- 场景 4：45 段回放 ---------------- */

async function runReplay45Demo() {
  const token = beginScenario();
  const trace = buildReplay45Trace();
  const receiver = new PreviewReceiver();
  state.receiver = receiver;
  clearVersionTabs();
  renderGrid(trace.plan, trace.versionId);
  setMetrics({
    original: fmtB(2160), segments: '45', wire: '0 B · 0 帧', unique: '0 B',
    dup: '0 / 0', extra: '+0 B', extraKind: 'extra-good',
  });
  log('45 段回放：载入录制事件流（45 个帧条目 + 1 个中断标记，断点在 #19 之后）。', 'ctrl');
  const speed = Number(ui.speedSelect.value);
  let frames = 0;
  let wire = 0;

  for (const entry of trace.log) {
    if (token !== state.runToken) return;
    if (entry.kind === 'break') {
      showBanner(`回放中断标记：${entry.note}`, 'broken');
      log(`⟦回放断点⟧ ${entry.note}`, 'err');
      await sleep(Math.max(550, speed * 8));
      hideBanner();
      continue;
    }
    const result = receiver.ingest(entry.frame);
    frames += 1;
    wire += entry.frame.len;
    setCell(entry.frame.i, result.duplicate ? 'dup' : 'ack');
    if (frames <= 3 || entry.frame.i % 5 === 0 || entry.frame.i === 44) {
      log(`回放帧 #${pad2(entry.frame.i)} · ${entry.frame.len} B → ${result.reason}`, 'ok');
    }
    setMetrics({
      original: fmtB(2160), segments: '45', wire: `${fmtB(wire)} · ${frames} 帧`,
      unique: fmtB(receiver.uniqueBodyBytes(trace.versionId)),
      dup: `${receiver.duplicateFrames} / ${receiver.rejectedFrames}`,
      extra: '+0 B', extraKind: 'extra-good',
    });
    await sleep(speed);
  }

  const ok = receiver.isComplete(trace.versionId) && receiver.assembleText(trace.versionId) === trace.text;
  showPreview(trace.versionId, receiver);
  renderChecks([{ pass: ok, text: `45 段回放拼回一致：45 帧 / ${fmtB(wire)} / 1 个中断标记，满足题面要求。` }]);
  showBanner(ok ? '45 段回放通过：2160 B 全部逐段拼回。' : '45 段回放失败。', ok ? 'done' : 'broken');
  log(ok ? '✓ 45 段回放通过。' : '✗ 45 段回放失败。', ok ? 'ok' : 'err');
}

/* ---------------- 场景 5：性能自测 ---------------- */

async function runPerfDemo() {
  beginScenario();
  ui.perfCard.hidden = false;
  ui.perfBody.innerHTML = '<div class="perf-line">正在对约 1 MiB 合成中文草稿执行 切分 → 校验入库 → 顺序拼回 …</div>';
  log('性能自测启动：360,000 个汉字（1,080,000 UTF-8 字节）。', 'ctrl');
  await sleep(40);
  const text = '性'.repeat(360000);
  const started = performance.now();
  const plan = splitIntoSegments(text, CHUNK_SIZE);
  const receiver = new PreviewReceiver();
  receiver.beginVersion('perf', plan.segmentCount);
  for (let i = 0; i < plan.segments.length; i += 1) {
    receiver.ingest(encodeFrame({ versionId: 'perf', index: i, total: plan.segmentCount, data: plan.segments[i] }));
  }
  const restored = receiver.assembleText('perf');
  const ms = performance.now() - started;
  const ok = restored === text && ms < 5000;
  const mib = plan.totalBytes / 1024 / 1024;
  ui.perfBody.innerHTML = `
    <div class="perf-line">输入：${fmtB(plan.totalBytes)}（360,000 汉字）· ${plan.segmentCount} 段</div>
    <div class="perf-line">全链路耗时：<b>${ms.toFixed(1)} ms</b>（宽松阈值 5000 ms）</div>
    <div class="perf-line">吞吐：约 <b>${(mib / (ms / 1000)).toFixed(1)} MiB/s</b> · 结果校验：${restored === text ? '逐字符一致 ✓' : '不一致 ✕'}</div>
    <div class="budget-verdict ${ok ? 'pass' : 'fail'}">${ok ? '性能自测通过。' : '性能自测未达阈值或结果错误。'}</div>`;
  log(`性能自测：${plan.segmentCount} 段全链路 ${ms.toFixed(1)} ms，约 ${(mib / (ms / 1000)).toFixed(1)} MiB/s。`, ok ? 'ok' : 'err');
}

/* ---------------- 初始化与对外自检 API ---------------- */

function initSamples() {
  for (const option of SAMPLE_OPTIONS) {
    const opt = document.createElement('option');
    opt.value = option.id;
    opt.textContent = option.label;
    ui.sampleSelect.appendChild(opt);
  }
  ui.draftText.value = SAMPLE_A_TEXT;
  const plan = splitIntoSegments(SAMPLE_A_TEXT);
  renderGrid(plan, 'draft-A · 待发送预览');
  setMetrics({
    original: fmtB(plan.totalBytes), segments: String(plan.segmentCount),
    wire: '0 B · 0 帧', unique: '0 B', dup: '0 / 0', extra: '+0 B', extraKind: 'extra-good',
  });
  setPreviewIdle();
}

function bindEvents() {
  ui.sampleSelect.addEventListener('change', () => {
    const id = ui.sampleSelect.value;
    if (id === 'custom') {
      ui.draftText.focus();
      log('已切换到自定义输入：编辑正文后点击发送，分段与拼回逻辑相同。', 'info');
      return;
    }
    const option = SAMPLE_OPTIONS.find((o) => o.id === id);
    if (option) {
      ui.draftText.value = option.text;
      const plan = splitIntoSegments(option.text);
      renderGrid(plan, `${id} · 待发送预览`);
      setMetrics({
        original: fmtB(plan.totalBytes), segments: String(plan.segmentCount),
        wire: '0 B · 0 帧', unique: '0 B', dup: '0 / 0', extra: '+0 B', extraKind: 'extra-good',
      });
      setPreviewIdle();
      log(`已载入样本 ${option.label}`, 'ctrl');
    }
  });
  ui.btnSend.addEventListener('click', () => {
    runInteractiveSend().catch((error) => {
      log(`场景异常：${error.message}`, 'err');
      console.error(error);
    });
  });
  ui.btnResume.addEventListener('click', () => {
    onResume().catch((error) => {
      log(`恢复异常：${error.message}`, 'err');
      console.error(error);
    });
  });
  ui.btnIncident.addEventListener('click', () => {
    runIncidentDemo().catch((error) => {
      log(`事故回放异常：${error.message}`, 'err');
      console.error(error);
    });
  });
  ui.btnTwo.addEventListener('click', () => {
    runTwoVersionDemo().catch((error) => {
      log(`两版本演练异常：${error.message}`, 'err');
      console.error(error);
    });
  });
  ui.btnReplay45.addEventListener('click', () => {
    runReplay45Demo().catch((error) => {
      log(`45 段回放异常：${error.message}`, 'err');
      console.error(error);
    });
  });
  ui.btnPerf.addEventListener('click', () => {
    runPerfDemo().catch((error) => {
      log(`性能自测异常：${error.message}`, 'err');
      console.error(error);
    });
  });
  ui.btnClearLog.addEventListener('click', () => {
    ui.eventLog.innerHTML = '';
  });
}

initSamples();
bindEvents();
log('工作台已就绪：核心协议与 tests/suite.js 共用 src/protocol.js、src/sim.js。', 'ok');
log('建议先点击「两版本各中断一次验收」或「回放事故线路」查看题面数字。', 'info');

// 供 tests/browser-tests.html 的 iframe 冒烟与无头核验调用。
window.__draftApp = {
  ready: true,
  version: '1.0.0',
  api: {
    verifyHeadline: () => verifyHeadlineScenarios(),
    verifyTwoVersion: () => runTwoVersionAcceptance(),
    verifyIncident: () => runIncidentReplay(),
    verifyReplay45: () => verifyReplay45(),
    runCheckpointCounterpart,
  },
};
