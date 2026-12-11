/**
 * reader.js —— 普通读者页逻辑。
 *
 * 隐私边界（题面硬性要求）：本模块只 import 公开的 src/core.js 段表与定位逻辑，
 * 不 import src/materials.js / src/replay.js，也不请求 /private/ 下的任何符号资料。
 * 页面底部的审计条直接读取 Resource Timing，如实统计 /private/ 响应数。
 */
import { RELEASES, normalizeRelease, routeAlert } from '../src/core.js';

const SHORT_LABEL = {
  guide: '无源',
  lead: '前段',
  fold: '折页',
  seal: '印章',
  body: '后段',
  footer: '页尾',
};

const TAG_CLASS = {
  guide: 'none',
  lead: 'region',
  fold: 'fold',
  seal: 'seal',
  body: 'region',
  footer: 'footer',
};

function currentReleaseKey() {
  const params = new URLSearchParams(window.location.search);
  const raw = params.get('release') ?? params.get('r') ?? 'old';
  const norm = normalizeRelease(raw);
  return norm.ok ? norm.key : null;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

function tagFor(segmentOrRow, labelOverride) {
  const id = segmentOrRow.segmentId ?? segmentOrRow.id;
  const verdict = labelOverride ?? segmentOrRow.verdict ?? segmentOrRow.name;
  const cls = TAG_CLASS[id] ?? 'muted';
  return `<span class="tag ${cls}">${escapeHtml(verdict)}</span>`;
}

function renderRuler(release) {
  const ruler = document.getElementById('ruler');
  const anchorStarts = new Set(release.segments.map((s) => s.start));
  const cells = [];
  for (let col = 0; col <= 30; col += 1) {
    const row = routeAlert({ release: release.key, package: 'main', column: col });
    const segId = row.segmentId;
    const label = SHORT_LABEL[segId] ?? row.verdict ?? '';
    const anchor = anchorStarts.has(col) ? ' anchor' : '';
    cells.push(
      `<div class="col-cell k-${segId}${anchor}" title="${escapeHtml(row.rule)}">
         <span class="cn">${col}</span>
         <span class="seg">${escapeHtml(label)}</span>
       </div>`,
    );
  }
  ruler.innerHTML = cells.join('');

  const feature = release.segments.find((s) => s.kind === 'feature');
  const featureTag = document.getElementById('ruler-feature-tag');
  featureTag.className = `tag ${TAG_CLASS[feature.id]}`;
  featureTag.textContent = feature.name;
}

function renderSegmentCards(release) {
  const list = document.getElementById('segment-list');
  list.innerHTML = release.segments.map((seg) => {
    const range = seg.end === Number.POSITIVE_INFINITY
      ? `列 ${seg.start} 起 · 开放到行尾`
      : `列 ${seg.start}–${seg.end - 1}`;
    const tag = `<span class="tag ${TAG_CLASS[seg.id] ?? 'muted'}">${
      seg.kind === 'source-free' ? '显示：无源' : seg.name
    }</span>`;
    return `
      <article class="seg-card ${seg.id}">
        <h4>${escapeHtml(seg.name)} ${tag} <span class="range">${escapeHtml(range)}</span></h4>
        <p>${escapeHtml(seg.note ?? '')}</p>
      </article>`;
  }).join('');
}

function renderLookup(release, rawPosition) {
  const box = document.getElementById('lookup-result');
  const row = routeAlert({ release: release.key, package: 'main', position: rawPosition });
  if (row.status !== 'ok') {
    box.className = 'result-box error';
    box.innerHTML = `
      <div class="verdict-line"><span class="tag invalid">无法定位</span>
        <strong>${escapeHtml(row.reason)}</strong></div>
      <div class="rule">${escapeHtml(row.message ?? '')}</div>`;
    return row;
  }
  box.className = 'result-box';
  box.innerHTML = `
    <div class="verdict-line">
      ${tagFor(row)}
      <span class="big-verdict" style="color:var(--${
        row.sourceFree ? 'none' : row.segmentId === 'fold' ? 'fold' : row.segmentId === 'seal' ? 'seal' : row.segmentId === 'footer' ? 'footer' : 'region'
      })">${escapeHtml(row.verdict)}</span>
      <span class="tag muted">${escapeHtml(row.releaseLabel)} · ${escapeHtml(row.releaseNo)} · 包 ${escapeHtml(row.packageName)}</span>
    </div>
    <div class="rule">${escapeHtml(row.rule)}</div>`;
  return row;
}

function collectAudit() {
  const resources = performance.getEntriesByType('resource').map((e) => e.name);
  const privateUrls = resources.filter((u) => u.includes('/private/'));
  const audit = {
    page: 'reader',
    releaseKey: window.__READER_KEY__ ?? null,
    privateResourceCount: privateUrls.length,
    privateUrls,
    resourceCount: resources.length,
    resourceUrls: resources,
    checkedAt: new Date().toISOString(),
  };
  window.__READER_AUDIT__ = audit;
  const strip = document.getElementById('reader-audit');
  const text = document.getElementById('reader-audit-text');
  if (privateUrls.length === 0) {
    strip.className = 'audit-strip good';
    text.textContent = `资源审计：本页共加载 ${resources.length} 个公开静态资源，内部符号资料 /private/ 响应数为 0 ✔`;
  } else {
    strip.className = 'audit-strip bad';
    text.textContent = `资源审计：发现 ${privateUrls.length} 个 /private/ 请求：${privateUrls.join(', ')}（读者页不应加载私有资料）`;
  }
  return audit;
}

function boot() {
  const key = currentReleaseKey();
  const errorBox = document.getElementById('release-error');
  const content = document.getElementById('reader-content');

  if (!key) {
    errorBox.hidden = false;
    errorBox.innerHTML = '无法识别 <code>release</code> 参数。请从入口选择 <a href="reader.html?release=old">旧版</a> 或 <a href="reader.html?release=new">新版</a>。';
    content.hidden = true;
    document.title = '读者视图 · 发布号无效';
    window.__READER_AUDIT__ = { page: 'reader', releaseKey: null, privateResourceCount: 0, privateUrls: [], error: true };
    return;
  }

  const release = RELEASES[key];
  window.__READER_KEY__ = key;
  document.title = `普通读者 · ${release.label} ${release.releaseNo} · 内部诊断台合成实现`;
  document.getElementById('reader-title').textContent =
    `普通读者视图 · ${release.label}（发布号 ${release.releaseNo}，压缩包 ${release.packageName}）`;
  document.getElementById('reader-desc').textContent = release.family + '。';

  document.getElementById('nav-old').classList.toggle('active', key === 'old');
  document.getElementById('nav-new').classList.toggle('active', key === 'new');

  renderRuler(release);
  renderSegmentCards(release);
  renderLookup(release, document.getElementById('lookup-input').value);

  const form = document.getElementById('lookup-form');
  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    renderLookup(release, document.getElementById('lookup-input').value);
  });
  document.querySelectorAll('[data-sample]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const input = document.getElementById('lookup-input');
      input.value = btn.dataset.sample;
      renderLookup(release, input.value);
    });
  });

  // 资源计时在 load 后最完整；再延时复采一次，确保样式等资源已入账。
  window.addEventListener('load', () => setTimeout(collectAudit, 200));
  setTimeout(collectAudit, 600);
  collectAudit();

  window.ReaderApp = {
    releaseKey: key,
    lookup: (raw) => renderLookup(release, raw),
    audit: collectAudit,
  };
}

boot();
