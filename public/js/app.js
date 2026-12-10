/**
 * 色票检索页浏览器控制器。
 *
 * 正确模式（默认）的网络行为是本任务的核心修复：
 *  1. 只逐页请求轻量索引 JSON（/api/index?page=n），每页 7 条元数据，不含图片；
 *  2. 在首个命中页立即停止（retrieve 的循环保证不会请求 hitPage+1）；
 *  3. 窗口确定后，才为“命中项 + 同页直接后继”创建 <img> 并设置 src；
 *     此前 DOM 中不存在任何 /thumbs/ 图片请求；
 *  4. 因此一次运行的缩略图实际响应数恰好等于可见张数（2 或 1；无命中为 0）。
 *
 * buggy 模式是刻意保留的对照复现：每读到一个索引页就把整页 7 行连同缩略图渲染出来，
 * 从而在到达命中页之前/之时下载所有落选图像；用于证明核验测试具有判别力。
 */

import {
  SCENARIOS,
  getScenario,
  retrieve,
  pageEntries,
  PAGE_COUNT,
  PAGE_SIZE,
  thumbUrl,
  matchesEntry,
} from './core.js';

const $ = (sel) => document.querySelector(sel);

const els = {
  form: $('#search-form'),
  input: $('#query-input'),
  submit: $('#search-btn'),
  modeSelect: $('#mode-select'),
  modeHint: $('#mode-hint'),
  scenarioBar: $('#scenario-bar'),
  status: $('#status'),
  statusDot: $('#status-dot'),
  trace: $('#index-trace'),
  window: $('#result-window'),
  placeholder: $('#result-placeholder'),
  endPanel: $('#end-panel'),
  endTitle: $('#end-title'),
  endMessage: $('#end-message'),
  endMeta: $('#end-meta'),
  eagerPanel: $('#eager-panel'),
  eagerList: $('#eager-list'),
  verifyRows: $('#verify-rows'),
  verdict: $('#verify-verdict'),
  reportJson: $('#report-json'),
  serverBadge: $('#server-badge'),
};

let runToken = 0;
let abortController = null;
let latestReport = null;
let activeScenarioId = null;
let latestEagerCount = 0;

function setPhase(phase) {
  document.body.dataset.phase = phase;
}

function setStatus(text) {
  els.status.textContent = text;
}

function currentMode() {
  return els.modeSelect.value === 'buggy' ? 'buggy' : 'correct';
}

function setMode(mode) {
  els.modeSelect.value = mode === 'buggy' ? 'buggy' : 'correct';
  document.body.dataset.mode = currentMode();
}

/* ---------------- 索引数据读取：Node API 优先，纯静态服务回退到内置目录 ---------------- */

async function fetchIndexPage(page, signal) {
  try {
    // 相对路径：同时兼容 node server.js（public 为根）与从上级目录起静态服务打开 /public/index.html。
    const res = await fetch(`api/index?page=${page}`, {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    });
    if (res.ok) {
      return await res.json();
    }
    // Node 服务在越界时返回 404；正常循环不会越界。静态服务器（如 python -m http.server）
    // 对 /api/index 会返回 404，此时回退到 core 中同一份合成目录，保证纯静态入口功能一致。
  } catch (err) {
    if (err?.name === 'AbortError') throw err;
    // 网络层失败（例如以 file:// 或受限静态服务打开）也走内置目录。
  }
  return {
    page,
    pageSize: PAGE_SIZE,
    pageCount: PAGE_COUNT,
    entries: pageEntries(page),
    source: 'builtin',
  };
}

/* ---------------- 缩略图资源计数（页面侧交叉验证） ---------------- */

function thumbResourceNamesSince(t0) {
  return performance
    .getEntriesByType('resource')
    .filter((e) => e.name.includes('/thumbs/card-') && e.startTime >= t0 - 2)
    .map((e) => ({ name: e.name, startTime: Math.round(e.startTime * 100) / 100, duration: Math.round(e.duration * 100) / 100 }));
}

function waitForImage(img, timeoutMs = 10000) {
  return new Promise((resolve) => {
    if (img.complete && img.naturalWidth > 0) {
      resolve(true);
      return;
    }
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      img.onload = null;
      img.onerror = null;
      resolve(ok);
    };
    img.onload = () => finish(true);
    img.onerror = () => finish(false);
    const timer = setTimeout(() => finish(false), timeoutMs);
  });
}

/* ---------------- DOM 渲染 ---------------- */

