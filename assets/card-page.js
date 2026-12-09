// assets/card-page.js
// ---------------------------------------------------------------------------
// Runtime for the standalone explanation page.
//
// Architecture invariant (the heart of the task):
//   * index.html declares exactly TWO top-level reusable templates, one per
//     card family: #tpl-jia and #tpl-yi.
//   * Every one of the 24..37 interleaved slots is produced by cloning one of
//     those templates (template.content.cloneNode(true)) and binding a single
//     approved record to the clone. Growing the slot count never creates new
//     templates and never copies the template set.
//   * Layer 1 (the visible <summary> title) is filled immediately with the
//     card's own code/version.
//   * Layer 2 (the inner <details> body) is instantiated lazily on first
//     open from the allowlist-projected record bound to THAT card element, so
//     a loop closure can never mix another slot's version into the text.
//   * All text is inserted via textContent / createElement; serialized output
//     is audited with assets/safety.js.
// ---------------------------------------------------------------------------

import {
  KINDS,
  MIN_SLOTS,
  MAX_SLOTS,
  DEFAULT_SLOTS,
  buildCardRecords,
  normalizeCount,
  pickApprovedView,
  summarizeKinds,
} from './cards-data.js';
import { auditSerialized, versionTokens, RESTRICTED_MARKERS } from './safety.js';

const board = document.getElementById('card-board');
const countSelect = document.getElementById('count-select');
const boardSummary = document.getElementById('board-summary');
const templateSummary = document.getElementById('template-summary');
const auditStatus = document.getElementById('audit-status');
const auditReport = document.getElementById('audit-report');
const notice = document.getElementById('notice');

const state = {
  count: DEFAULT_SLOTS,
  records: [],
  // id -> record (single source of truth for lazy binding)
  registry: new Map(),
};

// ---------------------------------------------------------------------------
// Small DOM helpers (all text goes through textContent).
// ---------------------------------------------------------------------------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setNotice(message) {
  notice.textContent = message || '';
}

// ---------------------------------------------------------------------------
// Template counting / inspection
// ---------------------------------------------------------------------------

function getTemplates() {
  return Array.from(document.querySelectorAll('template'));
}

function getTopLevelTemplates() {
  // The two样板 are direct children of <body> in index.html.
  return Array.from(document.body.querySelectorAll(':scope > template'));
}

function templateById(id) {
  return document.getElementById(id);
}

// ---------------------------------------------------------------------------
// Card instantiation: clone the family template and bind one record.
// ---------------------------------------------------------------------------

function buildDetailDom(record) {
  const view = pickApprovedView(record);
  const fragment = document.createDocumentFragment();

  const head = el('div', 'card__detail-head');
  head.append(
    el('span', 'card__detail-code', view.code),
    el('span', 'card__detail-version', `本卡版本：${view.version}`),
  );
  fragment.appendChild(head);

  fragment.appendChild(el('h4', 'card__detail-title', view.detailTitle));

  for (const paragraph of view.paragraphs) {
    fragment.appendChild(el('p', 'card__detail-paragraph', paragraph));
  }

  const list = el('ul', 'card__detail-list');
  for (const bullet of view.bullets) {
    list.appendChild(el('li', 'card__detail-bullet', bullet));
  }
  fragment.appendChild(list);

  fragment.appendChild(el('p', 'card__detail-footer', view.footer));
  return fragment;
}

