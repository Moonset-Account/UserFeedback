/**
 * viewer.js —— 分享源当前页逻辑。
 * 关键：分享链接始终在点击/刷新时从 location.href 【实时】计算，
 * 因此“退回历史位置”（含 bfcache 恢复）后读到的就是当前地址，而非首次加载的旧值。
 */
import {
  buildShareUrl,
  canonicalAllowedQuery,
  projectAllowed,
  parseOrderedPairs,
  resolveEffectiveLang,
  resolveEffectiveSlide,
  extractPageFromHash,
} from '/shared/share-core.mjs';
import { SYNTHETIC_DECK, COLD_FRENCH_URL, CANONICAL_HISTORY_URL } from '/shared/fixtures.mjs';

// 暴露给 CDP 真实浏览器测试与页面自检使用（只读钩子）。
window.ShareCore = {
  buildShareUrl,
  canonicalAllowedQuery,
  projectAllowed,
  parseOrderedPairs,
  resolveEffectiveLang,
  resolveEffectiveSlide,
  extractPageFromHash,
};

const $ = (id) => document.getElementById(id);

const els = {
  currentAddress: $('current-address'),
  shareLink: $('share-link'),
  projection: $('query-projection'),
  dropped: $('dropped-keys'),
  copyStatus: $('copy-status'),
  openRecipient: $('open-recipient'),
  langBadge: $('lang-badge'),
  deckTitle: $('deck-title'),
  pageLabel: $('page-label'),
  pageTitle: $('page-title'),
  pageBody: $('page-body'),
  pageIndicator: $('page-indicator'),
  pageDots: $('page-dots'),
  renderNote: $('render-note'),
};

const SECRET_VALUE_HINTS = ['speaker', 'from']; // 仅用于在面板上提示“哪些键被剔除”，不展示其值

function renderDeck() {
  const lang = resolveEffectiveLang(location.search);
  const slide = resolveEffectiveSlide(location.search);
  const hashPage = extractPageFromHash(location.hash);
  document.documentElement.lang = lang;
  els.langBadge.textContent = `lang=${lang}（最后非空值）`;
  els.langBadge.className = `badge ${lang === 'fr' ? 'ok' : 'info'}`;
  els.deckTitle.textContent = SYNTHETIC_DECK.title[lang] ?? SYNTHETIC_DECK.title.fr;

  const total = SYNTHETIC_DECK.pages.length;
  let pageNo = hashPage ?? slide ?? 1;
  let boundaryNote = '';
  if (hashPage === null) {
    pageNo = slide && slide >= 1 && slide <= total ? slide : 1;
  } else if (hashPage < 1 || hashPage > total) {
    boundaryNote = `片段 #page=${hashPage} 超出 1–${total} 范围，预览回退到第 1 页；分享链接仍原样保留该片段。`;
    pageNo = 1;
  }

  const page = SYNTHETIC_DECK.pages[pageNo - 1];
  els.pageTitle.textContent = `${page.page}. ${page.title[lang]}`;
  els.pageBody.textContent = page.body[lang];
  els.pageLabel.textContent = `页码片段：${location.hash || '（无）'}`;
  els.pageIndicator.textContent = `第 ${page.page} / ${total} 页`;
  els.pageIndicator.dataset.page = String(page.page);

  els.pageDots.innerHTML = '';
  for (const p of SYNTHETIC_DECK.pages) {
    const dot = document.createElement('button');
    dot.type = 'button';
    dot.className = `page-dot${p.page === page.page ? ' active' : ''}`;
    dot.title = `跳到第 ${p.page} 页（仅改片段）`;
    dot.setAttribute('aria-label', `第 ${p.page} 页`);
    dot.addEventListener('click', () => {
      location.hash = `#page=${p.page}`;
    });
    els.pageDots.appendChild(dot);
  }

  if (boundaryNote) {
    els.renderNote.className = 'callout warn';
    els.renderNote.textContent = boundaryNote;
  } else {
    els.renderNote.className = 'callout info';
    els.renderNote.innerHTML =
      '语言按<strong>最后一个非空 lang</strong> 解析；页码以地址片段 <code>#page=N</code> 为准；' +
      '翻页只修改片段，不改动查询参数。';
  }
}