function renderTrace(pages, hitPage) {
  els.trace.innerHTML = '';
  for (const p of pages) {
    const chip = document.createElement('span');
    chip.className = 'trace-chip' + (p === hitPage ? ' hit' : '');
    chip.dataset.page = String(p);
    chip.textContent = p === hitPage ? `页 ${p} · 命中` : `页 ${p}`;
    els.trace.appendChild(chip);
  }
}

function cardElement(entry, role) {
  const article = document.createElement('article');
  article.className = `card ${role === 'hit' ? 'is-hit' : 'is-successor'}`;
  article.dataset.cardNo = String(entry.cardNo);
  article.dataset.role = role;

  const frame = document.createElement('div');
  frame.className = 'thumb-frame';
  const img = document.createElement('img');
  img.className = 'thumb';
  img.width = 96;
  img.height = 96;
  img.alt = `色票 ${entry.cardNo} ${entry.name}`;
  img.decoding = 'async';
  // 关键：只有窗口卡片才在这里设置 src，浏览器由此发起且仅发起这张缩略图响应。
  img.src = thumbUrl(entry.cardNo);
  frame.appendChild(img);

  const meta = document.createElement('div');
  meta.className = 'card-meta';
  const roleEl = document.createElement('div');
  roleEl.className = 'card-role';
  roleEl.textContent = role === 'hit' ? '● 命中项' : '→ 同页直接后继';
  const noEl = document.createElement('div');
  noEl.className = 'card-no';
  noEl.innerHTML = `<span class="hash">卡号</span><strong>${entry.cardNo}</strong>`;
  const nameEl = document.createElement('div');
  nameEl.className = 'card-name';
  nameEl.textContent = `${entry.name} · ${entry.code} · ${entry.hex}`;
  const locEl = document.createElement('div');
  locEl.className = 'card-loc';
  locEl.textContent = `0 基第 ${entry.page} 页 · 页内 ${entry.ordinal} 号（slot ${entry.slot}）`;
  meta.append(roleEl, noEl, nameEl, locEl);

  article.append(frame, meta);
  return { article, img };
}

async function renderWindow(result) {
  els.placeholder?.remove();
  els.window.innerHTML = '';
  const loaded = [];
  for (const entry of result.window) {
    const role = entry.cardNo === result.hitCardNo ? 'hit' : 'successor';
    const { article, img } = cardElement(entry, role);
    els.window.appendChild(article);
    loaded.push(waitForImage(img).then((ok) => ({ cardNo: entry.cardNo, ok })));
  }
  return Promise.all(loaded);
}

function renderEnd(result) {
  els.window.innerHTML = '';
  els.endPanel.hidden = false;
  els.endTitle.textContent = '检索结束：无命中';
  els.endMessage.textContent = `未在全部 ${PAGE_COUNT} 个索引页（每页 ${PAGE_SIZE} 张）中找到与「${result.query}」匹配的色票。`;
  els.endMeta.textContent = `已逐页读取索引 ${result.pages.length} 页（页号 ${result.pages.join('、')}），按规则在索引末尾明确结束；本次未请求任何缩略图。`;
}

function resetPanels() {
  els.endPanel.hidden = true;
  els.eagerPanel.hidden = true;
  els.eagerList.innerHTML = '';
  els.window.innerHTML = '<p class="placeholder" id="result-placeholder">正在检索…</p>';
  els.verifyRows.innerHTML = '';
  els.verdict.textContent = '核验中…';
  els.verdict.className = 'verdict';
  els.reportJson.textContent = '{}';
}

function renderEagerPage(page, data) {
  els.eagerPanel.hidden = false;
  for (const entry of data.entries) {
    const item = document.createElement('div');
    item.className = 'eager-item';
    item.dataset.cardNo = String(entry.cardNo);
    const img = document.createElement('img');
    img.src = thumbUrl(entry.cardNo); // 对照模式的“错误”行为：整页缩略图立即下载
    img.alt = `提前加载的落选缩略图 ${entry.cardNo}`;
    const label = document.createElement('span');
    label.innerHTML = `<span class="eager-no">${entry.cardNo}</span> · 页${page} <span class="eager-why">提前下载</span>`;
    item.append(img, label);
    els.eagerList.appendChild(item);
  }
}

/* ---------------- 核验面板与报告 ---------------- */

