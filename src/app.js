// src/app.js
// 主入口页面的 UI 装配：把 cache-box 编排结果渲染为卡片、样例对照表与审计日志。
// 所有用户可见文本均为中文；数据全部来自 src/fixtures.js 的合成清单。

import { getBrowserBox } from './cache-box.js';
import {
  NAMESPACES,
  SAMPLE_NAMESPACE_IDS,
  SAMPLE_SHARED_PATH,
  REVIEW_NAMESPACE_ID,
  manifestByteSize,
  getNamespace,
} from './fixtures.js';

// 仅在浏览器环境检测通过后创建（Node 测试只导入 fixtures/cache-box 的工厂）。
let box = null;
const $ = (id) => document.getElementById(id);

const els = {
  bootChip: $('chip-boot'),
  bootText: $('boot-text'),
  secureChip: $('chip-secure'),
  secureText: $('secure-text'),
  originText: $('origin-text'),
  keysText: $('keys-text'),
  exitChip: $('chip-exit'),
  exitText: $('exit-text'),
  banner: $('result-banner'),
  sampleTbody: $('sample-tbody'),
  nsGrid: $('ns-grid'),
  auditLog: $('audit-log'),
  btnSeed: $('btn-seed'),
  btnVerify: $('btn-verify'),
  btnExit: $('btn-exit'),
  btnReset: $('btn-reset'),
};

let busy = false;
let exitDoneInSession = false;
// 'idle' = 尚未退场；'done' = 已完成退场（用于样例表“退场后状态”措辞）。
let exitPhase = 'idle';
let lastReport = null;

function shortHash(hash) {
  return hash ? hash.slice(0, 16) : '—';
}

function setChip(chip, textEl, state, text) {
  chip.dataset.state = state;
  textEl.textContent = text;
}

function showBanner(kind, html) {
  els.banner.className = `result-banner show ${kind}`;
  els.banner.innerHTML = html;
}