function bindCard(card, record) {
  state.registry.set(record.id, record);

  card.id = record.id;
  card.dataset.cardId = record.id;
  card.dataset.kind = record.kind;
  card.dataset.code = record.code;
  card.dataset.version = record.version;
  card.dataset.template = KINDS[record.kind].templateId;
  card.dataset.instantiated = 'false';

  const glyph = card.querySelector('[data-role="glyph"]');
  if (glyph) glyph.textContent = KINDS[record.kind].glyph;

  const titleText = card.querySelector('[data-role="title-text"]');
  if (titleText) titleText.textContent = record.title;

  const versionTag = card.querySelector('[data-role="version-tag"]');
  if (versionTag) versionTag.textContent = record.version;

  const kicker = card.querySelector('[data-role="kicker"]');
  if (kicker) kicker.textContent = record.kicker;

  const inner = card.querySelector('.layer--inner');
  const innerLabel = card.querySelector('[data-role="inner-label"]');
  const detail = card.querySelector('[data-role="detail"]');
  if (innerLabel) innerLabel.textContent = `展开第二层样板正文 · ${record.code}`;
  if (detail) detail.textContent = '';

  // Lazy instantiation of layer 2. The record is the one bound to this exact
  // card element (via registry + dataset id), never a shared loop variable.
  const ensureDetail = () => {
    if (card.dataset.instantiated === 'true') return;
    const current = state.registry.get(card.dataset.cardId) || record;
    if (!detail) return;
    detail.replaceChildren(buildDetailDom(current));
    card.dataset.instantiated = 'true';
    if (inner) inner.dataset.instantiated = 'true';
  };
  card.__ensureDetail = ensureDetail;

  if (inner) {
    // Clicking the native summary activates the <details>; fill before the
    // browser toggles so the opened layer already contains its own text.
    const summary = inner.querySelector('summary');
    if (summary) {
      summary.addEventListener('click', ensureDetail, { passive: true });
    }
    inner.addEventListener('toggle', () => {
      if (inner.open) ensureDetail();
    });
    // Belt-and-braces for programmatic opening (el.open = true / setAttribute)
    // by an automated verifier: instantiate as soon as the open state appears.
    const openObserver = new MutationObserver(() => {
      if (inner.open) ensureDetail();
    });
    openObserver.observe(inner, { attributes: true, attributeFilter: ['open'] });
  }

  return card;
}

function instantiateCard(cardId) {
  const card = board.querySelector(`[data-card-id="${cssEscape(cardId)}"]`);
  if (!card) return false;
  if (typeof card.__ensureDetail === 'function') card.__ensureDetail();
  const inner = card.querySelector('.layer--inner');
  if (inner) inner.open = true;
  return true;
}

function cssEscape(value) {
  return String(value).replace(/[^a-zA-Z0-9_-]/g, (ch) => `\\${ch}`);
}

function instantiateAll() {
  for (const card of board.querySelectorAll('.card')) {
    if (typeof card.__ensureDetail === 'function') card.__ensureDetail();
    const inner = card.querySelector('.layer--inner');
    if (inner) inner.open = true;
  }
}

function setAllInnerOpen(open) {
  for (const inner of board.querySelectorAll('.layer--inner')) {
    inner.open = open;
    if (open) {
      const card = inner.closest('.card');
      if (card && typeof card.__ensureDetail === 'function') card.__ensureDetail();
    }
  }
}

// ---------------------------------------------------------------------------
// Rendering the slot matrix from the two templates only.
// ---------------------------------------------------------------------------

function render(options = {}) {
  const requested = options.count !== undefined ? options.count : state.count;
  const count = normalizeCount(requested);
  state.count = count;
  state.records = buildCardRecords(count);
  state.registry = new Map(state.records.map((record) => [record.id, record]));

  board.replaceChildren();

  const fragment = document.createDocumentFragment();
  for (const record of state.records) {
    const template = templateById(KINDS[record.kind].templateId);
    if (!template) {
      throw new Error(`Missing top-level template: ${KINDS[record.kind].templateId}`);
    }
    // Clone the reusable family样板; never create a new template element per slot.
    const clone = template.content.cloneNode(true);
    const card = clone.querySelector('.card');
    if (!card) throw new Error(`Template ${template.id} has no .card root`);
    bindCard(card, record);
    fragment.appendChild(card);
  }
  board.appendChild(fragment);

  if (countSelect) countSelect.value = String(count);
  syncUrlCount(count);
  updateSummary();
  runAudit();
  return state.records;
}

