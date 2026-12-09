/**
 * 红 / 蓝 / 绿 三主题的唯一事实来源（纯模块，可在 Node 与浏览器中复用）。
 *
 * 设计要点：
 * - 每个文档（主窗 / 投屏窗）为每个主题只构造一个 CSSStyleSheet 对象，
 *   该表包含展签 Shadow Root 内的“整份样式”（布局 + 该主题的实际字色）。
 * - 同一份主题表被该文档内所有展签的 shadowRoot.adoptedStyleSheets 共享引用，
 *   换位时只重新指向“目标文档当前主题”的表，绝不 new CSSStyleSheet()。
 */

export const THEME_IDS = ['red', 'blue', 'green'];

export const THEMES = Object.freeze({
  red: Object.freeze({
    id: 'red',
    label: '红',
    /** 展签主文字（data-role="title"）的当轮实际字色 */
    text: '#d92d20',
    /** 次要文字 / 编码色 */
    accent: '#b42318',
    /** 卡片顶部强调条 */
    bar: '#f04438',
    /** 卡片底色（浅色调，保证字色对比） */
    surface: '#fff5f4',
    border: '#fecdca',
    button: '#d92d20',
    buttonText: '#ffffff',
    swatch: '#d92d20',
  }),
  blue: Object.freeze({
    id: 'blue',
    label: '蓝',
    text: '#1d4ed8',
    accent: '#1e40af',
    bar: '#2e90fa',
    surface: '#f5f8ff',
    border: '#bfd4ff',
    button: '#1d4ed8',
    buttonText: '#ffffff',
    swatch: '#1d4ed8',
  }),
  green: Object.freeze({
    id: 'green',
    label: '绿',
    text: '#15803d',
    accent: '#166534',
    bar: '#32d583',
    surface: '#f3fbf6',
    border: '#abefc6',
    button: '#15803d',
    buttonText: '#ffffff',
    swatch: '#15803d',
  }),
});

/**
 * 将 #rrggbb 转为 getComputedStyle 实际返回的 `rgb(r, g, b)` 字符串。
 * 浏览器对 hex 颜色的 computed color 统一序列化为 rgb()（无透明度时）。
 */
export function hexToRgbString(hex) {
  const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(String(hex).trim());
  if (!m) throw new Error(`非法 hex 颜色: ${hex}`);
  const r = parseInt(m[1], 16);
  const g = parseInt(m[2], 16);
  const b = parseInt(m[3], 16);
  return `rgb(${r}, ${g}, ${b})`;
}

/** 某主题下展签主标题的 computed color 期望值。 */
export function expectedTitleColor(themeId) {
  return hexToRgbString(THEMES[themeId].text);
}

/**
 * 构造某主题的“整份展签样式表”文本。
 * 注意：这里返回的是 CSS 字符串；CSSStyleSheet 对象每个 (文档, 主题) 只构造一次。
 */
export function buildLabelSheetCSS(themeId) {
  const t = THEMES[themeId];
  if (!t) throw new Error(`未知主题: ${themeId}`);
  return `
:host {
  display: block;
  container-type: inline-size;
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", system-ui, -apple-system, sans-serif;
  color: ${t.text};
}

.card {
  position: relative;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  height: 100%;
  min-height: 168px;
  padding: 16px 18px 14px;
  border: 1px solid ${t.border};
  border-radius: 14px;
  background: ${t.surface};
  box-shadow: 0 10px 24px rgba(16, 24, 40, 0.10);
  overflow: hidden;
}

.card::before {
  content: "";
  position: absolute;
  inset: 0 0 auto 0;
  height: 5px;
  background: linear-gradient(90deg, ${t.bar}, ${t.text});
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 2px;
}

.code {
  font-size: 12px;
  letter-spacing: 0.12em;
  font-weight: 700;
  color: ${t.accent};
  opacity: 0.92;
}

.loc-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  color: ${t.accent};
  background: ${t.border};
  white-space: nowrap;
}

.loc-badge::before {
  content: "";
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: ${t.text};
}

.label-title {
  margin: 0;
  font-size: 20px;
  line-height: 1.35;
  font-weight: 800;
  letter-spacing: 0.01em;
  /* 当轮实际字色：唯一的断言目标，必须随主题表整体切换 */
  color: ${t.text};
  word-break: break-word;
}

.label-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: ${t.accent};
  opacity: 0.82;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.move-btn {
  margin-top: auto;
  align-self: flex-start;
  appearance: none;
  border: none;
  cursor: pointer;
  font: inherit;
  font-size: 12.5px;
  font-weight: 700;
  padding: 7px 14px;
  border-radius: 999px;
  color: ${t.buttonText};
  background: ${t.button};
  transition: transform 120ms ease, box-shadow 120ms ease, opacity 120ms ease;
  box-shadow: 0 4px 10px rgba(16, 24, 40, 0.18);
}

.move-btn:hover { transform: translateY(-1px); }
.move-btn:active { transform: translateY(0); opacity: 0.9; }
.move-btn:focus-visible { outline: 3px solid ${t.bar}; outline-offset: 2px; }

@media (max-width: 420px) {
  .card { padding: 14px; min-height: 150px; }
  .label-title { font-size: 18px; }
}
`;
}
