// 内部诊断端 UI 逻辑（浏览器 module）。核心归属/预算算法来自 shared/diagnostic-core.mjs，
// 与 Node 测试共用同一实现，避免“页面一套、测试一套”。

import {
  BUILDS,
  DRAFT_CANARIES,
  REPLAY_FIXTURE,
  LOCATION_BUDGET,
  reportKey,
} from '../shared/fixture-constants.mjs';
import {
  indexMaps,
  replayBatch,
  auditLocationBytes,
  planMapLoads,
} from '../shared/diagnostic-core.mjs';
import { auditOutboundPayloads } from '../shared/report-schema.mjs';

const $ = (id) => document.getElementById(id);
const statusEl = $('loadStatus');

let fixture = null;
let records = [];
let loadedMaps = [];
let byteAudit = null;
let results = { correct: null, naive: null };
let activeMode = 'fingerprint-isolated';
let playTimer = null;

async function fetchJson(url) {
  const res = await fetch(url, { cache: 'no-store' });
  if (!res.ok) throw new Error(`GET ${url} -> ${res.status}`);
  return res.json();
}

// 按报告指纹按需加载定位资料，并以 arrayBuffer 实际字节数记账（不是估算）。
async function loadLocationMap(build) {
  const res = await fetch(build.mapUrl, { cache: 'no-store' });
  if (!res.ok) throw new Error(`GET ${build.mapUrl} -> ${res.status}`);
  const buf = await res.arrayBuffer();
  const bytes = buf.byteLength;
  const doc = JSON.parse(new TextDecoder().decode(buf));
  return { ...doc, bytes, status: res.status, contentLength: res.headers.get('content-length') };
}

function fpBadge(fp) {
  const build = BUILDS.find((b) => b.fp === fp);
  if (!build) return `<code>${fp}</code>`;
  const cls = build.id === 'A' ? 'tag-neutral' : 'tag-ok';
  return `<span class="tag ${cls}">${build.id} · ${build.draftId}</span> <code>${fp}</code>`;
}

function attributionCell(a) {
  if (!a || !a.resolved) {
    return `<span class="tag tag-warn">${a?.status ?? 'unresolved'}</span><div class="hc-row">${escapeHtml(a?.message ?? '')}</div>`;
  }
  const cross = a.crossVersion;
  const tag = cross
    ? `<span class="tag tag-bad">串版 → ${escapeHtml(a.draftId)}</span>`
    : `<span class="tag tag-ok">${escapeHtml(a.draftId)}</span>`;
  return `${tag}<div class="hc-row"><b>${escapeHtml(a.draftFile ?? '')}:${a.draftLine}</b> · ${escapeHtml(a.symbol ?? '')} <span style="color:var(--muted)">（资料指纹 ${escapeHtml(a.mapFp)}）</span></div>`;
}

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

function renderSummary(result) {
  const s = result.summary;
  const crossArrival = result.arrivals.filter((a) => a.valid && a.attribution?.crossVersion).length;
  const cards = [
    { k: '原始到达记录', v: String(result.total), s: `夹具约定 ${REPLAY_FIXTURE.totalRecords} 条` },
    { k: '去重后唯一三元组', v: String(result.uniqueCount), s: `重复投递 ${result.duplicateDeliveries} 条` },
    { k: '正确归属（唯一）', v: `${s.uniqueResolved}/${result.uniqueCount}`, s: `未解析 ${s.uniqueUnresolved}`, good: s.uniqueUnresolved === 0 },
    { k: '指纹串版（当前模式）', v: String(s.crossVersion.length), s: `按唯一三元组计；到达行 ${crossArrival}`, bad: s.crossVersion.length > 0 },
    { k: '定位资料总字节', v: `${byteAudit.totalBytes}B`, s: `预算 ≤ ${LOCATION_BUDGET.totalMaxBytes}B · ${byteAudit.mapCount} 份`, good: byteAudit.withinBudget },
  ];
  $('summaryCards').innerHTML = cards
    .map((c) => `<div class="card ${c.good ? 'good' : ''}${c.bad ? 'bad' : ''}"><div class="k">${c.k}</div><div class="v">${c.v}</div><div class="s">${c.s}</div></div>`)
    .join('');
}