function hideBanner() {
  els.banner.className = 'result-banner';
  els.banner.textContent = '';
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function firstLineOf(nsId, path) {
  const ns = getNamespace(nsId);
  const entry = ns?.entries.find((e) => e.path === path);
  if (!entry) return '—';
  if (entry.kind === 'bytes') return `（二进制 ${entry.bytes.length} 字节）`;
  return entry.text.split('\n')[0];
}

function entryStateView(result) {
  if (!result) return { cls: 'pending', label: '⏳ 待核验', hash: '' };
  if (!result.readable) {
    const reason = result.reason === 'namespace-absent'
      ? '命名空间已删除'
      : result.reason === 'url-miss' ? 'URL 未命中' : result.reason;
    return { cls: 'miss', label: `✗ 不可读（${reason}）`, hash: `期望 ${shortHash(result.expectedSha256)}` };
  }
  if (result.byteExact) {
    return { cls: 'ok', label: `✓ 原字节一致 · ${result.length} B`, hash: result.sha256 };
  }
  return { cls: 'miss', label: `✗ 字节不一致（${result.length}/${result.expectedLength} B）`, hash: `实际 ${shortHash(result.sha256)} / 期望 ${shortHash(result.expectedSha256)}` };
}

function pill(kind, text) {
  if (kind === 'ok') return `<span class="pill ok">${escapeHtml(text)}</span>`;
  if (kind === 'no') return `<span class="pill no">${escapeHtml(text)}</span>`;
  if (kind === 'warn') return `<span class="pill" style="background:var(--warn-soft);color:var(--warn)">${escapeHtml(text)}</span>`;
  return `<span class="pill" style="background:#e2e8f0;color:#475569">${escapeHtml(text)}</span>`;
}

function renderSampleTable(report) {
  const byNs = new Map((report?.namespaces ?? []).map((n) => [n.id, n]));
  const rows = SAMPLE_NAMESPACE_IDS.map((nsId) => {
    const nsReport = byNs.get(nsId);
    const entryResult = nsReport?.entries.find((e) => e.path === SAMPLE_SHARED_PATH) ?? null;
    const view = entryStateView(entryResult);
    let statusPill;
    if (view.cls === 'miss') {
      statusPill = pill('no', exitPhase === 'done' ? '退场后不可读' : '当前不可读');
    } else if (view.cls === 'ok') {
      if (nsId === REVIEW_NAMESPACE_ID) {
        statusPill = exitPhase === 'done'
          ? pill('no', '退场后不可读')
          : pill('warn', '当前可读 · 退场目标');
      } else {
        statusPill = exitPhase === 'done'
          ? pill('ok', '退场后仍原字节可读')
          : pill('ok', '当前原字节可读');
      }
    } else {
      statusPill = pill('muted', '待核验');
    }
    return `
      <tr>
        <td class="mono"><strong>${escapeHtml(nsId)}</strong><br><span style="color:var(--ink-soft);font-size:12px">${escapeHtml(getNamespace(nsId)?.title ?? '')}</span></td>
        <td class="mono">${escapeHtml(SAMPLE_SHARED_PATH)}</td>
        <td>${escapeHtml(firstLineOf(nsId, SAMPLE_SHARED_PATH))}</td>
        <td class="mono">${escapeHtml(shortHash(entryResult?.sha256 ?? entryResult?.expectedSha256))}</td>
        <td>${statusPill}</td>
      </tr>`;
  });
  els.sampleTbody.innerHTML = rows.join('');
}

function renderCard(nsReport) {
  const meta = getNamespace(nsReport.id);
  const size = manifestByteSize([meta]);
  const exactCount = nsReport.entries.filter((e) => e.readable && e.byteExact).length;
  const missingCount = nsReport.entries.filter((e) => !e.readable).length;
  const card = document.createElement('article');
  card.className = 'ns-card' + (nsReport.id === REVIEW_NAMESPACE_ID ? ' is-target' : '') + (!nsReport.present ? ' is-gone' : '');
  card.dataset.ns = nsReport.id;

  const roleBadge = meta?.roleLabel ?? nsReport.role ?? '';
  const presenceBadge = nsReport.present
    ? '<span class="badge present">缓存存在</span>'
    : '<span class="badge absent">命名空间已删除</span>';

  const items = nsReport.entries.map((entry) => {
    const view = entryStateView(entry);
    return `
      <li class="url-item" data-path="${escapeHtml(entry.path)}">
        <span class="url-path">${escapeHtml(entry.path)}</span>
        <span class="url-state ${view.cls}">${escapeHtml(view.label)}</span>
        <span class="url-hash">${view.hash ? escapeHtml(view.hash) : ''}</span>
      </li>`;
  }).join('');

  card.innerHTML = `
    <div class="ns-head">
      <div class="row1">
        <span class="ns-id">${escapeHtml(nsReport.id)}</span>
        <span style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">
          <span class="badge ${meta?.role === 'review' ? 'target' : meta?.role === 'lookalike' ? 'look' : 'keep'}">${escapeHtml(roleBadge)}</span>
          ${presenceBadge}
        </span>
      </div>
      <div class="ns-title">${escapeHtml(nsReport.title ?? meta?.title ?? nsReport.id)}</div>
      <p class="ns-desc">${escapeHtml(meta?.description ?? '')}</p>
    </div>
    <div class="ns-meta">
      <span>URL：${nsReport.entries.length} 个</span>
      <span>合成正文：${size.bytes} 字节</span>
      <span>原字节一致：${exactCount}/${nsReport.entries.length}${missingCount ? ` · 不可读 ${missingCount}` : ''}</span>
    </div>
    <ul class="url-list">${items}</ul>
    <div class="ns-foot">
      <span>${nsReport.present ? '按命名空间作用域读取，不跨命名空间串字节' : '已无此 Cache 命名空间（未调用 open 复活）'}</span>
      <button class="btn btn-ghost" type="button" data-verify-ns="${escapeHtml(nsReport.id)}" style="padding:6px 10px;font-size:12.5px">重读核验</button>
    </div>`;
  return card;
}

function renderCards(report) {
  if (!report) {
    els.nsGrid.innerHTML = NAMESPACES.map((ns) => {
      const pending = {
        id: ns.id, title: ns.title, role: ns.role, present: true,
        entries: ns.entries.map((e) => ({ path: e.path, readable: false })),
      };
      return renderCard(pending).outerHTML;
    }).join('');
    return;
  }
  els.nsGrid.replaceChildren(...report.namespaces.map(renderCard));
}

function renderAudit() {
  const audit = box.getAudit();
  if (audit.events.length === 0) {
    els.auditLog.textContent = '（暂无操作）';
    return;
  }
  els.auditLog.replaceChildren();
  for (const ev of audit.events) {
    const line = document.createElement('div');
    const cls = ev.type === 'cache-delete' ? 'ev-del'
      : ev.type === 'seed-namespace' || ev.type === 'seed-all' ? 'ev-seed'
      : ev.type === 'verify-all' ? 'ev-ok'
      : ev.type === 'exit-skip' ? 'ev-skip' : '';
    line.className = cls;
    const target = ev.target ? ` [${ev.target}]` : '';
    const result = ev.result !== undefined ? ` result=${String(ev.result)}` : '';
    line.textContent = `#${String(ev.seq).padStart(3, '0')} ${ev.at}  ${ev.type}${target}${result}  ${ev.detail ?? ''}`;
    els.auditLog.appendChild(line);
  }
  els.auditLog.scrollTop = els.auditLog.scrollHeight;
}

async function refreshKeysChip() {
  try {
    const snap = await box.snapshot();
    setChip(els.keysText.parentElement, els.keysText, snap.keys.length ? 'ok' : 'warn',
      `缓存命名空间：${snap.keys.length} 个（${snap.keys.join(', ') || '无'}）`);
    return snap;
  } catch (err) {
    setChip(els.keysText.parentElement, els.keysText, 'bad', `缓存枚举失败：${err.message}`);
    return null;
  }
}

function renderBootChip() {
  if (!lastReport) {
    setChip(els.bootChip, els.bootText, 'ok', '启动完成');
    return;
  }
  const present = lastReport.namespaces.filter((n) => n.present).length;
  if (exitPhase === 'done') {
    setChip(els.bootChip, els.bootText, 'ok', `就绪：${present} 个命名空间在场 · 退场已完成`);
  } else {
    setChip(els.bootChip, els.bootText, 'ok', `就绪：${lastReport.namespaces.length} 个命名空间 / ${lastReport.total} 个合成 URL`);
  }
}

function setBusy(isBusy, label) {
  busy = isBusy;
  for (const btn of [els.btnSeed, els.btnVerify, els.btnReset]) btn.disabled = isBusy;
  els.btnExit.disabled = isBusy || exitDoneInSession;
  if (label) setChip(els.bootChip, els.bootText, 'busy', label);
}

async function refreshAll() {
  const report = await box.verifyAll();
  lastReport = report;
  renderCards(report);
  renderSampleTable(report);
  renderAudit();
  await refreshKeysChip();
  return report;
}

function publishAppState(extra = {}) {
  window.__APP_STATE__ = {
    booted: true,
    exitDoneInSession,
    busy,
    keys: [...(window.__APP_STATE__?.keys ?? [])],
    ...extra,
  };
  document.body.dataset.boot = 'ready';
}

async function handleSeed() {
  if (busy) return;
  hideBanner();
  setBusy(true, '正在写入合成缓存…');
  try {
    await box.seedAll();
    const report = await refreshAll();
    showBanner('pass', `装载完成：${report.namespaces.length} 个命名空间、${report.total} 个 URL 已写入；当前 ${report.byteExactCount}/${report.total} 个 URL 与合成字节逐字节一致。`);
  } catch (err) {
    showBanner('fail', `装载失败：${escapeHtml(err.message)}`);
  } finally {
    setBusy(false);
    renderBootChip();
    publishAppState();
  }
}

async function handleVerify() {
  if (busy) return;
  hideBanner();
  setBusy(true, '正在逐字节核验…');
  try {
    const report = await refreshAll();
    if (report.allByteExact) {
      showBanner('pass', `核验通过：全部 ${report.total} 个 URL 在各自命名空间内均可读，SHA-256 与合成清单完全一致。`);
    } else {
      showBanner('fail', `核验发现异常：一致 ${report.byteExactCount}，不可读 ${report.unreadableCount}，不一致 ${report.mismatchCount}。`);
    }
  } catch (err) {
    showBanner('fail', `核验失败：${escapeHtml(err.message)}`);
  } finally {
    setBusy(false);
    renderBootChip();
    publishAppState();
  }
}

async function handleExit() {
  if (busy || exitDoneInSession) return;
  hideBanner();
  setBusy(true, '正在执行退场（一次命名空间删除）…');
  setChip(els.exitChip, els.exitText, 'busy', '退场状态：执行中…');
  document.body.dataset.exit = 'busy';
  try {
    const result = await box.exitReviewPackage();
    const outcome = await box.verifyExitOutcome();
    exitPhase = outcome.ok ? 'done' : 'idle';
    lastReport = outcome.report;
    renderCards(outcome.report);
    renderSampleTable(outcome.report);
    renderAudit();
    await refreshKeysChip();

    if (result.alreadyExited) {
      exitDoneInSession = true;
      setChip(els.exitChip, els.exitText, 'ok', '退场状态：此前已完成（本次 0 次删除）');
      showBanner('pass', '检测到评议包命名空间已处于退场状态；本次退场未再调用删除操作，幸存命名空间核验全部原字节一致。');
    } else if (outcome.ok) {
      exitDoneInSession = true;
      const targetCount = outcome.report.namespaces.find((n) => n.id === REVIEW_NAMESPACE_ID)?.entries.length ?? 0;
      const survivorUrls = outcome.report.namespaces
        .filter((n) => n.id !== REVIEW_NAMESPACE_ID)
        .reduce((sum, n) => sum + n.entries.length, 0);
      setChip(els.exitChip, els.exitText, 'ok', '退场状态：完成（原生 delete 1 次）');
      showBanner('pass', [
        `<strong>退场核验通过。</strong>`,
        `本次退场仅调用 <code>caches.delete("${REVIEW_NAMESPACE_ID}")</code> 一次（返回 ${result.deleted ? 'true' : 'false'}）；`,
        `<code>${REVIEW_NAMESPACE_ID}</code> 命名空间已不存在，其 ${targetCount} 个 URL 全部不可读。`,
        `其余 ${outcome.report.namespaces.length - 1} 个命名空间（${outcome.survivorNamespaces?.join('、') ?? 'ex-public / ex-public-2025 / ex-stafford'}）共 ${survivorUrls} 个 URL 仍逐个返回原字节。`,
      ].join(' '));
      document.body.dataset.exit = 'done';
    } else {
      setChip(els.exitChip, els.exitText, 'bad', '退场状态：核验未通过');
      showBanner('fail', `退场后核验未通过：目标命名空间存在=${outcome.targetNamespaceAbsent ? '否（正确）' : '是（异常）'}，目标全部不可读=${outcome.targetAllUnreadable}，幸存全部一致=${outcome.survivorsAllExact}。详见卡片。`);
      document.body.dataset.exit = 'failed';
    }
    publishAppState({ exitDone: outcome.ok });
  } catch (err) {
    setChip(els.exitChip, els.exitText, 'bad', `退场状态：异常（${err.message}）`);
    showBanner('fail', `退场执行异常：${escapeHtml(err.message)}`);
    document.body.dataset.exit = 'error';
  } finally {
    setBusy(false);
    els.btnExit.disabled = exitDoneInSession; // 成功后同一会话禁用；失败可重试
    renderBootChip();
    publishAppState({ exitDone: exitDoneInSession });
  }
}

async function handleReset() {
  if (busy) return;
  hideBanner();
  setBusy(true, '正在重新装载合成演示数据…');
  try {
    await box.resetDemo();
    exitDoneInSession = false;
    exitPhase = 'idle';
    document.body.dataset.exit = 'idle';
    setChip(els.exitChip, els.exitText, 'busy', '退场状态：未执行（已重置）');
    const report = await refreshAll();
    showBanner('pass', `演示数据已重新写入（仅 cache.put，未调用任何删除）：${report.total} 个 URL 恢复原字节；现在可以再次演练退场。`);
  } catch (err) {
    showBanner('fail', `重置失败：${escapeHtml(err.message)}`);
  } finally {
    setBusy(false);
    els.btnExit.disabled = false;
    renderBootChip();
    publishAppState();
  }
}

async function handleReverifyNamespace(nsId, button) {
  if (busy) return;
  button.disabled = true;
  try {
    const nsMeta = getNamespace(nsId);
    const results = [];
    for (const entry of nsMeta.entries) results.push(await box.readEntry(nsId, entry));
    const nsReport = {
      id: nsId,
      title: nsMeta.title,
      role: nsMeta.role,
      present: await box.hasNamespace(nsId),
      entries: results,
    };
    const card = els.nsGrid.querySelector(`.ns-card[data-ns="${CSS.escape(nsId)}"]`);
    if (card) card.replaceWith(renderCard(nsReport));
    renderSampleTable(await box.verifyAll());
    renderAudit();
  } catch (err) {
    showBanner('fail', `重读核验 ${nsId} 失败：${escapeHtml(err.message)}`);
  } finally {
    button.disabled = false;
  }
}

function bindEvents() {
  els.btnSeed.addEventListener('click', handleSeed);
  els.btnVerify.addEventListener('click', handleVerify);
  els.btnExit.addEventListener('click', handleExit);
  els.btnReset.addEventListener('click', handleReset);
  els.nsGrid.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-verify-ns]');
    if (btn) handleReverifyNamespace(btn.dataset.verifyNs, btn);
  });
}

