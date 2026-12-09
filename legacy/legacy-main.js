/**
 * 故障基线 · 主窗（朴素实现，仅用于负面对照测试，勿当作交付方案）。
 */
import { createLegacyLabel, LEGACY_THEMES } from './legacy-common.js';

const params = new URLSearchParams(window.location.search);
const parsed = Number.parseInt(params.get('count') ?? '24', 10);
const count = Number.isFinite(parsed) ? Math.min(37, Math.max(24, parsed)) : 24;

window.name = 'legacy-main';

const catalog = Array.from({ length: count }, (_, i) => ({
  id: `EL-${String(i + 1).padStart(3, '0')}`,
  title: `合成展签 ${String(i + 1).padStart(3, '0')}`,
}));

const counter = { count: 0 };
let theme = 'red';
let castWin = null;
let castApp = null;
let castAttached = false;

const grid = document.getElementById('legacy-grid');
const labels = new Map();

for (const model of catalog) {
  const el = createLegacyLabel({
    id: model.id,
    title: model.title,
    color: LEGACY_THEMES[theme].text,
    win: window,
    counter,
  });
  el.setAttribute('data-loc', 'main');
  grid.appendChild(el);
  labels.set(model.id, el);
}

async function attachCast() {
  if (castApp?.ready) return castApp;
  let w = null;
  try { w = window.open('', 'legacy-cast'); } catch { w = null; }
  if (!w || !(w.location?.href ?? '').includes('legacy-cast.html')) {
    w = window.open('./legacy-cast.html', 'legacy-cast', 'width=1200,height=800');
  }
  castWin = w;
  for (let i = 0; i < 200; i += 1) {
    try {
      if (w.__LEGACY_CAST__?.ready) {
        castApp = w.__LEGACY_CAST__;
        castAttached = true;
        return castApp;
      }
    } catch { /* 跨 realm 暂时不可读 */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error('legacy 投屏窗就绪超时');
}

async function move(id, to) {
  const el = labels.get(id);
  if (!el) throw new Error(`未知展签 ${id}`);
  const from = el.getAttribute('data-loc') ?? 'main';
  if (from === to) return { moved: false, id, from, to };

  if (to === 'cast') {
    await attachCast();
    const stage = castWin.document.getElementById('legacy-cast-stage');
    stage.appendChild(el); // 同一个带 shadow root 的节点跨文档移动
    el.setAttribute('data-loc', 'cast');
    // BUG：每次换位都重建该展签的整份样式表（且用目标 realm 构造）。
    el._legacy.rebuild(LEGACY_THEMES[theme].text, castWin);
  } else {
    grid.appendChild(el);
    el.setAttribute('data-loc', 'main');
    el._legacy.rebuild(LEGACY_THEMES[theme].text, window);
  }
  return { moved: true, id, from, to };
}

function setTheme(next) {
  if (!LEGACY_THEMES[next]) throw new Error(`未知主题 ${next}`);
  theme = next;
  const label = document.getElementById('legacy-theme-label');
  if (label) label.textContent = `${LEGACY_THEMES[next].label}色（${next}）`;
  // BUG（旧颜色残留）：只重建主窗网格内在驻的展签；已投屏的展签无人更新。
  for (const el of grid.querySelectorAll('[data-label-id]')) {
    el._legacy.rebuild(LEGACY_THEMES[next].text, window);
  }
}

function scanColors() {
  const out = [];
  const dump = (doc, loc) => {
    for (const el of doc.querySelectorAll('[data-label-id]')) {
      const title = el.shadowRoot?.querySelector('[data-role="title"]');
      const color = el.ownerDocument?.defaultView?.getComputedStyle(title).color ?? null;
      out.push({ id: el.getAttribute('data-label-id'), doc: loc, color });
    }
  };
  dump(document, 'main');
  if (castWin && !castWin.closed) {
    try { dump(castWin.document, 'cast'); } catch (err) { out.push({ error: String(err) }); }
  }
  return { labels: out, constructions: counter.count, theme };
}

grid.addEventListener('legacy-move-request', (event) => {
  const { id, from } = event.detail ?? {};
  if (!id) return;
  move(id, from === 'main' ? 'cast' : 'main').catch((err) => console.error('[legacy-main] move', err));
});

document.querySelectorAll('[data-legacy-theme]').forEach((btn) => {
  btn.addEventListener('click', () => setTheme(btn.dataset.legacyTheme));
});
document.getElementById('legacy-open-cast')?.addEventListener('click', () => {
  attachCast().catch((err) => alert(`打开 legacy 投屏窗失败: ${err.message}`));
});

window.__LEGACY_MAIN__ = {
  ready: true,
  attachCast,
  move,
  setTheme,
  scanColors,
  get castAttached() { return castAttached; },
  get constructions() { return counter.count; },
};