function renderByteMeter(maps) {
  const limit = LOCATION_BUDGET.totalMaxBytes;
  const colors = ['#2f54eb', '#0e7490'];
  const segs = maps
    .map((m, i) => `<div class="meter-seg" style="width:${(m.bytes / limit) * 100}%;background:${colors[i % colors.length]}" title="${m.fp}: ${m.bytes}B"></div>`)
    .join('');
  $('byteMeter').innerHTML = `
    <div class="meter-track">${segs}</div>
    <div class="meter-legend">
      ${maps.map((m, i) => `<span><span class="dot" style="background:${colors[i % colors.length]}"></span>${m.fp}：<b>${m.bytes} B</b>（单份上限 ${LOCATION_BUDGET.perMapMaxBytes}）</span>`).join('')}
      <span style="color:${byteAudit.withinBudget ? 'var(--ok)' : 'var(--bad)'};font-weight:700">合计 ${byteAudit.totalBytes} / ${limit} B ${byteAudit.withinBudget ? '✓ 未超预算' : '✗ 超预算'}</span>
    </div>`;
  $('mapTable').querySelector('tbody').innerHTML = maps
    .map((m) => {
      const build = BUILDS.find((b) => b.fp === m.fp);
      return `<tr>
        <td><code>${m.fp}</code></td>
        <td>${escapeHtml(build?.mapFile ?? m.k ?? 'map.json')}<br><span class="hc-row">${escapeHtml(m.note ?? '')}</span></td>
        <td><b>${m.bytes}</b> B${m.contentLength != null ? ` <span class="tag tag-neutral">CL ${m.contentLength}</span>` : ''}</td>
        <td>${(m.rows ?? []).length} 行坐标</td>
        <td><span class="tag tag-ok">${escapeHtml(m.d ?? m.draftId)}</span></td>
        <td>仅诊断端按报告指纹按需 <code>fetch</code>（公开端 0 请求）</td>
      </tr>`;
    })
    .join('');
}

function renderHeadlineCompare(result) {
  const wanted = [
    { fp: BUILDS[0].fp, entry: 'thumb-worker/renderThumbnail', line: 42, title: 'A · Worker 同名线程 @42 → 原稿甲' },
    { fp: BUILDS[1].fp, entry: 'thumb-worker/renderThumbnail', line: 42, title: 'B · Worker 同名线程 @42 → 原稿乙' },
    { fp: BUILDS[0].fp, entry: 'main/renderThumbnail', line: 42, title: 'A · 主线程同名动作 @42 → 原稿甲' },
    { fp: BUILDS[1].fp, entry: 'main/renderThumbnail', line: 42, title: 'B · 主线程同名动作 @42 → 原稿乙' },
  ];
  const byKey = new Map(result.uniqueAttributions.map((u) => [reportKey(u.report), u]));
  $('headlineCompare').innerHTML = wanted
    .map((w) => {
      const u = byKey.get(reportKey(w));
      const a = u?.attribution;
      return `<div class="hc-card ${w.fp === BUILDS[0].fp ? 'a' : 'b'}">
        <h3>${w.title}</h3>
        <div class="hc-row">报告：<code>${escapeHtml(w.entry)}:${w.line}</code> · <code>${w.fp}</code></div>
        <div class="hc-row">归属：${attributionCell(a)}</div>
      </div>`;
    })
    .join('');
}

