/*
 * 浏览器入口逻辑：把 src/core.js 的事务化核验能力接到 index.html 的工作台 UI。
 * 全部数据为内存中的合成数据；所有用户可见文本均通过 textContent / createTextNode 写入。
 */
import {
  CardStore,
  makeInteractiveSeedCards,
  normalizeAlias,
  buildSwapIntents,
  buildRotationIntents,
  checkDualEntries,
  runConsistencyDrill,
  runThreePhaseDrill,
  benchmarkThreePhase,
  benchmarkSearch,
  runBuiltinSelfCheck,
  BatchValidationError,
} from './core.js';

/* ---------------- 极简 DOM 构造助手 ---------------- */
function h(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class' || key === 'className') {
      node.className = value;
    } else if (key === 'dataset') {
      Object.assign(node.dataset, value);
    } else if (key === 'value') {
      node.value = value;
    } else if (key === 'text') {
      node.textContent = value;
    } else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'style' && typeof value === 'object') {
      Object.assign(node.style, value);
    } else {
      node.setAttribute(key, value === true ? '' : String(value));
    }
  }
  const append = (kid) => {
    if (kid === null || kid === undefined || kid === false) return;
    if (Array.isArray(kid)) { kid.forEach(append); return; }
    node.appendChild(typeof kid === 'string' || typeof kid === 'number'
      ? document.createTextNode(String(kid))
      : kid);
  };
  kids.forEach(append);
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function badge(text, tone = 'gray') {
  return h('span', { class: `badge ${tone}` }, text);
}

function checkMark(ok) {
  return h('span', { class: `mark ${ok ? 'yes' : 'no'}` }, ok ? '✓' : '✕');
}

function toast(message, tone = '') {
  const root = document.getElementById('toast-root');
  const item = h('div', { class: `toast ${tone}` }, message);
  root.appendChild(item);
  window.setTimeout(() => {
    item.style.opacity = '0';
    item.style.transition = 'opacity .25s ease';
    window.setTimeout(() => item.remove(), 300);
  }, 3600);
}

function errorText(err) {
  if (err instanceof BatchValidationError) {
    return `[${err.code}] ${err.message}`;
  }
  return err && err.message ? err.message : String(err);
}

/* ---------------- 应用状态 ---------------- */
const store = new CardStore(makeInteractiveSeedCards());
const draft = []; // [{bizCode, newAlias}]
let currentDrillN = 32;
const lastSearch = { biz: null, alias: null };

window.__materialApp = { store, runConsistencyDrill, runThreePhaseDrill };

/* ---------------- 内置自检徽标 ---------------- */
function renderSelfCheck() {
  const badgeEl = document.getElementById('self-check-badge');
  const result = runBuiltinSelfCheck();
  clear(badgeEl);
  if (result.ok) {
    badgeEl.classList.remove('pending', 'bad');
    badgeEl.classList.add('ok');
    badgeEl.textContent = `内置自检通过 · ${result.checks.length}/${result.checks.length} 项`;
    badgeEl.title = result.checks.map((c) => `${c.ok ? '✓' : '✕'} ${c.name}${c.detail ? `（${c.detail}）` : ''}`).join('\n');
  } else {
    badgeEl.classList.remove('pending', 'ok');
    badgeEl.classList.add('bad');
    const failed = result.checks.filter((c) => !c.ok);
    badgeEl.textContent = `内置自检未通过 · ${failed.length} 项失败`;
    badgeEl.title = failed.map((c) => `${c.name}: ${c.detail}`).join('\n');
  }
  return result;
}