// Append one slot using the alternating rule at the next global position.
// This is the explicit "growth must not copy the template set" path.
function addSlot() {
  const nextPosition = state.records.length + 1;
  // buildCardRecords(nextPosition)[nextPosition - 1] is exactly the record for
  // the new final interleaved position (甲 on odd positions, 乙 on even).
  const record = buildCardRecords(nextPosition)[nextPosition - 1];

  state.records.push(record);
  state.registry.set(record.id, record);
  state.count = state.records.length;

  const template = templateById(KINDS[record.kind].templateId);
  const clone = template.content.cloneNode(true);
  const card = clone.querySelector('.card');
  bindCard(card, record);
  board.appendChild(card);

  if (countSelect && state.records.length <= MAX_SLOTS) {
    countSelect.value = String(state.records.length);
  }
  updateSummary();
  runAudit();
  return record;
}

// ---------------------------------------------------------------------------
// URL state + summary bar
// ---------------------------------------------------------------------------

function syncUrlCount(count) {
  try {
    const url = new URL(window.location.href);
    url.searchParams.set('count', String(count));
    // Remove aliases so the canonical parameter wins on reload.
    for (const alias of ['n', 'num', 'total', 'slotCount', 'cards']) {
      url.searchParams.delete(alias);
    }
    window.history.replaceState(null, '', url.toString());
  } catch {
    // file:// or restricted history APIs: rendering still works.
  }
}

function updateSummary() {
  const summary = summarizeKinds(state.records);
  boardSummary.textContent = `卡位 ${summary.total} 个 · 甲 ${summary.jia} · 乙 ${summary.yi}（甲乙交错）`;
  const templates = getTopLevelTemplates();
  templateSummary.textContent = `顶层可复用样板：${templates.length} 个（甲/乙各一）`;
  templateSummary.dataset.count = String(templates.length);
}

// ---------------------------------------------------------------------------
// Serialization + version audit of every layer.
// ---------------------------------------------------------------------------

function versionCheckForCard(card, record) {
  const problems = [];
  const titleText = card.querySelector('[data-role="title-text"]')?.textContent ?? '';
  if (!titleText.includes(record.version)) {
    problems.push({ scope: `${record.id}:title-version`, expected: record.version });
  }
  if (!titleText.includes(record.code)) {
    problems.push({ scope: `${record.id}:title-code`, expected: record.code });
  }
  const detail = card.querySelector('[data-role="detail"]');
  if (card.dataset.instantiated === 'true' && detail) {
    const detailText = detail.textContent ?? '';
    if (!detailText.includes(record.version)) {
      problems.push({ scope: `${record.id}:detail-version`, expected: record.version });
    }
    if (!detailText.includes(record.code)) {
      problems.push({ scope: `${record.id}:detail-code`, expected: record.code });
    }
    const tokens = versionTokens(detailText);
    for (const token of tokens) {
      if (token !== record.version) {
        problems.push({ scope: `${record.id}:foreign-version`, found: token, expected: record.version });
      }
    }
  }
  return problems;
}