function addVerifyRow(label, ok, detail = '', level = 'check') {
  const li = document.createElement('li');
  li.className = ok === true ? 'pass' : ok === false ? 'fail' : 'info';
  const mark = document.createElement('span');
  mark.className = 'mark';
  mark.textContent = ok === true ? '✓' : ok === false ? '✗' : '•';
  const body = document.createElement('span');
  body.innerHTML = `${label}${detail ? ` — <code>${detail}</code>` : ''}`;
  li.append(mark, body);
  els.verifyRows.appendChild(li);
  return li;
}

function buildReport({ mode, query, scenario, result, imageStatuses, t0, readableMs, error }) {
  const thumbResources = thumbResourceNamesSince(t0);
  const clientThumbCount = thumbResources.length;
  const visibleCount = result ? result.visibleCount : 0;
  const expected = scenario?.expect ?? null;

  const indexContiguous = result
    ? result.pages.every((p, i) => p === i) &&
      (result.status === 'hit' ? result.pages.length === result.hitPage + 1 : result.pages.length === PAGE_COUNT)
    : false;
  const indexNotBeyondHit = result?.status === 'hit' ? result.pages.at(-1) === result.hitPage : result?.status === 'empty';
  const thumbCountEqualsVisible = clientThumbCount === visibleCount;
  const domCards = [...els.window.querySelectorAll('[data-card-no]')].map((el) => Number(el.dataset.cardNo));
  const domMatchesWindow = JSON.stringify(domCards) === JSON.stringify(result?.visibleCardNos ?? []);
  let singleRuleOk;
  let ruleDetail;
  if (!result || result.status === 'empty') {
    singleRuleOk = visibleCount === 0;
    ruleDetail = `无命中 visible=${visibleCount}（应为 0）`;
  } else {
    const hitAtPageEnd = result.hitSlot + 1 >= pageEntries(result.hitPage).length;
    singleRuleOk = hitAtPageEnd ? visibleCount === 1 : visibleCount === 2;
    ruleDetail = `hitSlot=${result.hitSlot} hitAtPageEnd=${hitAtPageEnd} visible=${visibleCount}`;
  }
  const imagesDecoded = imageStatuses.every((s) => s.ok);

  const contractChecks = [];
  if (expected) {
    contractChecks.push({
      name: '场景契约：显示卡号',
      ok: JSON.stringify(domCards) === JSON.stringify(expected.cardNos),
      detail: `实际 [${domCards.join(', ')}] / 期望 [${expected.cardNos.join(', ')}]`,
    });
    contractChecks.push({
      name: '场景契约：索引页数',
      ok: result?.indexPagesRequested === expected.indexPages,
      detail: `实际 ${result?.indexPagesRequested} / 期望 ${expected.indexPages}（页号 ${result?.pages.join(',')}）`,
    });
    contractChecks.push({
      name: '场景契约：缩略图响应数',
      ok: clientThumbCount === expected.thumbResponses,
      detail: `页面资源计时观察 ${clientThumbCount} / 期望 ${expected.thumbResponses}`,
    });
  }

  const hardChecks = [
    { name: '索引页连续且未越过首个命中页', ok: indexContiguous && indexNotBeyondHit, detail: `pages=[${result?.pages.join(',')}] hitPage=${result?.hitPage ?? '—'}` },
    { name: '缩略图实际响应数 === 本次可见张数', ok: thumbCountEqualsVisible, detail: `thumbResources=${clientThumbCount} visible=${visibleCount}` },
    { name: 'DOM 卡号与规划窗口一致', ok: domMatchesWindow, detail: `dom=[${domCards.join(',')}] window=[${result?.visibleCardNos.join(',')}]` },
    { name: '窗口张数规则：无命中0张 / 页末1张 / 非页末2张', ok: singleRuleOk, detail: ruleDetail },
    { name: '可见缩略图均成功解码', ok: imagesDecoded || visibleCount === 0, detail: imageStatuses.map((s) => `${s.cardNo}:${s.ok ? 'ok' : 'fail'}`).join(' ') || '无缩略图' },
  ];
  if (mode === 'buggy') {
    hardChecks.push({
      name: '对照模式判别：确实发生了窗口外缩略图下载',
      ok: clientThumbCount > visibleCount || (latestEagerCount ?? 0) > 0,
      detail: `页面缩略图资源 ${clientThumbCount}，可见 ${visibleCount}，提前渲染行 ${latestEagerCount ?? 0}`,
    });
  }

  const allPass = error ? false : [...hardChecks, ...contractChecks].every((c) => c.ok);
  const report = {
    runId: runToken,
    mode,
    query,
    scenarioId: scenario?.id ?? null,
    phase: error ? 'error' : result.status === 'empty' ? 'ended' : 'ready',
    readableMs: readableMs ?? null,
    indexPages: result?.pages ?? [],
    indexPageCount: result?.indexPagesRequested ?? 0,
    hitPage: result?.hitPage ?? null,
    hitSlot: result?.hitSlot ?? null,
    hitOrdinal: result?.hitOrdinal ?? null,
    hitCardNo: result?.hitCardNo ?? null,
    visibleCardNos: result?.visibleCardNos ?? [],
    visibleCount,
    domCardNos: domCards,
    thumbResourceCount: clientThumbCount,
    thumbResources: thumbResources,
    eagerRowCount: latestEagerCount ?? 0,
    invariant: {
      indexNotBeyondHitPage: indexContiguous && indexNotBeyondHit,
      thumbCountEqualsVisible,
      domMatchesWindow,
      singleRuleOk,
      imagesDecoded,
      allPass,
    },
    checks: [...hardChecks, ...contractChecks],
    error: error ? String(error?.message || error) : null,
  };
  latestReport = report;
  renderVerify(report);
  els.reportJson.textContent = JSON.stringify(report, null, 2);
  return report;
}

