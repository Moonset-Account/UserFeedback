/**
 * 发布预检台浏览器入口逻辑（薄 UI 层）。
 * 解析/核验/清点全部复用 src/core 中的环境无关引擎；本文件只负责 DOM 渲染与交互。
 * 所有请求经 createBrowserHttpAdapter（credentials:'omit'）发往当前静态服务所在的 localhost。
 */
import { runProfile } from '../core/engine.mjs';
import { createBrowserHttpAdapter } from '../core/http-adapter.mjs';
import { resolveReference } from '../core/resolve.mjs';

const CONFIG_URL = new URL('samples/precheck.config.json', document.baseURI || window.location.href).toString();
const http = createBrowserHttpAdapter();

const $ = (id) => document.getElementById(id);

let config = null;
let lastReport = null;
let resourceFilter = 'all';

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function statusClass(status) {
  const n = Number(status || 0);
  if (n >= 200 && n < 300) return 'status-2xx';
  if (n === 0) return 'status-0';
  return 'status-4xx';
}

function statusBadge(status) {
  if (!status) return '<span class="badge error">无响应</span>';
  const cls = status >= 200 && status < 300 ? 'ok' : 'error';
  return `<span class="badge ${cls}">HTTP ${esc(status)}</span>`;
}

function codeBadge(code) {
  const errorCodes = new Set([
    'ENTRY_UNREACHABLE', 'REF_BROKEN', 'CONTENT_MISMATCH', 'CONTENT_MARKER_MISSING',
    'FORBIDDEN_LOCATOR_PACKAGE', 'FORBIDDEN_EXPERIMENT', 'FORBIDDEN_RESOURCE',
    'EXTERNAL_REFERENCE_BLOCKED',
  ]);
  return `<span class="badge ${errorCodes.has(code) ? 'error' : 'warning'}">${esc(code)}</span>`;
}

function logLine(message, kind = '') {
  const box = $('log-box');
  if (box.dataset.ready !== '1') {
    box.textContent = '';
    box.dataset.ready = '1';
  }
  const line = document.createElement('div');
  if (kind === 'ok') line.className = 'log-ok';
  line.textContent = `[${new Date().toLocaleTimeString('zh-CN', { hour12: false })}] ${message}`;
  box.appendChild(line);
  box.scrollTop = box.scrollHeight;
}

async function loadConfig() {
  const res = await fetch(CONFIG_URL, { credentials: 'omit', cache: 'no-store' });
  if (!res.ok) throw new Error(`配置请求失败：HTTP ${res.status} ${CONFIG_URL}`);
  return await res.json();
}