/* ---------------- 验收一面板 ---------------- */
function renderDrillA() {
  const box = document.getElementById('drill-a-result');
  const drill = runConsistencyDrill(32);
  clear(box);
  box.classList.remove('placeholder');
  box.classList.add(drill.restored && drill.allFinalOwnersCorrect ? 'good' : 'bad');

  const legacy = drill.legacy;
  const exampleRows = ['YW-0001', 'YW-0032'].map((biz) => {
    const c = drill.finalOwners.find((x) => x.bizCode === biz);
    return h('tr', {},
      h('td', { class: 'mono-cell' }, c.bizCode),
      h('td', { class: 'mono-cell' }, `「${c.name}」`),
      h('td', {}, `${c.expectedOwner}（别名入口读到：${c.aliasEntryOwner}）`),
      h('td', {}, c.ok ? badge('一致', 'ok') : badge('不一致', 'bad')),
    );
  });

  box.appendChild(h('div', { class: 'stat-row' },
    h('div', { class: 'stat' },
      h('div', { class: 'num old' }, String(legacy.totalTxns)),
      h('div', { class: 'lbl' }, '旧实现写事务（题面记录）'),
      h('div', { class: 'sub' }, `改名 ${legacy.breakdown.renameTxns} + 回退 ${legacy.breakdown.rollbackTxns} + 批次日志 ${legacy.breakdown.batchTxns}`)),
    h('div', { class: 'stat' },
      h('div', { class: 'num new' }, String(drill.newTotalTxns)),
      h('div', { class: 'lbl' }, '新引擎同轮写事务'),
      h('div', { class: 'sub' }, `提交 ${drill.commitTxns}（${drill.commit.txnId}）+ 撤回 ${drill.withdrawTxns}（${drill.withdrawal.txnId}）`)),
    h('div', { class: 'stat' },
      h('div', { class: 'num' }, `${drill.afterCommit.checked}/32`),
      h('div', { class: 'lbl' }, '提交后双入口交叉一致'),
      h('div', { class: 'sub' }, `单批事务内含 ${drill.commit.txnStatements} 条写语句`)),
  ));

  box.appendChild(h('ul', { class: 'check-list' },
    h('li', {}, checkMark(drill.afterCommit.ok && drill.allFinalOwnersCorrect),
      h('div', {},
        h('div', {}, '改名成功：两个入口都读到最终所有者'),
        h('div', { class: 'detail' }, `批次 ${drill.commit.batchId} 在单个写事务内提交；业务编号入口与别名入口对 32 张卡逐条交叉核验全部一致。`))),
    h('li', {}, checkMark(drill.restored && drill.afterWithdraw.ok),
      h('div', {},
        h('div', {}, '批次撤回：两个入口保持原状'),
        h('div', { class: 'detail' }, `撤回事务 ${drill.withdrawal.txnId} 恢复提交前快照；32 张卡与初始合成快照逐卡相等，双入口核验通过。`))),
    h('li', {}, checkMark(legacy.totalTxns === 129 && legacy.restored),
      h('div', {},
        h('div', {}, '旧实现对照仿真真实复现 129 个写事务'),
        h('div', { class: 'detail' }, '旧路径每张卡改名/回退各 2 个自动提交写事务（主表 + 别名索引），32×4=128，加 1 条批次日志 = 129；仿真执行后状态回到初始。'))),
  ));

  box.appendChild(h('label', { class: 'field-label' }, '代表性「名称 → 最终所有者」（提交态）'));
  const table = h('div', { class: 'table-scroll', style: { border: '1px solid var(--line)', borderRadius: '8px' } },
    h('table', { class: 'data plan-ops' },
      h('thead', {}, h('tr', {}, h('th', {}, '业务编号'), h('th', {}, '被查询的别名'), h('th', {}, '两个入口读到的所有者'), h('th', {}, '核验'))),
      h('tbody', {}, exampleRows)));
  box.appendChild(table);
}