function renderVerify(report) {
  els.verifyRows.innerHTML = '';
  for (const c of report.checks) addVerifyRow(c.name, c.ok, c.detail);
  els.verdict.textContent = report.invariant.allPass
    ? report.mode === 'buggy'
      ? '对照运行：已复现“多下载”问题（正确模式应全部通过）'
      : '核验通过：响应数与可见张数完全一致，索引未越页'
    : '核验未通过：请查看红色项';
  els.verdict.className = 'verdict ' + (report.invariant.allPass ? 'pass' : 'fail');
}

/* ---------------- 主流程 ---------------- */

async function runQuery(rawQuery, options = {}) {
  const query = String(rawQuery ?? '').trim();
  const mode = options.mode || currentMode();
  const scenario = options.scenario || (options.scenarioId ? getScenario(options.scenarioId) : null);
  if (!query) {
    setStatus('请输入检索内容（卡号，如 35）。');
    els.input.focus();
    return latestReport;
  }

  const myRun = ++runToken;
  abortController?.abort();
  const ac = new AbortController();
  abortController = ac;
  setMode(mode);
  activeScenarioId = scenario?.id ?? null;
  markActiveScenario(activeScenarioId);
  resetPanels();
  latestEagerCount = 0;

  const t0 = performance.now();
  setPhase('searching');
  els.submit.disabled = true;
  els.input.setAttribute('aria-busy', 'true');
  setStatus(`正在逐页读取索引并检索「${query}」（每页 ${PAGE_SIZE} 张，读到首个命中页即停）…`);

  let result = null;
  let imageStatuses = [];
  let error = null;
  let readableMs = null;

  try {
    if (mode === 'buggy') {
      // 对照复现：onPage 中立即把整页索引行（含缩略图）渲染出来。
      result = await retrieve({
        query,
        signal: ac.signal,
        fetchIndexPage: (page) => fetchIndexPage(page, ac.signal),
        onPage: (page, data) => {
          if (myRun !== runToken) return;
          renderEagerPage(page, data);
          latestEagerCount += data.entries.length;
          appendTraceChip(page);
        },
      });
      if (myRun !== runToken) return latestReport;
      renderTrace(result.pages, result.status === 'hit' ? result.hitPage : null);
      if (result.status === 'hit') {
        setStatus(`对照模式：命中卡号 ${result.hitCardNo}（0基第 ${result.hitPage} 页·页内 ${result.hitOrdinal} 号）。注意：此前各页整页缩略图已被浏览器下载。`);
        imageStatuses = await renderWindow(result);
        setPhase('ready');
      } else {
        renderEnd(result);
        setPhase('ended');
        setStatus(`对照模式：翻完 ${PAGE_COUNT} 个索引页仍无命中，检索结束。`);
      }
    } else {
      result = await retrieve({
        query,
        signal: ac.signal,
        fetchIndexPage: (page) => fetchIndexPage(page, ac.signal),
        onPage: (page) => appendTraceChip(page),
      });
      if (myRun !== runToken) return latestReport;
      renderTrace(result.pages, result.status === 'hit' ? result.hitPage : null);

      if (result.status === 'hit') {
        const endDesc = result.successor
          ? `窗口显示命中项 ${result.hitCardNo} 与同页直接后继 ${result.successor.cardNo}（共 ${result.visibleCount} 张）。`
          : `命中位于本页页末（页内第 ${result.hitOrdinal} 号），同页无直接后继，仅显示 ${result.hitCardNo} 一张。`;
        setStatus(`已在 0 基第 ${result.hitPage} 页找到首个命中（页内 ${result.hitOrdinal} 号，卡号 ${result.hitCardNo}），索引停止于该页。${endDesc}`);
        imageStatuses = await renderWindow(result);
        readableMs = Math.round(performance.now() - t0);
        setPhase('ready');
      } else {
        renderEnd(result);
        readableMs = Math.round(performance.now() - t0);
        setPhase('ended');
        setStatus(`无命中：已读完全部 ${result.pages.length} 个索引页，明确结束，未下载任何缩略图。`);
      }
    }
  } catch (err) {
    if (err?.name === 'AbortError' || myRun !== runToken) return latestReport;
    error = err;
    setPhase('error');
    setStatus(`检索出错：${err?.message || err}`);
  } finally {
    if (myRun === runToken) {
      els.submit.disabled = false;
      els.input.removeAttribute('aria-busy');
    }
  }

  const report = buildReport({ mode, query, scenario, result, imageStatuses, t0, readableMs, error });
  return report;
}