function renderScenarioMapping(cfg) {
  const m = cfg.scenarioMapping || {};
  const items = [
    ['子站 A', m.siteA],
    ['子站 B', m.siteB],
    ['相同业务组件', m.sameComponent],
  ];
  const absent = Array.isArray(m.fourAbsentButDownloadable) ? m.fourAbsentButDownloadable : [];
  $('scenario-mapping').innerHTML = `
    <dl class="kv">
      ${items.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v || '')}</dd>`).join('')}
      <dt>题面四个越界资源</dt>
      <dd><ul style="margin:4px 0;padding-left:18px">${absent.map((p) => `<li class="mono">${esc(p)}</li>`).join('')}</ul></dd>
    </dl>`;
}

function populateProfileSelect(cfg) {
  const select = $('profile-select');
  select.innerHTML = Object.values(cfg.profiles)
    .map((p) => `<option value="${esc(p.id)}">${esc(p.title || p.id)}</option>`)
    .join('');
  select.value = 'release-bad';
}

function setRunning(running) {
  $('run-btn').disabled = running;
  $('run-btn').innerHTML = running ? '<span class="spinner"></span>预检运行中…' : '运行预检';
  $('export-btn').disabled = running || !lastReport;
  $('run-status').textContent = running ? '正在通过本地 HTTP 逐个核验…' : '';
}

function renderVerdict(report) {
  const el = $('verdict');
  el.classList.remove('hidden', 'pass', 'fail', 'warn');
  const c = report.counts;
  if (report.ok) {
    el.classList.add('pass');
    el.innerHTML = `
      <h2>✅ 预检通过：${esc(report.profileTitle)}</h2>
      <div class="vsub">发布根 <span class="path">${esc(report.releaseRoot)}</span> · 用时 ${report.elapsedMs}ms</div>
      <div class="chips">
        <span class="chip ok"><b>${c.errors}</b> 错误</span>
        <span class="chip warn"><b>${c.warnings}</b> 警告</span>
        <span class="chip"><b>${c.pagesCrawled}</b> 入口页面</span>
        <span class="chip"><b>${c.assetsChecked}</b> 引用资源</span>
        <span class="chip"><b>${c.inventoryFiles}</b> 目录文件</span>
        <span class="chip"><b>${c.forbiddenTargets}</b> 负向探针</span>
      </div>`;
  } else {
    el.classList.add('fail');
    el.innerHTML = `
      <h2>❌ 预检未通过：发现 ${c.errors} 项错误${c.warnings ? `、${c.warnings} 项警告` : ''}</h2>
      <div class="vsub">${esc(report.profileTitle)}<br>发布根 <span class="path">${esc(report.releaseRoot)}</span> · 用时 ${report.elapsedMs}ms</div>
      <div class="chips">
        <span class="chip err"><b>${c.errors}</b> 错误</span>
        <span class="chip warn"><b>${c.warnings}</b> 警告</span>
        <span class="chip"><b>${c.pagesCrawled}</b> 入口页面</span>
        <span class="chip"><b>${c.assetsChecked}</b> 引用资源</span>
        <span class="chip"><b>${c.inventoryFiles}</b> 目录文件</span>
        <span class="chip"><b>${c.forbiddenTargets}</b> 负向探针</span>
      </div>`;
  }
}

function renderFindings(report) {
  $('findings-count').textContent = String(report.findings.length);
  const box = $('findings-list');
  if (report.findings.length === 0) {
    box.innerHTML = '<div class="empty-ok">✅ 未发现越界、断链、串站或不可达文件；所有可见入口引用均核验通过。</div>';
    return;
  }
  box.innerHTML = report.findings.map((f) => `
    <div class="finding ${f.severity === 'error' ? 'error' : 'warning'}">
      <div class="fhead">
        ${codeBadge(f.code)}
        <span class="badge ${f.severity === 'error' ? 'error' : 'warning'}">${f.severity === 'error' ? '错误' : '警告'}</span>
        <span class="fcode">${esc(f.id)}</span>
        ${f.siteId ? `<span class="token">站点 ${esc(f.siteId)}</span>` : ''}
        ${f.relPath ? `<span class="path">${esc(f.relPath)}</span>` : ''}
      </div>
      <p class="fmsg">${esc(f.message)}</p>
      ${f.url ? `<div class="small" style="margin-top:6px">URL：<span class="mono">${esc(f.url)}</span></div>` : ''}
    </div>`).join('');
}

function renderSites(report) {
  const box = $('sites-list');
  box.innerHTML = report.pageReports.map((page) => {
    const site = report.sites.find((s) => s.id === page.siteId) || { token: page.siteId, label: page.siteId, dir: '' };
    const rows = page.refs.map((r) => `
      <tr>
        <td><span class="badge neutral">${esc(r.tag)}${r.attr ? `[${esc(r.attr)}]` : ''}</span></td>
        <td class="mono">${esc(r.rawRef)}</td>
        <td class="mono">${esc(r.relPath)}</td>
        <td><span class="badge info">${esc(r.kind)}</span>${r.query ? `<div class="small">query: ${esc(r.query)}</div>` : ''}${r.hash ? `<div class="small">hash: ${esc(r.hash)}</div>` : ''}</td>
        <td>${r.ownerSiteId ? `<span class="token">${esc(r.ownerSiteId)}</span>` : '<span class="small">共享/根</span>'}</td>
      </tr>`).join('');
    return `
    <div class="site-card">
      <h3><span class="token">${esc(site.id)}</span> ${esc(site.label || site.id)}
        <span class="small">期望内容标识 @site:${esc(site.token)}</span>
        ${statusBadge(page.status)}
        <span class="small">${esc(page.title || '（无 title）')} · 解析引用 ${page.refCount} 条</span>
      </h3>
      <div class="small" style="margin-bottom:6px">入口：<span class="path">${esc(page.relPath)}</span> → <span class="mono">${esc(page.url)}</span></div>
      <details>
        <summary class="small">查看逐条引用解析（相对目录 / 查询串 / 页内标记）</summary>
        <div style="overflow-x:auto">
        <table class="grid">
          <thead><tr><th>标签</th><th>原始引用</th><th>解析后相对路径</th><th>形态与剥离信息</th><th>归属</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="5" class="small">无引用</td></tr>'}</tbody>
        </table>
        </div>
      </details>
    </div>`;
  }).join('');
}

function renderResources(report) {
  const tbody = $('resources-tbody');
  const records = report.resources;
  const filtered = records.filter((r) => {
    if (resourceFilter === 'error') return r.status === 0 || r.status >= 400;
    if (resourceFilter === 'page') return r.kind === 'page';
    if (resourceFilter === 'asset') return r.kind === 'asset';
    return true;
  });
  $('resource-filter-info').textContent = `显示 ${filtered.length} / ${records.length} 条`;
  tbody.innerHTML = filtered.map((r) => {
    const stampHtml = (r.stamps || []).length
      ? r.stamps.map((s) => `<span class="badge ${r.siteId && s !== (report.sites.find((x) => x.id === r.siteId)?.token) ? 'error' : 'ok'}">@site:${esc(s)}</span>`).join(' ')
      : '<span class="small">—</span>';
    return `
    <tr>
      <td>${r.siteId ? `<span class="token">${esc(r.siteId)}</span>` : '<span class="small">—</span>'}</td>
      <td><span class="badge neutral">${esc(r.kind)}</span>${r.tag ? `<div class="small">${esc(r.tag)}</div>` : ''}</td>
      <td class="mono">${esc(r.relPath || r.url || '')}${r.rawRef && r.rawRef !== r.relPath ? `<div class="small">原始：${esc(r.rawRef)}</div>` : ''}</td>
      <td class="status-cell ${statusClass(r.status)}">${r.status || '—'}</td>
      <td>${r.bytes || 0}</td>
      <td>${r.ms ?? '—'}ms</td>
      <td>${stampHtml}</td>
      <td class="small">${esc((r.contentType || '').split(';')[0])}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="8" class="small">无记录</td></tr>';
}