function audit() {
  const violations = [];
  const versionMismatches = [];
  const layerReports = [];

  const allTemplates = getTemplates();
  const topLevel = getTopLevelTemplates();
  if (allTemplates.length > 2) {
    violations.push({ scope: 'document:template-count', count: allTemplates.length, limit: 2 });
  }
  if (topLevel.length > 2) {
    violations.push({ scope: 'document:top-level-template-count', count: topLevel.length, limit: 2 });
  }

  for (const template of allTemplates) {
    const serialized = template.innerHTML;
    const result = auditSerialized(serialized);
    layerReports.push({ layer: `template#${template.id || '(unnamed)'}`, clean: result.ok, hitCount: result.hitCount, bytes: serialized.length });
    if (!result.ok) violations.push({ scope: `template#${template.id}`, hits: result.hitCount });
  }

  const cards = Array.from(board.querySelectorAll('.card'));
  for (const card of cards) {
    const id = card.dataset.cardId;
    const record = state.registry.get(id) ?? state.records.find((r) => r.id === id);

    // Whole card serialization (outer layer + inner skeleton + any instantiated text).
    const cardAudit = auditSerialized(card.outerHTML);
    layerReports.push({ layer: `card:${id}`, clean: cardAudit.ok, hitCount: cardAudit.hitCount, bytes: card.outerHTML.length });
    if (!cardAudit.ok) violations.push({ scope: `card:${id}`, hits: cardAudit.hitCount });

    const titleLayer = card.querySelector('.card__title');
    if (titleLayer) {
      const titleAudit = auditSerialized(titleLayer.outerHTML);
      layerReports.push({ layer: `title:${id}`, clean: titleAudit.ok, hitCount: titleAudit.hitCount });
      if (!titleAudit.ok) violations.push({ scope: `title:${id}`, hits: titleAudit.hitCount });
    }

    const innerLayer = card.querySelector('.layer--inner');
    if (innerLayer) {
      const innerAudit = auditSerialized(innerLayer.outerHTML);
      layerReports.push({ layer: `inner:${id}`, clean: innerAudit.ok, hitCount: innerAudit.hitCount });
      if (!innerAudit.ok) violations.push({ scope: `inner:${id}`, hits: innerAudit.hitCount });
    }

    if (record) {
      versionMismatches.push(...versionCheckForCard(card, record));
    } else {
      versionMismatches.push({ scope: `card:${id}:unregistered` });
    }
  }

  // Full live-document serialization: the strongest "any layer's serialized
  // source" check available in the browser.
  const fullDocument = auditSerialized(document.documentElement.outerHTML);

  const ok = violations.length === 0 && versionMismatches.length === 0 && fullDocument.ok && allTemplates.length <= 2;
  const report = {
    ok,
    at: new Date(0).toISOString(), // deterministic placeholder; replaced below
    templateCount: allTemplates.length,
    topLevelTemplateCount: topLevel.length,
    cardCount: cards.length,
    layerChecks: layerReports.length,
    cleanLayers: layerReports.filter((l) => l.clean).length,
    violations,
    versionMismatches,
    fullDocumentClean: fullDocument.ok,
    fullDocumentHits: fullDocument.hitCount,
    restrictedProbeCount: RESTRICTED_MARKERS.length,
  };
  try {
    report.at = new Date().toISOString();
  } catch {
    report.at = 'unknown';
  }
  return report;
}

function renderAuditReport(report) {
  auditStatus.textContent = report.ok
    ? `序列化自检：通过（${report.cleanLayers}/${report.layerChecks} 层干净，整页扫描 ${report.fullDocumentHits} 命中）`
    : '序列化自检：发现问题（详见报告）';
  auditStatus.className = `status-pill ${report.ok ? 'status-pill--ok' : 'status-pill--bad'}`;

  const rows = [];
  const summaryLine = el('p', 'audit-summary-line');
  summaryLine.textContent = report.ok
    ? `结论：${report.cardCount} 张卡位、${report.templateCount} 个顶层样板；全部受检序列化层只含获准内容，标题与展开文字版本一一对应。`
    : `结论：未通过。违规 ${report.violations.length} 项，版本不一致 ${report.versionMismatches.length} 项。`;
  rows.push(summaryLine);

  const table = el('table', 'audit-table');
  const head = el('thead');
  const headRow = el('tr');
  for (const label of ['检查项', '结果', '计数']) {
    headRow.appendChild(el('th', null, label));
  }
  head.appendChild(headRow);
  table.appendChild(head);

  const body = el('tbody');
  const addRow = (name, ok, countText) => {
    const tr = el('tr');
    tr.append(
      el('td', null, name),
      el('td', ok ? '通过' : '未通过', `audit-result ${ok ? 'audit-result--ok' : 'audit-result--bad'}`),
      el('td', null, String(countText)),
    );
    body.appendChild(tr);
  };
  addRow('顶层可复用样板数量（上限 2）', report.templateCount <= 2, `${report.templateCount} 个`);
  addRow('各样板 / 卡片 / 标题层 / 内层序列化扫描', report.violations.length === 0, `${report.cleanLayers}/${report.layerChecks} 层干净`);
  addRow('整份文档序列化扫描', report.fullDocumentClean, `${report.fullDocumentHits} 处命中`);
  addRow('标题与展开文字版本对应', report.versionMismatches.length === 0, `${report.versionMismatches.length} 处不一致`);
  table.appendChild(body);
  rows.push(table);

  if (!report.ok) {
    const detail = el('pre', 'audit-detail');
    detail.textContent = JSON.stringify(
      { violations: report.violations, versionMismatches: report.versionMismatches },
      null,
      2,
    );
    rows.push(detail);
  }

  auditReport.replaceChildren(...rows);
  window.__CARD_AUDIT__ = report;
  return report;
}

