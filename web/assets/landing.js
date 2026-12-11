/**
 * landing.js —— 收件人最终页。
 *  - 用与分享源、服务端完全相同的 share-core 规则解析当前地址；
 *  - 以规范查询发起第二跳 /api/deck（下载合成投影片）；
 *  - 以 #page=N 片段渲染原页码；
 *  - 拉取两跳回执做浏览器内对照与私有标记扫描。
 */
import {
  canonicalAllowedQuery,
  projectAllowed,
  resolveEffectiveLang,
  resolveEffectiveSlide,
  extractPageFromHash,
  countMarkers,
} from '/shared/share-core.mjs';
import { SYNTHETIC_DECK, secretMarkers } from '/shared/fixtures.mjs';

window.ShareCore = {
  canonicalAllowedQuery, projectAllowed, resolveEffectiveLang,
  resolveEffectiveSlide, extractPageFromHash, countMarkers,
};

const $ = (id) => document.getElementById(id);
const els = {
  finalUrlTag: $('final-url-tag'),
  langBadge: $('lang-badge'),
  deckTitle: $('deck-title'),
  pageLabel: $('page-label'),
  pageTitle: $('page-title'),
  pageBody: $('page-body'),
  pageDots: $('page-dots'),
  pageIndicator: $('page-indicator'),
  btnPrev: $('btn-prev'),
  btnNext: $('btn-next'),
  btnDownload: $('btn-download'),
  notice: $('landing-notice'),
  finalHref: $('final-href'),
  canonicalQuery: $('canonical-query'),
  orderedPairs: $('ordered-pairs'),
  fragmentPage: $('fragment-page'),
  effectiveLang: $('effective-lang'),
  effectiveSlide: $('effective-slide'),
  queryChips: $('query-chips'),
  receiptCompare: $('receipt-compare'),
  privacyScan: $('privacy-scan'),
};

const state = { deck: null, canonical: '', page: 1 };

function renderQueryInfo() {
  const q = canonicalAllowedQuery(location.search);
  const pairs = projectAllowed(location.search);
  const lang = resolveEffectiveLang(location.search);
  const slide = resolveEffectiveSlide(location.search);
  const page = extractPageFromHash(location.hash);

  state.canonical = q;
  els.finalUrlTag.textContent = `最终地址：${location.pathname}${location.search}${location.hash}`;
  els.finalHref.textContent = location.href;
  els.canonicalQuery.textContent = q === '' ? '（空查询：无许可参数）' : q;
  els.orderedPairs.textContent = pairs.length
    ? pairs.map((p) => `${p.key}=${p.value === '' ? '∅' : p.value}`).join('  →  ')
    : '（无）';
  els.fragmentPage.textContent = page === null ? `无合法页码片段（${location.hash || '空'}）` : `#page=${page}`;
  els.effectiveLang.textContent = lang;
  els.effectiveSlide.textContent = slide === null ? '无数字 slide（空值/缺省）' : String(slide);
  document.documentElement.lang = lang;
  els.langBadge.textContent = `lang=${lang}`;
  els.langBadge.className = `badge ${lang === 'fr' ? 'ok' : 'info'}`;

  els.queryChips.innerHTML = '';
  for (const p of pairs) {
    const chip = document.createElement('span');
    chip.className = `chip ${p.value === '' ? 'empty' : 'key'}`;
    chip.textContent = `${p.key}=${p.value === '' ? '∅空' : p.value}`;
    els.queryChips.appendChild(chip);
  }
  if (pairs.length === 0) {
    const chip = document.createElement('span');
    chip.className = 'chip empty';
    chip.textContent = '（查询中没有任何许可项）';
    els.queryChips.appendChild(chip);
  }

  // 初始页码：片段优先（题面硬性要求），其次有效 slide，最后第 1 页。
  const total = SYNTHETIC_DECK.pages.length;
  let initial = page ?? slide ?? 1;
  if (initial < 1 || initial > total) {
    els.notice.innerHTML = `<div class="callout warn">片段页码 #page=${initial} 超出 1–${total}，页面回退展示第 1 页；地址片段仍保留原值。</div>`;
    initial = 1;
  } else if (page === null && slide === null) {
    els.notice.innerHTML = '<div class="callout info">链接未携带页码片段或有效 slide，默认展示封面（第 1 页）。</div>';
  }
  state.page = initial;
}

function renderPage() {
  const lang = resolveEffectiveLang(location.search);
  const total = SYNTHETIC_DECK.pages.length;
  const pageNo = Math.min(Math.max(1, state.page), total);
  state.page = pageNo;
  const deck = state.deck;
  const pageData = deck ? deck.pages[pageNo - 1] : SYNTHETIC_DECK.pages[pageNo - 1];
  const title = deck ? pageData.title : pageData.title[lang];
  const body = deck ? pageData.body : pageData.body[lang];
  els.deckTitle.textContent = deck ? deck.title : SYNTHETIC_DECK.title[lang];
  els.pageTitle.textContent = `${pageData.page}. ${title}`;
  els.pageBody.textContent = body;
  els.pageLabel.textContent = `片段：${location.hash || '（无）'}`;
  els.pageIndicator.textContent = `第 ${pageNo} / ${total} 页`;
  els.pageIndicator.dataset.page = String(pageNo);

  els.pageDots.innerHTML = '';
  for (const p of SYNTHETIC_DECK.pages) {
    const dot = document.createElement('button');
    dot.type = 'button';
    dot.className = `page-dot${p.page === pageNo ? ' active' : ''}`;
    dot.title = `第 ${p.page} 页`;
    dot.addEventListener('click', () => { location.hash = `#page=${p.page}`; });
    els.pageDots.appendChild(dot);
  }
}