function renderProjection() {
  const kept = projectAllowed(location.search);
  const rawKeys = parseOrderedPairs(location.search).map((p) => p.key);
  const keptKeySet = new Set(kept.map((p) => p.key));
  const droppedNames = [];
  for (const k of rawKeys) if (!keptKeySet.has(k) && !droppedNames.includes(k)) droppedNames.push(k);

  els.projection.innerHTML = '';
  if (kept.length === 0) {
    const chip = document.createElement('span');
    chip.className = 'chip empty';
    chip.textContent = '（无许可参数）';
    els.projection.appendChild(chip);
  }
  for (const pair of kept) {
    const chip = document.createElement('span');
    const empty = pair.value === '';
    chip.className = `chip ${empty ? 'empty' : 'key'}`;
    chip.textContent = `${pair.key}=${pair.value === '' ? '∅空值' : pair.value}`;
    chip.title = `保留顺序位置中的 ${pair.key}，值“${pair.value}”`;
    els.projection.appendChild(chip);
  }

  els.dropped.innerHTML = '';
  for (const name of droppedNames) {
    const chip = document.createElement('span');
    chip.className = 'chip dropped';
    chip.textContent = `已剔除 ${name}（值不进入链接/回执）`;
    els.dropped.appendChild(chip);
  }
}

/** 核心动作：从【当前实时地址】生成最小化公开链接。 */
function refreshShare() {
  const currentHref = location.href;
  els.currentAddress.value = currentHref;
  const shareUrl = buildShareUrl({
    origin: location.origin,
    search: location.search,
    hash: location.hash,
  });
  els.shareLink.value = shareUrl;
  els.openRecipient.href = shareUrl;
  renderProjection();
  renderDeck();
  return shareUrl;
}

async function copyShareLink() {
  const text = els.shareLink.value;
  els.copyStatus.className = 'status-line';
  try {
    if (navigator.clipboard && window.isSecureContext !== false) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.className = 'clipboard-helper';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    els.copyStatus.className = 'status-line ok';
    els.copyStatus.textContent = '已复制：链接查询仅含 lang/slide，片段已保留。';
  } catch (err) {
    els.copyStatus.className = 'status-line bad';
    els.copyStatus.textContent = `复制失败，可手动选择输入框内容复制：${err && err.message ? err.message : err}`;
  }
}

$('btn-generate').addEventListener('click', () => {
  const url = refreshShare();
  els.copyStatus.className = 'status-line ok';
  els.copyStatus.textContent = `已按当前地址重新生成（${new Date().toLocaleTimeString()}）：${url}`;
});
$('btn-copy').addEventListener('click', copyShareLink);
$('btn-prev').addEventListener('click', () => {
  const cur = extractPageFromHash(location.hash) ?? resolveEffectiveSlide(location.search) ?? 1;
  location.hash = `#page=${Math.max(1, cur - 1)}`;
});
$('btn-next').addEventListener('click', () => {
  const cur = extractPageFromHash(location.hash) ?? resolveEffectiveSlide(location.search) ?? 1;
  location.hash = `#page=${Math.min(SYNTHETIC_DECK.pages.length, cur + 1)}`;
});

// 场景按钮：真实导航（服务器访问日志只记 pathname，不记 query）。
$('scenario-cold').addEventListener('click', () => { location.assign(COLD_FRENCH_URL); });
$('scenario-history').addEventListener('click', () => { location.assign(CANONICAL_HISTORY_URL); });
$('scenario-clean').addEventListener('click', () => { location.assign('/web/viewer.html'); });
$('scenario-push').addEventListener('click', () => {
  // 同文档压栈：制造一条真实历史条目，地址变为“退回位置”快照但不发起文档请求。
  history.pushState(null, '', CANONICAL_HISTORY_URL);
  refreshShare();
  els.copyStatus.className = 'status-line ok';
  els.copyStatus.textContent = '已通过 pushState 把当前地址切换为历史位置快照（未刷新页面），分享链接已实时重算。';
});

// 历史导航 / 片段变化 / bfcache 恢复后都重新读取实时地址。
window.addEventListener('popstate', refreshShare);
window.addEventListener('hashchange', refreshShare);
window.addEventListener('pageshow', refreshShare);

// 首次渲染。
refreshShare();
window.__viewerReady = true;
window.__viewer = { refreshShare, getShareUrl: () => els.shareLink.value, getProjection: () => projectAllowed(location.search) };
