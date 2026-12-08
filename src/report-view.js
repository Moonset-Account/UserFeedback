// src/report-view.js
// 把 runFullVerification 的报告渲染到主页面核验台（全部用 textContent，无外部依赖）。

import { titleOf } from './core.js';

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function card(label, value, sub, tone = '') {
  const card = el('div', `stat-card ${tone}`);
  card.appendChild(el('div', 'stat-label', label));
  card.appendChild(el('div', 'stat-value', value));
  if (sub) card.appendChild(el('div', 'stat-sub', sub));
  return card;
}

function verdictPill(ok, okText, badText) {
  return el('span', `pill ${ok ? 'pill-ok' : 'pill-bad'}`, ok ? okText : badText);
}

function renderQueryTable(batch) {
  const wrap = el('div', 'table-wrap');
  const table = el('table', 'query-table');
  const thead = el('thead');
  const headRow = el('tr');
  for (const h of ['#', '采样 y(px)', '期望标题', '索引尺实际回答', '核对']) {
    headRow.appendChild(el('th', null, h));
  }
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = el('tbody');
  for (const r of batch.rows) {
    const tr = el('tr', r.ok ? 'row-ok' : 'row-bad');
    tr.appendChild(el('td', 'num', String(r.i)));
    tr.appendChild(el('td', 'num', String(r.y)));
    tr.appendChild(el('td', 'title-cell', `${r.expectedId} · ${r.expectedTitle}`));
    tr.appendChild(el('td', 'title-cell', `${r.actualId} · ${r.actualTitle}`));
    tr.appendChild(el('td', null, r.ok ? '✓' : '✗'));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

function renderChecks(checks) {
  const list = el('ul', 'check-list');
  for (const c of checks) {
    const li = el('li', c.ok ? 'check-ok' : 'check-bad');
    li.appendChild(el('span', 'check-icon', c.ok ? '✓' : '✗'));
    const body = el('div', 'check-body');
    body.appendChild(el('span', 'check-name', c.name));
    if (c.detail) body.appendChild(el('span', 'check-detail', c.detail));
    li.appendChild(body);
    list.appendChild(li);
  }
  return list;
}

/**
 * @param {object} report runFullVerification() 的返回值
 * @param {HTMLElement} root 报告挂载点（#report-root）
 */
export function renderReport(report, root) {
  root.innerHTML = '';
  const { budget, batches, naive, checks, verdict, tie } = report;

  // ---- 汇总卡片 ----
  const summary = el('div', 'summary-grid');
  const e32 = batches.expanded[32];
  const c32 = batches.collapsed[32];
  const e45 = batches.expanded[45];
  const c45 = batches.collapsed[45];

  summary.appendChild(
    card(
      '32 次定位 · 折叠前 / 折叠后',
      `${e32.passed + c32.passed}/${e32.total + c32.total}`,
      `折叠前 ${e32.passed}/${e32.total} · 折叠后 ${c32.passed}/${c32.total}`,
      e32.passed === 32 && c32.passed === 32 ? 'tone-ok' : 'tone-bad',
    ),
  );
  summary.appendChild(
    card(
      '45 次压力查询 · 两状态',
      `${e45.passed + c45.passed}/${e45.total + c45.total}`,
      '复用同一几何快照，定位路径零读取',
      e45.passed === 45 && c45.passed === 45 ? 'tone-ok' : 'tone-bad',
    ),
  );
  summary.appendChild(
    card(
      `优化协议几何读取（预算 ${budget.limit}）`,
      `${budget.headingReads} 次`,
      `每标题两状态最多 ${budget.maxPerHeading} 次 · 容器原点 ${budget.containerReads} 次`,
      budget.withinBudget ? 'tone-ok' : 'tone-bad',
    ),
  );
  summary.appendChild(
    card(
      '朴素全量读取对照 · 32 批',
      `${naive[32].headingReads} 次`,
      `32 查询 × 32 标题 × 2 状态；${naive[32].exceedsBudget ? '超出预算 1984' : '未超预算'}`,
      naive[32].exceedsBudget ? 'tone-bad' : 'tone-ok',
    ),
  );
  summary.appendChild(
    card(
      '朴素全量读取对照 · 45 批',
      `${naive[45].headingReads} 次`,
      '查询数增加后读取随查询数线性增长',
      naive[45].exceedsBudget ? 'tone-bad' : 'tone-ok',
    ),
  );
  summary.appendChild(
    card(
      '同高裁决边界',
      tie.winner === 'h-09' ? 'H09 胜出' : tie.winner,
      `H07/H08/H09 顶部严格相等=${tie.exactEqual}`,
      tie.exactEqual && tie.winner === 'h-09' ? 'tone-ok' : 'tone-bad',
    ),
  );
  root.appendChild(summary);

  // ---- 总裁决 + 检查清单 ----
  const verdictBar = el('div', `verdict-bar ${verdict === 'PASS' ? 'verdict-pass' : 'verdict-fail'}`);
  verdictBar.appendChild(el('span', 'verdict-label', `核验总裁决：${verdict}`));
  verdictBar.appendChild(
    el(
      'span',
      'verdict-meta',
      `共 ${checks.length} 项断言，通过 ${checks.filter((c) => c.ok).length} 项 · ${report.generatedAt}`,
    ),
  );
  root.appendChild(verdictBar);
  root.appendChild(renderChecks(checks));

  // ---- 32 批逐查询核对表（折叠前 / 折叠后）----
  const tablesGrid = el('div', 'tables-grid');
  for (const state of ['expanded', 'collapsed']) {
    const section = el('section', 'batch-section');
    const head = el('div', 'batch-head');
    head.appendChild(
      el('h3', null, state === 'expanded' ? '折叠前 · 32 次定位逐次核对' : '折叠后 · 32 次定位逐次核对'),
    );
    head.appendChild(verdictPill(batches[state][32].passed === 32, '32/32 正确', `${batches[state][32].passed}/32`));
    section.appendChild(head);
    section.appendChild(renderQueryTable(batches[state][32]));
    tablesGrid.appendChild(section);
  }
  root.appendChild(tablesGrid);

  // ---- 45 批失败明细（全部通过时给出摘要）----
  const stress = el('details', 'stress-details');
  stress.appendChild(el('summary', null, '45 次查询批次明细（点击展开；默认仅显示结论）'));
  const stressInner = el('div', 'stress-inner');
  for (const state of ['expanded', 'collapsed']) {
    const b = batches[state][45];
    stressInner.appendChild(
      el(
        'p',
        null,
        `${state === 'expanded' ? '折叠前' : '折叠后'}：${b.passed}/${b.total} 正确` +
          (b.failed.length ? `；失败 ${b.failed.length} 条：${JSON.stringify(b.failed.slice(0, 5))}` : '，无失败。'),
      ),
    );
  }
  stress.appendChild(stressInner);
  root.appendChild(stress);

  // ---- 朴素对照说明表 ----
  const naiveBox = el('div', 'naive-box');
  naiveBox.appendChild(el('h3', null, '为什么朴素实现会超出 1984 预算'));
  const formula = el('p', 'formula');
  formula.textContent =
    '朴素索引尺在每次定位时枚举全部 32 个标题并逐个读取几何位置：' +
    '32 次定位 × 32 个标题 × 2 个折叠状态 = 2048 次标题几何读取（> 1984）；' +
    '查询增至 45 后为 45 × 32 × 2 = 2880 次。' +
    '本实现改为每个折叠状态测量一次、缓存快照并二分解析：两状态合计 64 次标题读取，' +
    '每个标题恰好被读 2 次，与查询数无关。';
  naiveBox.appendChild(formula);
  root.appendChild(naiveBox);
}

/** 供控制台/无头脚本取用的精简结论。 */
export function summarizeReport(report) {
  return {
    verdict: report.verdict,
    checksTotal: report.checks.length,
    checksPassed: report.checks.filter((c) => c.ok).length,
    cachedHeadingReads: report.budget.headingReads,
    budgetLimit: report.budget.limit,
    maxPerHeading: report.budget.maxPerHeading,
    naive32Reads: report.naive[32].headingReads,
    naive45Reads: report.naive[45].headingReads,
    tieWinner: report.tie.winner,
  };
}

export { titleOf };
