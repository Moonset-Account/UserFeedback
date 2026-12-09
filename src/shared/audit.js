/**
 * 跨两份文档的真实 DOM 审计（在主窗上下文调用，可经同源窗口引用读取投屏窗）。
 *
 * 逐项核验题面不变量：
 * 1. 24..37 张展签每张恰好存在一次（跨文档移动不丢失、不复制节点）；
 * 2. 每张展签 Shadow Root 内的文字与合成目录完全一致（文字随节点移动）；
 * 3. 每张展签主标题的 computed color 等于其“当前所在文档 + 当轮主题”的期望值；
 * 4. 每张展签 adoptedStyleSheets 指向所在文档当前主题表（无旧颜色残留、
 *    不跨文档共享样式表对象）；
 * 5. 两个文档 CSSStyleSheet 构造总数 ≤ 6（初次挂载计入）。
 */

import { expectedTitleColor } from './themes.js';
import { BUDGET_LIMIT_TOTAL } from './budget.js';

function readLabel(doc, el) {
  const id = el.getAttribute('data-label-id');
  const root = el.shadowRoot;
  const titleEl = root?.querySelector('[data-role="title"]');
  const codeEl = root?.querySelector('[data-role="code"]');
  const view = el.ownerDocument?.defaultView;
  const color = titleEl && view ? view.getComputedStyle(titleEl).color : null;
  const adopted = root?.adoptedStyleSheets ?? [];
  return {
    id,
    text: titleEl?.textContent ?? null,
    code: codeEl?.textContent ?? null,
    color,
    adoptedTheme: adopted[0]?.__exhibitTheme ?? null,
    adoptedScope: adopted[0]?.__exhibitScope ?? null,
    adoptedCount: adopted.length,
  };
}

/**
 * @param {object} mainApp 主窗 MainApp 实例（window.__EXHIBIT__）
 */
export function auditRoom(mainApp) {
  const model = mainApp.model;
  const catalog = mainApp.catalog;
  const castWin = mainApp.castWin && !mainApp.castWin.closed ? mainApp.castWin : null;
  const castApp = castWin?.__EXHIBIT__ ?? null;

  const mainDoc = mainApp.doc;
  const castDoc = castApp?.doc ?? castWin?.document ?? null;

  const mainLabels = [...mainDoc.querySelectorAll('exhibit-label')].map((el) => readLabel(mainDoc, el));
  const castLabels = castDoc
    ? [...castDoc.querySelectorAll('exhibit-label')].map((el) => readLabel(castDoc, el))
    : [];

  const byId = new Map();
  const duplicates = [];
  for (const item of [...mainLabels, ...castLabels]) {
    if (!item.id) continue;
    if (byId.has(item.id)) duplicates.push(item.id);
    byId.set(item.id, item);
  }

  const missing = [];
  const textMismatches = [];
  const colorMismatches = [];
  const adoptionMismatches = [];

  for (const model_ of catalog) {
    const actual = byId.get(model_.id);
    if (!actual) {
      missing.push(model_.id);
      continue;
    }
    if (actual.text !== model_.title) {
      textMismatches.push({ id: model_.id, expected: model_.title, actual: actual.text });
    }
    const location = model.locations.get(model_.id);
    const theme = model.themes[location];
    const expectedColor = expectedTitleColor(theme);
    if (actual.color !== expectedColor) {
      colorMismatches.push({
        id: model_.id,
        location,
        theme,
        expectedColor,
        actualColor: actual.color,
      });
    }
    if (actual.adoptedTheme !== theme || actual.adoptedScope !== location || actual.adoptedCount !== 1) {
      adoptionMismatches.push({
        id: model_.id,
        location,
        expectedTheme: theme,
        actualAdoptedTheme: actual.adoptedTheme,
        actualAdoptedScope: actual.adoptedScope,
        adoptedCount: actual.adoptedCount,
      });
    }
  }

  const mainBudget = mainApp.budget?.count ?? null;
  const castBudget = castApp?.budget?.count ?? null;
  const totalBudget = (mainBudget ?? 0) + (castBudget ?? 0);
  const budgetOk = castApp ? totalBudget <= BUDGET_LIMIT_TOTAL : mainBudget <= BUDGET_LIMIT_TOTAL;

  // 跨文档样式表对象身份检查：两份文档的同主题表必须是不同对象。
  let crossDocSharing = false;
  const sheetIdentity = {};
  if (castApp) {
    for (const theme of ['red', 'blue', 'green']) {
      const a = mainApp.pool.sheets.get(theme);
      const b = castApp.pool.sheets.get(theme);
      sheetIdentity[theme] = { mainIsCast: a === b };
      if (a === b) crossDocSharing = true;
    }
  }

  const ok =
    missing.length === 0 &&
    duplicates.length === 0 &&
    textMismatches.length === 0 &&
    colorMismatches.length === 0 &&
    adoptionMismatches.length === 0 &&
    budgetOk &&
    !crossDocSharing &&
    (!castDoc || castLabels.length + mainLabels.length === catalog.length);

  return {
    ok,
    at: new Date().toISOString(),
    catalogCount: catalog.length,
    castAttached: Boolean(castApp),
    model: {
      linked: model.linked,
      themes: { ...model.themes },
      locations: Object.fromEntries(model.locations),
      opSeq: model.opSeq,
    },
    counts: { main: mainLabels.length, cast: castLabels.length, total: mainLabels.length + castLabels.length },
    budget: { main: mainBudget, cast: castBudget, total: totalBudget, limit: BUDGET_LIMIT_TOTAL, ok: budgetOk },
    crossDocSharing,
    sheetIdentity,
    missing,
    duplicates,
    textMismatches,
    colorMismatches,
    adoptionMismatches,
    labels: [...mainLabels.map((l) => ({ ...l, doc: 'main' })), ...castLabels.map((l) => ({ ...l, doc: 'cast' }))],
  };
}
