// 界面装配：三个控件并发取同一份图卷源。
// 约定：
//  - 请求次序固定为 预览层 → 放大镜 → 缩略条（requestIndex 同步分配，见 set of WINDOWS）。
//  - 回包次序由每个控件各自的“回包延迟”打乱。
//  - 装配次序永远按 requestIndex，与回包先后无关（run-model.js）。
//  - 换卷后，旧代结果（哪怕已回包）一律作废，不进入装配。

import { PageStore } from './page-store.js';
import { expectedSlice, parsePageHeader, PAGE_SIZE } from './page-bytes.js';
import { WINDOWS, UI_PAGE_SIZE, createRun, settleEntry, finalizeRun, orderingOf } from './run-model.js';

const VOLUME_BYTES = PAGE_SIZE * 64;
const pageSpan = (v) => ({
  first: Math.floor(v.start / UI_PAGE_SIZE),
  last: Math.ceil(v.end / UI_PAGE_SIZE),
});

const el = {
  volume: document.getElementById('volume'),
  openBtn: document.getElementById('openBtn'),
  demoBtn: document.getElementById('demoBtn'),
  switchBtn: document.getElementById('switchBtn'),
  delays: [document.getElementById('d0'), document.getElementById('d1'), document.getElementById('d2')],
  metrics: document.getElementById('metrics'),
  log: document.getElementById('log'),
};

let activeVolume = 'A'; // 下一次 fetch 使用的卷号
let runToken = 0;
let currentRun = null;

const store = new PageStore({
  fetchPage: fetchPageOverHttp,
  verifyPage: (bytes, { volumeId, pageNo }) => {
    const expected = expectedSlice(volumeId, pageNo * UI_PAGE_SIZE, (pageNo + 1) * UI_PAGE_SIZE);
    if (bytes.byteLength !== expected.byteLength) return { ok: false, reason: 'size' };
    for (let i = 0; i < expected.byteLength; i += 1) {
      if (bytes[i] !== expected[i]) return { ok: false, reason: `byte@${i}` };
    }
    return { ok: true, reason: null };
  },
  onEvent: onStoreEvent,
});

const lines = [];
function pushLog(text) {
  lines.push(`${new Date().toISOString().slice(11, 23)}  ${text}`);
  if (lines.length > 200) lines.splice(0, lines.length - 200);
  el.log.textContent = lines.join('\n');
  el.log.scrollTop = el.log.scrollHeight;
}

function onStoreEvent(type, detail) {
  const map = {
    'volume-open': () => `开卷 ${detail.volumeId}（第 ${detail.generation} 代）`,
    'read-start': () => `发出请求 #${detail.requestIndex} ${detail.label} [${detail.start},${detail.end}) 页 ${detail.pages.map((p) => '#' + p).join(',')}`,
    'read-resolved': () => `  ↳ 回包 #${detail.requestIndex} ${detail.label}（第 ${detail.settledIndex + 1} 个到）`,
    'page-fetch-start': () => `    取页 卷${detail.volumeId} #${detail.pageNo}`,
    'page-fetch-end': () => `    页 #${detail.pageNo} 到齐 ${detail.bytes}B`,
    'page-join-inflight': () => `    页 #${detail.pageNo} 命中在途请求，合并`,
    'page-cache-hit': () => `    页 #${detail.pageNo} 命中本代缓存`,
  };
  if (map[type]) pushLog(map[type]());
}

async function fetchPageOverHttp(pageNo, signal) {
  const url = `/api/page?volume=${encodeURIComponent(activeVolume)}&page=${pageNo}`;
  const res = await fetch(url, { signal, cache: 'no-store' });
  if (!res.ok) throw new Error(`取第 ${pageNo} 页失败：HTTP ${res.status}`);
  return new Uint8Array(await res.arrayBuffer());
}

function delayOf(i) {
  const raw = Number(el.delays[i]?.value ?? 0);
  return Number.isFinite(raw) && raw > 0 ? Math.min(Math.floor(raw), 8000) : 0;
}

function sleep(ms) {
  return ms <= 0 ? Promise.resolve() : new Promise((r) => setTimeout(r, ms));
}

// ---------- 渲染 ----------
function buildSlots() {
  for (const view of WINDOWS) {
    const holder = document.getElementById(`slots-${view.key}`);
    holder.replaceChildren();
    const { first, last } = pageSpan(view);
    for (let pageNo = first; pageNo < last; pageNo += 1) {
      const slot = document.createElement('div');
      slot.className = 'slot';
      slot.dataset.state = 'pending';
      slot.dataset.pageNo = String(pageNo);
      slot.innerHTML = `
        <div class="head">页 #${pageNo}<br><span class="meta">[${pageNo * UI_PAGE_SIZE}, ${(pageNo + 1) * UI_PAGE_SIZE})</span></div>
        <div class="body">
          <div class="swatch"></div>
          <div class="meta"><span class="badge pending">待取</span><span class="detail">尚未回包</span></div>
        </div>`;
      holder.append(slot);
    }
    document.getElementById(`summary-${view.key}`).textContent = '未读取';
  }
}