/* ---------------- 验收二面板 ---------------- */
function renderDrillB(n) {
  currentDrillN = n;
  const box = document.getElementById('drill-b-result');
  const current = document.getElementById('drill-b-current');
  current.textContent = `当前：${n} 张`;
  document.querySelectorAll('[data-drill-n]').forEach((btn) => {
    btn.classList.toggle('active', Number(btn.dataset.drillN) === n);
  });

  const drill = runThreePhaseDrill(n);
  clear(box);
  box.classList.remove('placeholder');
  box.classList.add(drill.withinBudget && drill.finalCorrect ? 'good' : 'bad');

  box.appendChild(h('div', { class: 'stat-row' },
    h('div', { class: 'stat' },
      h('div', { class: 'num budget' }, String(drill.totalTxns)),
      h('div', { class: 'lbl' }, '三阶段合计写事务（实测）'),
      h('div', { class: 'sub' }, '每阶段恰好 1 个提交事务')),
    h('div', { class: 'stat' },
      h('div', { class: 'num' }, `≤ ${drill.budget}`),
      h('div', { class: 'lbl' }, '题面预算上限'),
      h('div', { class: 'sub' }, drill.withinBudget ? '满足验收（余量 1）' : '超出预算')),
    h('div', { class: 'stat' },
      h('div', { class: 'num new' }, drill.elapsedMs < 100 ? '<100ms' : `${drill.elapsedMs.toFixed(1)}ms`),
      h('div', { class: 'lbl' }, `${n} 张三阶段演练耗时`),
      h('div', { class: 'sub' }, `事务内写语句 ${drill.ledger.statements} 条（O(N) 工作量仍在）`)),
  ));

  box.appendChild(h('div', { style: { marginTop: '10px' } },
    drill.withinBudget && drill.finalCorrect
      ? badge(`验收通过：${drill.totalTxns} ≤ ${drill.budget}，且最终轮换结果正确`, 'ok')
      : badge('验收未通过，请查看阶段明细', 'bad')));

  const timeline = h('ul', { class: 'timeline' });
  for (const phase of drill.phases) {
    const done = phase.dualEntriesOk && (phase.key !== 'withdraw' || phase.restoredToOriginal) && (phase.key !== 'rotate-again' || phase.finalCorrect);
    timeline.appendChild(h('li', { class: done ? 'done' : '' },
      h('span', { class: 'node' }, String(phase.index)),
      h('div', { class: 't-title' },
        phase.name,
        badge(`写事务 +${phase.txnsAdded}`, 'info'),
        done ? badge('状态核验通过', 'ok') : badge('核验异常', 'bad')),
      h('div', { class: 't-desc' }, phase.description),
      h('div', { class: 't-meta' },
        `${phase.batchId} · 事务 ${phase.txnId}${phase.withdrawTxnId ? ` / 撤回事务 ${phase.withdrawTxnId}` : ''}` +
        (phase.movedCount ? ` · 改名 ${phase.movedCount} 张` : '') +
        (phase.restoredToOriginal ? ' · 已逐卡恢复原状' : '') +
        (phase.finalCorrect ? ' · 最终映射正确' : ''))));
  }
  box.appendChild(timeline);

  box.appendChild(h('ul', { class: 'check-list' },
    h('li', {}, checkMark(drill.restoredAfterPhase2),
      h('div', {}, '阶段 2 撤回后两个入口保持原状', h('div', { class: 'detail' }, '与阶段开始前的初始快照逐卡相等。'))),
    h('li', {}, checkMark(drill.dualEntriesAllOk),
      h('div', {}, '三个阶段后双入口索引始终交叉一致', h('div', { class: 'detail' }, `规模 n=${n}，checkDualEntries 全量通过。`)))));
}

function renderScaleTable() {
  const host = document.getElementById('scale-table');
  clear(host);
  const report = benchmarkThreePhase([32, 45, 1000, 5000]);
  const rows = report.map((r) => h('tr', {},
    h('td', { class: 'mono-cell' }, `${r.n} 张${r.n === 32 || r.n === 45 ? '（题面验收规模）' : ''}`),
    h('td', { class: 'mono-cell' }, String(r.totalTxns)),
    h('td', {}, r.withinBudget ? badge('≤4 通过', 'ok') : badge('超预算', 'bad')),
    h('td', { class: 'mono-cell' }, `${r.elapsedMs} ms`),
    h('td', { class: 'mono-cell' }, String(r.statements))));
  host.appendChild(h('div', { class: 'table-scroll', style: { marginTop: '12px' } },
    h('table', { class: 'data plan-ops' },
      h('thead', {}, h('tr', {},
        h('th', {}, '规模'), h('th', {}, '三阶段写事务'), h('th', {}, '预算核验'), h('th', {}, '耗时'), h('th', {}, '事务内写语句'))),
      h('tbody', {}, rows))));

  const aliasBench = benchmarkSearch(5000, 'alias');
  const bizBench = benchmarkSearch(5000, 'biz');
  document.getElementById('perf-line').textContent =
    `性能实测（本机浏览器/Node 同源核心）：5000 张卡全量别名检索 ${aliasBench.hits}/${aliasBench.searches} 命中，` +
    `${aliasBench.elapsedMs}ms（约 ${aliasBench.perSearchUs}µs/次）；业务编号检索 ${bizBench.elapsedMs}ms。` +
    '事务数恒定为 3，写入语句与耗时随卡数线性增长。';
}