async function downloadDeck() {
  if (!state.deck) return;
  const blob = new Blob([JSON.stringify(state.deck, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `synthetic-deck-${state.deck.lang}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function loadDeck() {
  try {
    const res = await fetch(`/api/deck${state.canonical ? `?${state.canonical}` : ''}`, {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.deck = await res.json();
    els.btnDownload.disabled = false;
    renderPage();
  } catch (err) {
    els.deckTitle.textContent = '第二跳接口不可用';
    els.notice.innerHTML =
      `<div class="callout bad">未能从 <code>/api/deck</code> 下载合成语料（${String(err.message || err)}）。` +
      '请使用 <code>npm run serve</code> 启动内置本地核验服务器后重新打开公开链接；' +
      '纯静态服务器（如 python http.server）只提供页面，不产生两跳回执。</div>';
    renderPage();
  }
}

function pairSignature(pairs) {
  return pairs.map((p) => `${p.key}=${p.value}`).join('&');
}

async function renderReceiptComparison() {
  try {
    const res = await fetch('/__receipts', { cache: 'no-store' });
    const data = await res.json();
    const r1 = data.region[data.region.length - 1];
    const r2 = data.deck[data.deck.length - 1];

    if (!r1 || !r2) {
      els.receiptCompare.innerHTML = `<div class="callout warn">回执尚不完整：region=${data.region.length} 条，deck=${data.deck.length} 条。</div>`;
      return { r1, r2, data };
    }

    const qEqual = r1.query === r2.query;
    const pairEqual = pairSignature(r1.pairs) === pairSignature(r2.pairs);
    const matchesAddress = r1.query === state.canonical && r2.query === state.canonical;
    const allowedOnly = [...r1.pairs, ...r2.pairs].every((p) => p.key === 'lang' || p.key === 'slide');

    const rows = [
      ['R1 地域入口', r1.id, r1.service, r1.query || '（空）', r1.status, r1.location],
      ['R2 内容下载', r2.id, r2.service, r2.query || '（空）', r2.status, `effectiveLang=${r2.effectiveLang}`],
    ];
    els.receiptCompare.innerHTML = `
      <table class="receipts">
        <thead><tr><th>跳</th><th>回执</th><th>服务</th><th>查询（仅许可项）</th><th>状态</th><th>附加</th></tr></thead>
        <tbody>
          ${rows.map((r) => `<tr>
            <td>${r[0]}</td><td class="mono">${r[1]}</td><td>${r[2]}</td>
            <td class="mono">${escapeHtml(r[3])}</td><td>${r[4]}</td><td class="mono">${escapeHtml(String(r[5]))}</td>
          </tr>`).join('')}
        </tbody>
      </table>
      <div class="pill-row u-mt-10">
        ${badge(qEqual, '两跳 query 字符串一致')}
        ${badge(pairEqual, '有序键值对（含重复/空值）一致')}
        ${badge(matchesAddress, '回执查询与本页地址投影一致')}
        ${badge(allowedOnly, '全部参数仅含 lang/slide')}
      </div>`;

    // 私有标记扫描：扫描整份回执 JSON（内存视图）。
    const blob = JSON.stringify(data.all ?? data);
    const counts = countMarkers(blob, secretMarkers());
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    const detail = Object.entries(counts)
      .filter(([, n]) => n > 0)
      .map(([m, n]) => `<li class="fail">${escapeHtml(m)}：${n} 次</li>`)
      .join('');
    els.privacyScan.innerHTML = total === 0
      ? '<div class="callout ok">✓ 两跳全部回执中，内部席位名 / 内部来源地址及其编码形态合计出现 <strong>0</strong> 次。</div>'
      : `<div class="callout bad"><strong>发现 ${total} 次私有标记：</strong><ul>${detail}</ul></div>`;

    window.__landingReceipts = data;
    return { r1, r2, data, checks: { qEqual, pairEqual, matchesAddress, allowedOnly, privacyHits: total } };
  } catch (err) {
    els.receiptCompare.innerHTML = `<div class="callout bad">读取回执失败：${escapeHtml(String(err.message || err))}</div>`;
    return null;
  }
}

function badge(ok, text) {
  return `<span class="badge ${ok ? 'ok' : 'bad'}">${ok ? '✓' : '✗'} ${escapeHtml(text)}</span>`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

els.btnPrev.addEventListener('click', () => {
  const cur = extractPageFromHash(location.hash) ?? state.page;
  location.hash = `#page=${Math.max(1, cur - 1)}`;
});
els.btnNext.addEventListener('click', () => {
  const cur = extractPageFromHash(location.hash) ?? state.page;
  location.hash = `#page=${Math.min(SYNTHETIC_DECK.pages.length, cur + 1)}`;
});
els.btnDownload.addEventListener('click', downloadDeck);
window.addEventListener('hashchange', renderPage);

(async function main() {
  renderQueryInfo();
  renderPage();
  await loadDeck();
  const comparison = await renderReceiptComparison();
  window.__landing = {
    href: location.href,
    canonical: state.canonical,
    page: state.page,
    lang: resolveEffectiveLang(location.search),
    comparison,
  };
  window.__LANDING_READY = true;
})();