function swatchStyle(bytes) {
  const stops = [];
  const step = Math.max(1, Math.floor(bytes.length / 32));
  for (let i = 0; i < bytes.length; i += step) {
    const hue = (bytes[i] * 360) / 256;
    const light = 38 + ((bytes[i + 1] ?? 0) / 256) * 14;
    stops.push(`hsl(${hue.toFixed(0)} 60% ${light.toFixed(0)}%) ${((i / bytes.length) * 100).toFixed(1)}%`);
  }
  return `linear-gradient(90deg, ${stops.join(', ')})`;
}

function hexOf(bytes, count = 10) {
  return Array.from(bytes.subarray(0, count), (b) => b.toString(16).padStart(2, '0')).join(' ');
}

function slotFor(viewKey, pageNo) {
  return document.querySelector(`#slots-${viewKey} .slot[data-page-no="${pageNo}"]`);
}

function fillSlot(viewKey, pageNo, bytes, verdict) {
  const slot = slotFor(viewKey, pageNo);
  if (!slot) return;
  const header = parsePageHeader(bytes).header;
  slot.dataset.state = verdict.ok ? 'done' : 'error';
  const swatch = slot.querySelector('.swatch');
  swatch.classList.add('ready');
  swatch.style.backgroundImage = swatchStyle(bytes);
  const badge = verdict.ok ? '<span class="badge ok">原样</span>' : '<span class="badge err">不符</span>';
  slot.querySelector('.meta').innerHTML =
    `${badge}<span class="detail">卷 ${header?.volumeId ?? '?'} · 页 ${header?.pageNo ?? '?'} · 校验 ${header?.checksum ?? '?'} · ${bytes.byteLength}B · ${hexOf(bytes)}</span>`;
}

function markSlotStale(viewKey, pageNo) {
  const slot = slotFor(viewKey, pageNo);
  if (!slot) return;
  slot.dataset.state = 'error';
  slot.querySelector('.meta').innerHTML = '<span class="badge stale">已作废</span><span class="detail">换卷后丢弃，不参与装配</span>';
}

function renderMetrics(run) {
  const stats = run?.stats ?? store.stats;
  const uniqueBytes = stats.networkBodyBytes ?? 0;
  const assembledBytes = (run?.assembled ?? []).reduce((s, r) => s + r.bytes.byteLength, 0);
  const cards = [
    { k: '本轮正文总字节（按页去重）', v: `${uniqueBytes} B`, cls: uniqueBytes === 0 ? 'warn' : uniqueBytes <= 3072 ? 'good' : 'bad', note: '上限 3072 B' },
    { k: '三处视图装配后合计', v: `${assembledBytes} B`, cls: assembledBytes === 5120 ? 'good' : 'warn', note: '每处各自完整' },
    { k: '网络取页次数', v: `${stats.networkFetches ?? 0}`, cls: (stats.networkFetches ?? 0) <= 3 ? 'good' : 'bad', note: '每页只发一次' },
    { k: '合并 / 缓存命中', v: `${(stats.duplicateJoins ?? 0) + (stats.cacheHits ?? 0)}`, cls: 'warn', note: '重叠页不再重复传' },
    { k: '整卷预读对照', v: `${VOLUME_BYTES} B`, cls: 'bad', note: '首屏一次收 64 KiB' },
    { k: '分开各取对照', v: '4096 B', cls: 'bad', note: '页 2 重复传一截' },
    { k: '逐字节比对', v: run ? (run.mismatches ? `${run.mismatches} 处不符` : '全部原样') : '待运行', cls: run && run.mismatches ? 'bad' : run ? 'good' : 'warn', note: '对合成源' },
    { k: '装配序 = 原请求序', v: run ? (run.orderOk ? '是' : '否') : '待运行', cls: run && !run.orderOk ? 'bad' : run ? 'good' : 'warn', note: '回包先后不改变排列' },
  ];
  el.metrics.innerHTML = cards
    .map((c) => `<div class="metric ${c.cls}"><div class="k">${c.k}</div><div class="v">${c.v}</div><div class="k">${c.note}</div></div>`)
    .join('');
}

// ---------- 流程 ----------
function openVolume(volume) {
  activeVolume = volume;
  runToken += 1;
  store.open(volume);
  return runToken;
}