function renderInventory(report) {
  const byRel = new Map();
  for (const r of report.resources) if (r.relPath) byRel.set(r.relPath, r);
  const forbiddenByRel = new Map();
  for (const c of report.forbiddenChecks || []) forbiddenByRel.set(c.relPath, c);

  const tbody = $('inventory-tbody');
  tbody.innerHTML = report.inventory.map((row) => {
    const probe = forbiddenByRel.get(row.relPath);
    const rec = byRel.get(row.relPath);
    let result;
    if (probe) {
      result = probe.downloadable
        ? `${statusBadge(probe.status)} <span class="badge error">仍可下载</span>`
        : `${statusBadge(probe.status)} <span class="badge ok">不可下载</span>`;
    } else if (rec) {
      result = `${statusBadge(rec.status)} <span class="small">${rec.kind === 'page' ? '入口页面' : '引用资源'}</span>`;
    } else {
      result = '<span class="badge warning">未发起引用核验</span>';
    }
    return `
    <tr>
      <td class="mono">${esc(row.relPath)}</td>
      <td>${row.ownerSiteId ? `<span class="token">${esc(row.ownerSiteId)}</span>` : '<span class="small">shared/根</span>'}</td>
      <td>${row.reachable ? '<span class="badge ok">可达</span>' : '<span class="badge warning">不在引用闭包</span>'}</td>
      <td>${result}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="4" class="small">目录清单为空（或服务器不提供目录索引）。</td></tr>';

  // 负向探针表（含整改目录中应 404 的缺席路径）
  let probePanel = $('probes-panel');
  if (!probePanel) {
    probePanel = document.createElement('div');
    probePanel.id = 'probes-panel';
    probePanel.style.marginTop = '16px';
    $('inventory-panel').appendChild(probePanel);
  }
  const probes = report.forbiddenChecks || [];
  probePanel.innerHTML = `
    <h3>应缺席资源逐个 GET（内部定位包 / 未启用试验件）</h3>
    <div style="overflow-x:auto">
    <table class="grid">
      <thead><tr><th>类别</th><th>路径</th><th>HTTP</th><th>字节</th><th>结论</th><th>发现来源</th></tr></thead>
      <tbody>
        ${probes.map((p) => `<tr>
          <td>${codeBadge(p.code)}</td>
          <td class="mono">${esc(p.relPath)}</td>
          <td class="status-cell ${statusClass(p.status)}">${p.status || '无响应'}</td>
          <td>${p.bytes || 0}</td>
          <td>${p.downloadable ? '<span class="badge error">可下载 → 越界</span>' : '<span class="badge ok">不可下载（符合预期）</span>'}</td>
          <td class="small">${esc(p.source || '')}</td>
        </tr>`).join('') || '<tr><td colspan="6" class="small">本 profile 未配置禁止类别/探针。</td></tr>'}
      </tbody>
    </table></div>`;
}

function renderReport(report) {
  renderVerdict(report);
  $('verdict').classList.remove('hidden');
  renderFindings(report);
  renderSites(report);
  renderResources(report);
  renderInventory(report);
  $('export-btn').disabled = false;
}

async function runSelected() {
  if (!config) return;
  const profileId = $('profile-select').value;
  const profile = config.profiles[profileId];
  if (!profile) return;
  $('log-box').textContent = '';
  $('log-box').dataset.ready = '0';
  setRunning(true);
  logLine(`加载 profile：${profileId}`);
  try {
    const report = await runProfile(profile, {
      configBaseUrl: CONFIG_URL,
      http,
      allowedHosts: config.originPolicy?.allowHosts || ['127.0.0.1', 'localhost'],
      onEvent: (e) => logLine(e.message),
    });
    lastReport = report;
    renderReport(report);
    const errN = report.counts.errors;
    logLine(`完成：${report.findings.length} 项发现（错误 ${report.counts.errors} / 警告 ${report.counts.warnings}），${report.elapsedMs}ms`, errN === 0 ? 'ok' : '');
    if (profile.expect) logLine(`配置期望：${JSON.stringify(profile.expect)}（详见 tests/run.mjs 与 scripts/verify.mjs 的断言）`);
  } catch (err) {
    logLine(`预检异常：${err && err.stack || err}`);
    $('verdict').classList.remove('hidden', 'pass');
    $('verdict').classList.add('fail');
    $('verdict').innerHTML = `<h2>⚠️ 预检执行异常</h2><div class="vsub">${esc(err && err.message || err)}</div>`;
  } finally {
    setRunning(false);
  }
}

function initSandboxDefaults() {
  $('sb-page').value = new URL('release-bad/alpha/pages/guide.html', CONFIG_URL).toString();
}

function sandboxResolveOnly() {
  const pageUrl = $('sb-page').value.trim();
  const ref = $('sb-ref').value.trim();
  const profileId = $('profile-select').value;
  const profile = config?.profiles[profileId];
  const roots = profile ? [new URL(`${profile.releaseRoot.replace(/\/?$/, '/')}`, CONFIG_URL).toString()] : [];
  try {
    const r = resolveReference({ pageUrl, ref, allowedRoots: roots, allowedHosts: config?.originPolicy?.allowHosts || ['127.0.0.1', 'localhost'] });
    $('sb-result').textContent = JSON.stringify(r, null, 2);
  } catch (err) {
    $('sb-result').textContent = `解析失败：${err.message}`;
  }
}

async function sandboxResolveAndFetch() {
  sandboxResolveOnly();
  const pageUrl = $('sb-page').value.trim();
  const ref = $('sb-ref').value.trim();
  const profileId = $('profile-select').value;
  const profile = config?.profiles[profileId];
  const roots = profile ? [new URL(`${profile.releaseRoot.replace(/\/?$/, '/')}`, CONFIG_URL).toString()] : [];
  const r = resolveReference({ pageUrl, ref, allowedRoots: roots, allowedHosts: config?.originPolicy?.allowHosts || ['127.0.0.1', 'localhost'] });
  if (!r.requestUrl) {
    $('sb-result').textContent = `该引用不会发起 HTTP 请求：kind=${r.kind}${r.blocked ? ` blocked=${r.blockReason}` : ''}`;
    return;
  }
  $('sb-result').textContent = `GET ${r.requestUrl} …`;
  try {
    const res = await http.get(r.requestUrl);
    $('sb-result').textContent = JSON.stringify({
      url: res.url, status: res.status, ok: res.ok, contentType: res.contentType,
      bytes: res.bytes, ms: res.ms, truncated: res.truncated,
      textPreview: (res.text || '').slice(0, 240),
    }, null, 2);
  } catch (err) {
    $('sb-result').textContent = `请求失败：${err.message}`;
  }
}

function exportReport() {
  if (!lastReport) return;
  const blob = new Blob([JSON.stringify(lastReport, null, 2)], { type: 'application/json;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `precheck-${lastReport.profileId}-${new Date().toISOString().replace(/[:.]/g, '-')}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  logLine('已导出报告 JSON（仅含本次本地合成核对结果，不含任何凭据或外部数据）');
}

function bindEvents() {
  $('run-btn').addEventListener('click', runSelected);
  $('export-btn').addEventListener('click', exportReport);
  $('profile-select').addEventListener('change', runSelected);
  $('sb-resolve').addEventListener('click', sandboxResolveOnly);
  $('sb-fetch').addEventListener('click', sandboxResolveAndFetch);
  document.querySelectorAll('.filter-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.filter-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      resourceFilter = btn.dataset.filter;
      if (lastReport) renderResources(lastReport);
    });
  });
}

async function init() {
  window.__precheckAppReady = true;
  if (window.__precheckBootWatch) clearTimeout(window.__precheckBootWatch);
  bindEvents();
  initSandboxDefaults();
  try {
    config = await loadConfig();
    renderScenarioMapping(config);
    populateProfileSelect(config);
    await runSelected();
  } catch (err) {
    $('boot-error').classList.remove('hidden');
    $('boot-error-msg').textContent = `${err && err.message || err}。请确认静态服务已在工作区根目录启动，且通过 http://127.0.0.1:<端口>/index.html 访问。`;
    $('scenario-mapping').textContent = '配置加载失败。';
  }
}

init();