function runAudit() {
  const report = audit();
  return renderAuditReport(report);
}

// ---------------------------------------------------------------------------
// Toolbar wiring + URL entry.
// ---------------------------------------------------------------------------

function populateCountSelect() {
  if (!countSelect) return;
  const options = [];
  for (let n = MIN_SLOTS; n <= MAX_SLOTS; n += 1) {
    const option = document.createElement('option');
    option.value = String(n);
    option.textContent = `${n} 个卡位`;
    options.push(option);
  }
  countSelect.replaceChildren(...options);
}

function readCountFromUrl() {
  try {
    const params = new URLSearchParams(window.location.search);
    for (const alias of ['count', 'n', 'num', 'total', 'slotCount', 'cards']) {
      if (params.has(alias)) return params.get(alias);
    }
  } catch {
    /* ignore */
  }
  return null;
}

function init() {
  populateCountSelect();

  const rawUrlCount = readCountFromUrl();
  let initialCount = DEFAULT_SLOTS;
  if (rawUrlCount !== null) {
    const parsed = Number.parseInt(String(rawUrlCount).trim(), 10);
    if (Number.isFinite(parsed) && (parsed < MIN_SLOTS || parsed > MAX_SLOTS)) {
      const clamped = normalizeCount(parsed);
      setNotice(`URL 卡位参数 ${rawUrlCount} 超出 ${MIN_SLOTS}–${MAX_SLOTS} 范围，已按边界调整为 ${clamped}。`);
      initialCount = clamped;
    } else {
      initialCount = normalizeCount(rawUrlCount);
    }
  }

  if (countSelect) {
    countSelect.addEventListener('change', () => {
      const next = normalizeCount(countSelect.value);
      setNotice('');
      render({ count: next });
    });
  }

  document.getElementById('expand-all-btn')?.addEventListener('click', () => {
    setAllInnerOpen(true);
    runAudit();
  });
  document.getElementById('collapse-all-btn')?.addEventListener('click', () => {
    setAllInnerOpen(false);
  });
  document.getElementById('add-slot-btn')?.addEventListener('click', () => {
    const record = addSlot();
    setNotice(`已追加卡位 ${record.code}（第 ${state.records.length} 位，${KINDS[record.kind].glyph} 类）；顶层样板仍为 ${getTopLevelTemplates().length} 个，未复制整套样板。`);
  });
  document.getElementById('rerun-audit-btn')?.addEventListener('click', () => {
    instantiateAll();
    const report = runAudit();
    setNotice(report.ok ? '完整自检通过：所有层序列化内容仅含获准信息，版本全部对应。' : '自检发现问题，请查看报告。');
  });

  render({ count: initialCount });

  // Public API used by the real browser test runner and by manual console
  // verification. It is intentionally small and read-mostly.
  window.CardPage = Object.freeze({
    render,
    setCount: (n) => render({ count: n }),
    addSlot,
    instantiateCard,
    instantiateAll,
    expandAllInner: () => setAllInnerOpen(true),
    collapseAllInner: () => setAllInnerOpen(false),
    audit: runAudit,
    getRecords: () => state.records.slice(),
    getState: () => ({ count: state.count, cardCount: state.records.length, templateCount: getTemplates().length }),
    TEMPLATE_IDS: Object.freeze([KINDS.jia.templateId, KINDS.yi.templateId]),
    MIN_SLOTS,
    MAX_SLOTS,
  });

  // Signal that the entry is ready for automated verification.
  document.documentElement.dataset.cardPageReady = 'true';
  window.dispatchEvent(new CustomEvent('cardpage:ready'));
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