/* ---------------- 双入口检索 ---------------- */
function renderSearchResult(kind, value) {
  const box = document.getElementById(kind === 'biz' ? 'search-biz-result' : 'search-alias-result');
  clear(box);
  box.classList.remove('placeholder', 'good', 'bad', 'warn');
  const query = String(value || '').trim();
  if (!query) {
    box.classList.add('placeholder');
    box.textContent = kind === 'biz' ? '请输入业务编号后检索。' : '请输入别名后检索。';
    return;
  }

  const card = kind === 'biz' ? store.searchByBizCode(query) : store.searchByAlias(query);
  if (!card) {
    box.classList.add('bad');
    box.appendChild(h('div', { style: { fontWeight: '700', marginBottom: '4px' } },
      `未检索到${kind === 'biz' ? '业务编号' : '别名'}「${query}」`));
    box.appendChild(h('div', { class: 'detail' }, '合成台账中没有该键；可点击下方快捷词，或先在工作台提交批次改变名称归属。'));
    return;
  }

  box.classList.add('good');
  const cross = kind === 'biz'
    ? store.searchByAlias(card.alias)
    : store.searchByBizCode(card.bizCode);
  const crossOk = cross && cross.bizCode === card.bizCode && cross.alias === card.alias;

  const dl = h('dl', { class: 'kv' },
    h('dt', {}, '业务编号'), h('dd', { class: 'mono' }, card.bizCode),
    h('dt', {}, '当前别名'), h('dd', { class: 'mono' }, `「${card.alias}」`),
    h('dt', {}, '所有者'), h('dd', {}, card.owner),
    h('dt', {}, '素材标题'), h('dd', {}, card.title));
  box.appendChild(dl);
  box.appendChild(h('div', { style: { marginTop: '8px' } },
    crossOk
      ? badge(`另一入口交叉读取一致：${kind === 'biz' ? `别名「${card.alias}」→ ${cross.bizCode}` : `业务编号 ${card.bizCode} → 别名「${cross.alias}」`}`, 'ok')
      : badge('两入口交叉不一致', 'bad')));
}

function runSearch(kind) {
  const input = document.getElementById(kind === 'biz' ? 'search-biz-input' : 'search-alias-input');
  const value = input.value;
  lastSearch[kind] = value;
  renderSearchResult(kind, value);
}

function renderChips() {
  const bizChips = document.getElementById('biz-chips');
  const aliasChips = document.getElementById('alias-chips');
  clear(bizChips);
  clear(aliasChips);
  for (const card of store.cards()) {
    bizChips.appendChild(h('button', {
      type: 'button', class: 'chip',
      onclick: () => {
        document.getElementById('search-biz-input').value = card.bizCode;
        runSearch('biz');
      },
    }, card.bizCode));
    aliasChips.appendChild(h('button', {
      type: 'button', class: 'chip',
      onclick: () => {
        document.getElementById('search-alias-input').value = card.alias;
        runSearch('alias');
      },
    }, card.alias));
  }
}

function renderConsistencyNote() {
  const host = document.getElementById('search-consistency');
  const report = checkDualEntries(store.cards());
  clear(host);
  const box = h('div', { class: `result-box ${report.ok ? 'good' : 'bad'}` });
  box.appendChild(h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' } },
    report.ok ? badge(`手工台账双入口全局一致性：通过（${report.checked}/${report.checked} 卡）`, 'ok')
      : badge('双入口存在不一致', 'bad'),
    h('span', { class: 'hint' }, `台账版本 v${store.version} · 已提交批次 ${store.batches.size} 个 · 监听刷新已接入`)));
  host.appendChild(box);
}

/* ---------------- 批次工作台 ---------------- */
function renderSelectOptions() {
  const select = document.getElementById('batch-biz-select');
  const previous = select.value;
  clear(select);
  for (const card of store.cards()) {
    select.appendChild(h('option', { value: card.bizCode }, `${card.bizCode} · 现别名「${card.alias}」· ${card.owner}`));
  }
  if (previous && store.searchByBizCode(previous)) select.value = previous;
}

