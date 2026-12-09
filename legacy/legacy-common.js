/**
 * 故障基线（刻意保留题面描述的两种朴素写法），仅供 tests/e2e 的 S5 负面对照：
 *  - 每张展签各自构造并持有一张整份 CSSStyleSheet（初次挂载即 N 张）；
 *  - 主窗切换主题时只重建“当前在主窗”的展签表，已投屏的展签沿用旧颜色；
 *  - 每次换位都为该展签重新 new 一张整份样式表（样式表对象爆炸）。
 * 本目录不是交付实现；正式方案在 src/ + index.html + cast.html。
 */

export const LEGACY_THEMES = Object.freeze({
  red: { label: '红', text: '#d92d20' },
  blue: { label: '蓝', text: '#1d4ed8' },
  green: { label: '绿', text: '#15803d' },
});

export function legacySheetCSS(color) {
  return `
:host { display: block; }
.legacy-card {
  box-sizing: border-box;
  border: 1px solid #cbd5e1;
  border-radius: 12px;
  padding: 14px 16px;
  background: #ffffff;
  box-shadow: 0 6px 16px rgba(15, 23, 42, 0.12);
  min-height: 150px;
}
.legacy-code { font-size: 11px; letter-spacing: .12em; color: #64748b; font-weight: 700; }
.legacy-title { margin: 8px 0 10px; font-size: 19px; font-weight: 800; line-height: 1.4; color: ${color}; }
.legacy-btn {
  border: none; border-radius: 999px; padding: 7px 14px;
  background: ${color}; color: #fff; font-weight: 700; font-size: 12.5px; cursor: pointer;
}
`;
}

/** 用指定窗口的构造器建表（换位后用目标文档 realm 的构造器，保证可被该文档 shadow 采用）。 */
export function makeLegacySheet(win, color, counter) {
  const sheet = new win.CSSStyleSheet();
  sheet.replaceSync(legacySheetCSS(color));
  counter.count += 1;
  return sheet;
}

/** 创建一张带 Shadow Root 的朴素展签；其样式表为“每张一份、随重建替换”。 */
export function createLegacyLabel({ id, title, color, win, counter }) {
  const el = document.createElement('div');
  el.className = 'legacy-label-host';
  el.setAttribute('data-label-id', id);
  const root = el.attachShadow({ mode: 'open' });
  root.innerHTML = `
    <div class="legacy-card">
      <div class="legacy-code">${id}</div>
      <h3 class="legacy-title" data-role="title">${title}</h3>
      <button type="button" class="legacy-btn" data-role="btn">换位</button>
    </div>`;

  const state = { id, color, win, counter, sheet: null };

  // BUG（样式表 churn）：每次调用都构造一整张新表，而不是共享主题表。
  const rebuild = (newColor, sheetWin = state.win) => {
    state.color = newColor;
    state.win = sheetWin;
    const sheet = makeLegacySheet(sheetWin, newColor, counter);
    root.adoptedStyleSheets = [sheet];
    state.sheet = sheet;
  };

  rebuild(color, win);

  root.querySelector('[data-role="btn"]').addEventListener('click', (event) => {
    event.stopPropagation();
    el.dispatchEvent(new CustomEvent('legacy-move-request', {
      bubbles: true,
      composed: true,
      detail: { id, from: el.getAttribute('data-loc') ?? 'main' },
    }));
  });

  el._legacy = { state, rebuild, root };
  return el;
}