async function runThreeReads({ switchAfterMs = null } = {}) {
  const volume = el.volume.value;
  buildSlots();
  el.metrics.innerHTML = '';
  pushLog(`—— 冷开卷 ${volume} ——`);
  const token = openVolume(volume);
  const run = createRun({ token, volume, generation: store.generation });
  currentRun = run;
  run.stats = { ...store.stats };

  if (switchAfterMs !== null) {
    setTimeout(() => {
      if (run.token !== runToken) return;
      const next = volume === 'A' ? 'B' : 'A';
      pushLog(`中途换卷：${volume} → ${next}，旧代在途请求全部作废`);
      el.volume.value = next;
      openVolume(next);
      // 保留旧槽位原地标为作废：用户能看见“这批内容属于旧卷、已不可用”。
      markRunStale(run);
    }, switchAfterMs);
  }

  // 每个控件的结果在“回包延迟”之后才上屏；收尾必须等三处都上屏完，
  // 否则会先算一次空装配，再补算。
  const displayTasks = WINDOWS.map((view, i) => {
    const task = store.read(view.start, view.end, view.name);
    return task.then(
      async (result) => {
        await sleep(delayOf(i)); // 只影响该控件何时“上屏”，不影响装配次序
        onEntrySettled(run, i, result);
      },
      (error) => onEntryFailed(run, i, error),
    );
  });
  await Promise.allSettled(displayTasks);
  if (run.token === runToken) finalizeDisplay(run);
}

function onEntrySettled(run, index, result) {
  const entry = run.entries[index];
  const state = settleEntry(run, index, result);
  if (state !== 'done') {
    entry.state = 'stale';
    const { first, last } = pageSpan(entry.view);
    for (let p = first; p < last; p += 1) markSlotStale(entry.view.key, p);
    document.getElementById(`summary-${entry.view.key}`).textContent =
      state === 'stale' ? `作废：回包属旧卷 ${result.volumeId}` : '不符：请求区间被改写';
    return;
  }
  const { first, last } = pageSpan(entry.view);
  for (let pageNo = first; pageNo < last; pageNo += 1) {
    const bytes = store.cache.get(pageNo);
    if (!bytes) continue;
    const verdict = checkPage(bytes, run.volume, pageNo);
    fillSlot(entry.view.key, pageNo, bytes, verdict);
  }
  document.getElementById(`summary-${entry.view.key}`).textContent =
    `原请求序 #${entry.view.ordinal} · 回包序 #${(result.settledIndex ?? 0) + 1} · ${result.bytes.byteLength} B · ${result.durationMs.toFixed(1)}ms`;
  refreshRunView(run);
}

function onEntryFailed(run, index, error) {
  const entry = run.entries[index];
  entry.state = 'error';
  entry.error = error;
  const { first, last } = pageSpan(entry.view);
  for (let p = first; p < last; p += 1) markSlotStale(entry.view.key, p);
  if (run.token === runToken) {
    document.getElementById(`summary-${entry.view.key}`).textContent = `失败：${error.message}`;
  }
}

/** 把整轮已上屏的内容标记作废：换卷（含中途换卷）时调用。 */
function markRunStale(run) {
  for (const entry of run.entries) {
    if (entry.state === 'done') entry.state = 'stale';
    const { first, last } = pageSpan(entry.view);
    for (let p = first; p < last; p += 1) markSlotStale(entry.view.key, p);
    document.getElementById(`summary-${entry.view.key}`).textContent =
      `作废：属于卷 ${run.volume}（第 ${run.generation} 代），已切走`;
  }
}

function checkPage(bytes, volumeId, pageNo) {
  const expected = expectedSlice(volumeId, pageNo * UI_PAGE_SIZE, (pageNo + 1) * UI_PAGE_SIZE);
  if (bytes.byteLength !== expected.byteLength) return { ok: false, reason: 'length' };
  for (let i = 0; i < expected.byteLength; i += 1) {
    if (bytes[i] !== expected[i]) return { ok: false, reason: `byte@${i}` };
  }
  return { ok: true, reason: null };
}

function refreshRunView(run) {
  if (!run || run.token !== runToken) return;
  run.stats = { ...store.stats };
  renderMetrics(run);
}

function finalizeDisplay(run) {
  run.stats = { ...store.stats };
  const summary = finalizeRun(run, (r) => expectedSlice(r.volumeId, r.start, r.end));
  const order = orderingOf(run);
  pushLog(`本轮结束：回包次序 [#${order.arrival.map((n) => n + 1).join(', #')}]；装配次序 [#${order.assembled.map((n) => n + 1).join(', #')}]`);
  if (summary.staleCount) pushLog(`有 ${summary.staleCount} 处因换卷作废，未进入装配`);
  renderMetrics(run);
}

// ---------- 控件 ----------
el.openBtn.addEventListener('click', () => {
  buildSlots();
  el.metrics.innerHTML = '';
  currentRun = null;
  pushLog(`—— 冷开卷 ${el.volume.value}（尚未取字节） ——`);
  openVolume(el.volume.value);
});

el.demoBtn.addEventListener('click', () => {
  runThreeReads().catch((error) => pushLog(`本轮异常：${error.message}`));
});

el.switchBtn.addEventListener('click', () => {
  runThreeReads({ switchAfterMs: 600 }).catch((error) => pushLog(`本轮异常：${error.message}`));
});

el.volume.addEventListener('change', () => {
  if (store.isOpen) {
    buildSlots();
    currentRun = null;
    pushLog('手动换卷，旧代结果已清理');
    openVolume(el.volume.value);
  }
});

buildSlots();
renderMetrics(null);
pushLog('就绪：选卷 → 点“冷开卷”，再点“三控件并发读”。');