function rowHtml(a) {
  if (!a.valid) {
    return `<tr class="row-cross"><td>${a.index}</td><td colspan="6">无效记录：${escapeHtml((a.reasons || []).join('; '))}</td><td><span class="tag tag-bad">rejected</span></td><td>—</td></tr>`;
  }
  const r = a.report;
  const cross = a.attribution?.crossVersion;
  return `<tr class="${cross ? 'row-cross' : a.isDuplicate ? 'row-dup' : ''}">
    <td>${a.index}</td>
    <td>${fpBadge(r.fp)}</td>
    <td><code>${escapeHtml(r.entry)}</code></td>
    <td class="line-cell" style="font-weight:700;color:var(--bad)">${r.line}</td>
    <td>#${a.deliveryOrdinal}</td>
    <td>${a.isDuplicate ? '<span class="tag tag-neutral">重复投递</span>' : '<span class="tag tag-ok">首次</span>'}</td>
    <td>${attributionCell(a.attribution)}</td>
    <td>${cross ? '<span class="tag tag-bad">是</span>' : '<span class="tag tag-ok">否</span>'}</td>
  </tr>`;
}

function renderTableImmediate(result) {
  $('replayTbody').innerHTML = result.arrivals.map(rowHtml).join('');
}

function playReplay(result) {
  if (playTimer) clearInterval(playTimer);
  const tbody = $('replayTbody');
  tbody.innerHTML = '';
  let i = 0;
  $('replayBtn').disabled = true;
  playTimer = setInterval(() => {
    if (i >= result.arrivals.length) {
      clearInterval(playTimer);
      playTimer = null;
      $('replayBtn').disabled = false;
      return;
    }
    tbody.insertAdjacentHTML('beforeend', rowHtml(result.arrivals[i]));
    i += 1;
  }, 38);
}

function currentResult() {
  return activeMode === 'latest-fallback' ? results.naive : results.correct;
}

function renderAll() {
  const result = currentResult();
  renderSummary(result);
  renderByteMeter(loadedMaps);
  renderHeadlineCompare(result);
  renderTableImmediate(result);
}