async function bootstrap() {
  // 环境检测
  const secure = typeof window.isSecureContext === 'boolean' ? window.isSecureContext : true;
  const hasCaches = typeof window.caches !== 'undefined';
  const hasSubtle = typeof window.crypto?.subtle !== 'undefined';
  setChip(els.secureChip, els.secureText, secure && hasCaches && hasSubtle ? 'ok' : 'bad',
    `安全上下文 / Cache API / WebCrypto：${secure && hasCaches && hasSubtle ? '可用' : '不可用（请用 http://localhost 静态服务打开）'}`);
  els.originText.textContent = `origin：${window.location.origin}`;

  if (!hasCaches || !hasSubtle) {
    setChip(els.bootChip, els.bootText, 'bad', '环境不满足');
    showBanner('fail', '当前页面缺少 Cache Storage 或 crypto.subtle。请运行 <code>python3 scripts/serve.py</code> 后通过 http://localhost:8123/ 打开，不要直接双击 file:// 文件。');
    return;
  }

  box = getBrowserBox();

  renderCards(null);
  renderSampleTable(null);
  bindEvents();
  setChip(els.bootChip, els.bootText, 'busy', '正在装载合成缓存…');

  try {
    const bootInfo = await box.boot();
    exitPhase = bootInfo.staffExited ? 'done' : 'idle';
    exitDoneInSession = bootInfo.staffExited;
    const report = await refreshAll();

    if (bootInfo.staffExited) {
      document.body.dataset.exit = 'done';
      els.btnExit.disabled = true;
      renderBootChip();
      setChip(els.exitChip, els.exitText, 'ok', '退场状态：已完成（持久标记）');
      const target = report.namespaces.find((n) => n.id === REVIEW_NAMESPACE_ID);
      showBanner('pass', `检测到此前的退场标记：启动时未重新装载 <code>${REVIEW_NAMESPACE_ID}</code>；该命名空间当前${target?.present ? '仍存在（异常）' : '不存在'}，其余命名空间 ${report.byteExactCount}/${report.total} URL 原字节一致。可点击「重新装载演示数据」再次演练。`);
    } else {
      document.body.dataset.exit = 'idle';
      renderBootChip();
      setChip(els.exitChip, els.exitText, 'busy', '退场状态：未执行');
    }
    publishAppState({ keys: await box.listNamespaceKeys() });
    // 暴露给自动化核验脚本与浏览器测试使用的稳定入口。
    window.CacheBox = Object.assign(box, { ready: Promise.resolve(bootInfo) });
  } catch (err) {
    setChip(els.bootChip, els.bootText, 'bad', `启动失败：${err.message}`);
    showBanner('fail', `启动失败：${escapeHtml(err.message)}`);
    window.__APP_STATE__ = { booted: false, error: String(err) };
  }
}

// 供 CDP 核验脚本等待的就绪钩子（window.CacheBox 在成功后挂载）。
window.__cacheBoxReady = bootstrap();