function renderDraft() {
  const list = document.getElementById('draft-list');
  clear(list);
  if (draft.length === 0) {
    list.appendChild(h('li', { class: 'draft-empty' }, '草稿为空：从上方选择卡片添加改名行，或使用「填入交换示例 / 整批轮换」。'));
    return;
  }
  const cardsByBiz = new Map(store.cards().map((c) => [c.bizCode, c]));
  draft.forEach((row, idx) => {
    const current = cardsByBiz.get(row.bizCode);
    const input = h('input', {
      class: 'input', type: 'text', value: row.newAlias ?? '',
      placeholder: '目标别名', maxlength: '40',
      oninput: (e) => { draft[idx].newAlias = e.target.value; },
    });
    list.appendChild(h('li', { class: 'draft-row' },
      h('div', { class: 'from' },
        h('div', { style: { fontWeight: '700', color: 'var(--ink)' } }, row.bizCode),
        h('div', {}, current ? `现名「${current.alias}」` : '卡片已不在台账')),
      input,
      h('button', {
        type: 'button', class: 'btn tiny danger-ghost',
        onclick: () => { draft.splice(idx, 1); renderDraft(); },
      }, '移除')));
  });
}

function renderPlanResult(contentNode, tone = '') {
  const box = document.getElementById('plan-result');
  clear(box);
  box.classList.remove('placeholder', 'good', 'bad', 'warn');
  if (tone) box.classList.add(tone);
  if (typeof contentNode === 'string') box.textContent = contentNode;
  else box.appendChild(contentNode);
  return box;
}

function renderPlan(plan) {
  const frag = document.createDocumentFragment();
  frag.appendChild(h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' } },
    badge(`计划类型：${plan.kindLabel}`, plan.kind === 'noop' ? 'gray' : 'ok'),
    badge(`改名 ${plan.movedCount} 张`, 'info'),
    plan.noopCount ? badge(`无变化 ${plan.noopCount} 行`, 'gray') : null));

  if (plan.cycles.length > 0) {
    frag.appendChild(h('label', { class: 'field-label' }, '识别到的置换环（同批占用名称交换/轮换）'));
    for (const cycle of plan.cycles) {
      const chain = cycle.map((node) => `${node.fromAlias}→${node.toAlias}(${node.bizCode})`).join(' ；');
      frag.appendChild(h('div', { style: { marginBottom: '4px' } },
        h('span', { class: 'cycle-tag' }, `${cycle.length} 环`),
        h('span', { class: 'mono', style: { fontSize: '12px', color: 'var(--ink-2)' } }, chain)));
    }
  }

  if (plan.operations.length > 0) {
    const rows = plan.operations.map((op) => h('tr', {},
      h('td', { class: 'mono-cell' }, op.bizCode),
      h('td', { class: 'mono-cell' }, `「${op.fromAlias}」`),
      h('td', { style: { textAlign: 'center', color: 'var(--ink-3)' } }, '→'),
      h('td', { class: 'mono-cell' }, `「${op.toAlias}」`),
      h('td', {}, op.owner)));
    frag.appendChild(h('div', { class: 'table-scroll', style: { marginTop: '10px' } },
      h('table', { class: 'data plan-ops' },
        h('thead', {}, h('tr', {}, h('th', {}, '业务编号'), h('th', {}, '原别名'), h('th', {}, ''), h('th', {}, '目标别名'), h('th', {}, '所有者'))),
        h('tbody', {}, rows))));
  } else {
    frag.appendChild(h('p', { class: 'card-desc', style: { marginTop: '10px' } }, '本批次所有意图都与现别名相同，提交只会写入一条批次记录，台账名称不变。'));
  }
  renderPlanResult(frag, 'good');
}

function renderPlanError(err) {
  const frag = document.createDocumentFragment();
  frag.appendChild(h('div', { style: { fontWeight: '700', color: 'var(--bad)', marginBottom: '6px' } }, '计划被整批拒绝（未产生任何写事务）'));
  frag.appendChild(h('div', { class: 'mono', style: { fontSize: '12.5px', whiteSpace: 'pre-wrap' } }, errorText(err)));
  if (err && err.details && Object.keys(err.details).length) {
    frag.appendChild(h('div', { class: 'detail', style: { marginTop: '6px' } },
      `详情：${JSON.stringify(err.details)}`));
  }
  renderPlanResult(frag, 'bad');
}