function runDiagnosticChecks() {
  const correct = results.correct;
  const naive = results.naive;
  const checks = [];
  const add = (id, label, pass, detail) => checks.push({ id, label, pass: !!pass, detail: detail ?? null });

  add('fixture-count', `夹具确为 ${REPLAY_FIXTURE.totalRecords} 条记录`, records.length === 37, { actual: records.length });
  add('dedupe', `去重后 ${REPLAY_FIXTURE.uniqueTriples} 个唯一三元组、${REPLAY_FIXTURE.duplicateDeliveries} 条重复投递`,
    correct.uniqueCount === 16 && correct.duplicateDeliveries === 21, { unique: correct.uniqueCount, duplicates: correct.duplicateDeliveries });
  add('correct-resolved', '正确模式下 16 个唯一报告全部按自身指纹解析',
    correct.summary.uniqueResolved === 16 && correct.summary.uniqueUnresolved === 0, correct.summary);
  add('correct-no-cross', '正确模式串版数为 0，A 全部→DRAFT-JIA、B 全部→DRAFT-YI',
    correct.summary.crossVersion.length === 0 &&
    correct.summary.byFp[BUILDS[0].fp]?.draftIds?.join() === 'DRAFT-JIA' &&
    correct.summary.byFp[BUILDS[1].fp]?.draftIds?.join() === 'DRAFT-YI', correct.summary.byFp);

  const keyOf = (fp, entry, line) => reportKey({ fp, entry, line });
  const attr = (res, fp, entry, line) => res.uniqueAttributions.find((u) => reportKey(u.report) === keyOf(fp, entry, line))?.attribution;
  const aw = attr(correct, BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42);
  const bw = attr(correct, BUILDS[1].fp, 'thumb-worker/renderThumbnail', 42);
  const am = attr(correct, BUILDS[0].fp, 'main/renderThumbnail', 42);
  const bm = attr(correct, BUILDS[1].fp, 'main/renderThumbnail', 42);
  add('headline-jia-yi', 'Headline 归属：A worker#42→原稿甲:7；B worker#42→原稿乙:11；主线程同名动作分别→甲:33 / 乙:47',
    aw?.draftId === 'DRAFT-JIA' && aw?.draftLine === 7 &&
    bw?.draftId === 'DRAFT-YI' && bw?.draftLine === 11 &&
    am?.draftId === 'DRAFT-JIA' && am?.draftLine === 33 &&
    bm?.draftId === 'DRAFT-YI' && bm?.draftLine === 47,
    { aw, bw, am, bm });

  const firstB = records.findIndex((r) => r.fp === BUILDS[1].fp && r.entry === 'thumb-worker/renderThumbnail' && r.line === 42);
  const firstA = records.findIndex((r) => r.fp === BUILDS[0].fp && r.entry === 'thumb-worker/renderThumbnail' && r.line === 42);
  add('narrative-order', `乱序到达中 B worker#42 首次位置(${firstB})早于 A 旧线程 worker#42(${firstA})`, firstB >= 0 && firstA > firstB, { firstB, firstA });

  add('byte-budget', `两份定位资料合计 ${byteAudit.totalBytes}B ≤ ${LOCATION_BUDGET.totalMaxBytes}B，且每份 ≤ ${LOCATION_BUDGET.perMapMaxBytes}B`,
    byteAudit.withinBudget && byteAudit.mapCount === 2, byteAudit);

  add('naive-contrast', '错误对照模式确实把 A 的 8 个唯一报告串到最新 B（A worker#42 被误归 DRAFT-YI:11），反证指纹隔离的必要性',
    naive.summary.crossVersion.length === 8 &&
    attr(naive, BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42)?.draftId === 'DRAFT-YI',
    { crossUnique: naive.summary.crossVersion.length, awNaive: attr(naive, BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42) });

  const payload = auditOutboundPayloads(records, DRAFT_CANARIES);
  add('no-source-body', '37 条回放记录均为三字段最小报告，不含合成源稿标记/正文', payload.ok, payload.violations);

  const ok = checks.every((c) => c.pass);
  const result = {
    ok,
    checks,
    byteAudit,
    correctSummary: correct.summary,
    naiveCross: naive.summary.crossVersion,
    loadedUrls: loadedMaps.map((m) => m.fp),
  };
  window.__DIAGNOSTIC_SELFTEST__ = result;
  const list = $('diagCheckList');
  list.innerHTML = '';
  for (const c of checks) {
    const li = document.createElement('li');
    li.className = c.pass ? 'check-pass' : 'check-fail';
    li.textContent = `${c.pass ? '✅' : '❌'} ${c.label}`;
    if (!c.pass && c.detail) {
      const pre = document.createElement('pre');
      pre.className = 'check-detail';
      pre.textContent = JSON.stringify(c.detail, null, 2);
      li.appendChild(pre);
    }
    list.appendChild(li);
  }
  $('diagJson').textContent = JSON.stringify(result, null, 2);
  $('diagSelfPanel').classList.add(ok ? 'panel-ok' : 'panel-fail');
  statusEl.textContent = ok ? '加载与核验完成：全部断言通过' : '核验存在失败项，见下方清单';
  return result;
}

$('modeSelect').addEventListener('change', (e) => {
  activeMode = e.target.value;
  if (playTimer) { clearInterval(playTimer); playTimer = null; $('replayBtn').disabled = false; }
  renderAll();
});
$('replayBtn').addEventListener('click', () => playReplay(currentResult()));

init().catch((err) => {
  statusEl.textContent = `初始化失败：${err.message}`;
  $('diagCheckList').innerHTML = `<li class="check-fail">❌ ${escapeHtml(err.stack || err.message)}</li>`;
  window.__DIAGNOSTIC_SELFTEST__ = { ok: false, error: String(err?.stack ?? err) };
});

async function init() {
  fixture = await fetchJson('./fixtures/reports-37.json');
  records = fixture.records ?? [];
  const fps = planMapLoads(records);
  const maps = [];
  for (const build of BUILDS) {
    if (fps.includes(build.fp)) maps.push(await loadLocationMap(build));
  }
  loadedMaps = maps;
  byteAudit = auditLocationBytes(maps);
  const mapIndex = indexMaps(maps);
  results.correct = replayBatch({ records, mapIndex, mode: 'fingerprint-isolated' });
  results.naive = replayBatch({ records, mapIndex, mode: 'latest-fallback', latestFp: BUILDS[1].fp });
  renderAll();
  runDiagnosticChecks();
}