function appendTraceChip(page) {
  if (els.trace.querySelector(`[data-page="${page}"]`)) return;
  const chip = document.createElement('span');
  chip.className = 'trace-chip';
  chip.dataset.page = String(page);
  chip.textContent = `页 ${page}`;
  els.trace.appendChild(chip);
}

function markActiveScenario(id) {
  els.scenarioBar.querySelectorAll('.scenario-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.scenarioId === id);
  });
}

/* ---------------- 场景按钮与初始化 ---------------- */

function buildScenarioButtons() {
  for (const sc of SCENARIOS) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'scenario-btn';
    btn.dataset.scenarioId = sc.id;
    btn.dataset.group = sc.group;
    btn.textContent = sc.label;
    btn.title = sc.expect.note || sc.label;
    btn.addEventListener('click', () => {
      els.input.value = sc.query;
      runQuery(sc.query, { scenario: sc, mode: currentMode() });
    });
    els.scenarioBar.appendChild(btn);
  }
}

async function checkServerBadge() {
  try {
    const res = await fetch('__health', { cache: 'no-store' });
    if (res.ok) {
      const h = await res.json();
      els.serverBadge.textContent = `Node 本地服务已连接 · ${h.pageCount} 索引页 · 缩略图 ${h.thumbBytes}B`;
      els.serverBadge.classList.add('ok');
    } else {
      throw new Error('bad status');
    }
  } catch {
    els.serverBadge.textContent = '静态模式：索引取内置目录（计数核验请用 node server.js）';
    els.serverBadge.classList.add('bad');
  }
}

function initFromUrl() {
  const params = new URLSearchParams(location.search);
  const modeParam = params.get('mode');
  if (modeParam === 'buggy' || modeParam === 'correct') setMode(modeParam);
  const scenarioId = params.get('scenario');
  const qParam = params.get('q');
  if (scenarioId) {
    const sc = getScenario(scenarioId);
    if (sc) {
      els.input.value = sc.query;
      // 等一帧让模块/样式就绪后自动运行，便于无头浏览器与静态核验。
      setTimeout(() => runQuery(sc.query, { scenario: sc, mode: currentMode() }), 60);
      return;
    }
  }
  if (qParam) {
    els.input.value = qParam;
    setTimeout(() => runQuery(qParam, { mode: currentMode() }), 60);
  }
}

els.form.addEventListener('submit', (ev) => {
  ev.preventDefault();
  const q = els.input.value.trim();
  runQuery(q, { mode: currentMode() });
});

els.modeSelect.addEventListener('change', () => {
  setMode(currentMode());
  els.modeHint.textContent = currentMode() === 'buggy'
    ? '该模式会真实下载整页落选缩略图，仅用于对照测试。'
    : '只请求可见窗口的缩略图，计数应与可见张数相等。';
});

// 供 CDP / 控制台 / 外部核验脚本驱动。
window.__swatch = Object.freeze({
  runQuery,
  getReport: () => latestReport,
  scenarios: SCENARIOS,
  matchesEntry,
});

buildScenarioButtons();
setMode('correct');
els.modeHint.textContent = '只请求可见窗口的缩略图，计数应与可见张数相等。';
checkServerBadge();
initFromUrl();