/* ---------------- 台账表格 ---------------- */
function renderTable() {
  const tbody = document.getElementById('cards-tbody');
  clear(tbody);
  const cards = store.cards();
  document.getElementById('cards-count-hint').textContent = `共 ${cards.length} 张合成卡 · 点击行按业务编号检索`;
  for (const card of cards) {
    const row = h('tr', {
      onclick: () => {
        document.getElementById('search-biz-input').value = card.bizCode;
        runSearch('biz');
        document.getElementById('search-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
      },
    },
      h('td', { class: 'mono-cell' }, card.bizCode),
      h('td', { class: 'mono-cell' }, `「${card.alias}」`),
      h('td', {}, card.owner),
      h('td', { class: 'wrap-cell' }, card.title),
      h('td', {}, h('div', { class: 'row-actions' },
        h('button', {
          type: 'button', class: 'btn tiny',
          onclick: (e) => { e.stopPropagation(); document.getElementById('search-biz-input').value = card.bizCode; runSearch('biz'); },
        }, '按编号查'),
        h('button', {
          type: 'button', class: 'btn tiny',
          onclick: (e) => { e.stopPropagation(); document.getElementById('search-alias-input').value = card.alias; runSearch('alias'); },
        }, '按别名查'))));
    tbody.appendChild(row);
  }
}

const TX_KIND_LABEL = {
  batch_commit: '批次提交',
  batch_withdraw: '批次撤回',
};

function renderLedger() {
  const stats = store.ledger.summary();
  const statsHost = document.getElementById('ledger-stats');
  clear(statsHost);
  statsHost.appendChild(h('div', { class: 'ledger-stat' }, h('div', { class: 'n', style: { color: 'var(--ok)' } }, String(stats.committed)), h('div', { class: 'l' }, '已提交写事务')));
  statsHost.appendChild(h('div', { class: 'ledger-stat' }, h('div', { class: 'n', style: { color: stats.aborted ? 'var(--bad)' : 'var(--ink-3)' } }, String(stats.aborted)), h('div', { class: 'l' }, '已中止事务')));
  statsHost.appendChild(h('div', { class: 'ledger-stat' }, h('div', { class: 'n' }, String(stats.statements)), h('div', { class: 'l' }, '事务内写语句')));
  statsHost.appendChild(h('div', { class: 'ledger-stat' }, h('div', { class: 'n' }, String(store.batches.size)), h('div', { class: 'l' }, '批次记录')));

  const tbody = document.getElementById('ledger-tbody');
  clear(tbody);
  const txns = [...store.ledger.txns].reverse();
  if (txns.length === 0) {
    tbody.appendChild(h('tr', {}, h('td', { colspan: '7', style: { textAlign: 'center', color: 'var(--ink-3)', padding: '22px' } }, '尚无写事务：提交或撤回一个批次后，这里会出现事务边界记录。')));
    return;
  }
  for (const txn of txns) {
    const tone = txn.status === 'committed' ? 'ok' : txn.status === 'aborted' ? 'bad' : 'gray';
    const statusText = txn.status === 'committed' ? '已提交' : txn.status === 'aborted' ? '已中止' : '进行中';
    tbody.appendChild(h('tr', {},
      h('td', { class: 'mono-cell' }, txn.id),
      h('td', {}, TX_KIND_LABEL[txn.kind] || txn.kind),
      h('td', { class: 'wrap-cell' }, txn.label || '—'),
      h('td', { class: 'mono-cell' }, txn.batchId || '—'),
      h('td', { class: 'mono-cell' }, String(txn.statements)),
      h('td', {}, badge(statusText, tone)),
      h('td', { class: 'mono-cell', style: { fontSize: '11.5px' } }, txn.finishedAt || txn.startedAt)));
  }
}

function refreshAfterMutation() {
  renderTable();
  renderLedger();
  renderChips();
  renderConsistencyNote();
  renderSelectOptions();
  if (lastSearch.biz !== null) renderSearchResult('biz', lastSearch.biz);
  if (lastSearch.alias !== null) renderSearchResult('alias', lastSearch.alias);
}

/* ---------------- 事件绑定与初始化 ---------------- */
function bindEvents() {
  document.getElementById('btn-drill-a').addEventListener('click', () => {
    renderDrillA();
    toast('验收一演练已重新运行（32 卡，独立台账）', 'ok');
  });

  document.querySelectorAll('[data-drill-n]').forEach((btn) => {
    btn.addEventListener('click', () => renderDrillB(Number(btn.dataset.drillN)));
  });

  document.getElementById('btn-search-biz').addEventListener('click', () => runSearch('biz'));
  document.getElementById('btn-search-alias').addEventListener('click', () => runSearch('alias'));
  document.getElementById('search-biz-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') runSearch('biz'); });
  document.getElementById('search-alias-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') runSearch('alias'); });

  document.getElementById('btn-add-row').addEventListener('click', () => {
    const bizSelect = document.getElementById('batch-biz-select');
    const aliasInput = document.getElementById('batch-alias-input');
    const bizCode = bizSelect.value;
    const rawAlias = aliasInput.value;
    try {
      // 复用核心规范化做即时反馈；planBatch 提交时还会再校验一次
      normalizeAlias(rawAlias);
    } catch (err) {
      toast(errorText(err), 'bad');
      return;
    }
    if (draft.some((r) => r.bizCode === bizCode)) {
      toast(`业务编号 ${bizCode} 已在草稿中：一张卡同一轮只能有一个目标`, 'bad');
      return;
    }
    draft.push({ bizCode, newAlias: rawAlias });
    aliasInput.value = '';
    renderDraft();
    aliasInput.focus();
  });
  document.getElementById('batch-alias-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') document.getElementById('btn-add-row').click();
  });

  document.getElementById('btn-fill-swap').addEventListener('click', () => {
    draft.length = 0;
    draft.push(...buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002'));
    renderDraft();
    renderPlanResult('已填入交换意图：YW-0001 与 YW-0002 互换当前别名。点击「校验计划」查看 2 环，或直接提交。', '');
  });
  document.getElementById('btn-fill-rotate').addEventListener('click', () => {
    draft.length = 0;
    draft.push(...buildRotationIntents(store.cards(), 1));
    renderDraft();
    renderPlanResult('已填入 8 张卡的整批轮换意图（单一 8 环）。点击「校验计划」查看环结构，或直接提交。', '');
  });
  document.getElementById('btn-clear-draft').addEventListener('click', () => {
    draft.length = 0;
    renderDraft();
    renderPlanResult('草稿已清空。', '');
  });

  document.getElementById('btn-preview').addEventListener('click', () => {
    if (draft.length === 0) {
      renderPlanError(new BatchValidationError('EMPTY_BATCH', '草稿为空：请先添加改名意图'));
      return;
    }
    try {
      const plan = store.preview(draft.map((r) => ({ ...r })));
      renderPlan(plan);
    } catch (err) {
      renderPlanError(err);
    }
  });

  document.getElementById('btn-commit').addEventListener('click', () => {
    if (draft.length === 0) {
      renderPlanError(new BatchValidationError('EMPTY_BATCH', '草稿为空：没有可提交的改名意图'));
      return;
    }
    const intents = draft.map((r) => ({ bizCode: r.bizCode, newAlias: r.newAlias }));
    try {
      const result = store.commitBatch(intents, { label: `工作台批次 ${new Date().toLocaleTimeString('zh-CN')}` });
      draft.length = 0;
      renderDraft();
      renderPlan(result.plan);
      const box = document.getElementById('plan-result');
      box.classList.remove('good');
      box.classList.add('good');
      const summary = h('div', { style: { marginTop: '8px', fontWeight: '700', color: 'var(--ok)' } },
        `✓ 已原子提交 ${result.batchId} / 事务 ${result.txnId}：本批次计 1 个写事务，事务内 ${result.txnStatements} 条写语句。`);
      box.appendChild(summary);
      refreshAfterMutation();
      toast(`批次已提交：1 个写事务，${result.plan.movedCount} 张卡改名`, 'ok');
    } catch (err) {
      renderPlanError(err);
      toast(`提交被拒绝：${err.message}`, 'bad');
    }
  });

  document.getElementById('btn-withdraw').addEventListener('click', () => {
    try {
      const w = store.withdrawLatest({ label: `工作台撤回 ${new Date().toLocaleTimeString('zh-CN')}` });
      refreshAfterMutation();
      renderPlanResult(`✓ 已撤回 ${w.batchId} / 恢复事务 ${w.txnId}：台账与两个检索入口已恢复到该批次提交前状态（本撤回计 1 个写事务）。`, 'good');
      toast(`已撤回最近批次 ${w.batchId}，双入口恢复原状`, 'ok');
    } catch (err) {
      toast(errorText(err), 'bad');
    }
  });
}

function init() {
  bindEvents();
  renderSelfCheck();
  renderDrillA();
  renderDrillB(32);
  renderScaleTable();
  renderSelectOptions();
  renderDraft();
  renderChips();
  renderTable();
  renderLedger();
  renderConsistencyNote();
  renderSearchResult('biz', '');
  renderSearchResult('alias', '');
}

init();
