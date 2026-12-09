// app.js —— 浏览器交互入口；只使用本地合成数据。

import { UnitStore } from './unitStore.js';
import { DiagnosticLocator } from './locator.js';
import { renderLineHtml, escapeHtml } from './highlighter.js';
import {
  UNIT_A_ID,
  UNIT_B_ID,
  UNIT_A_TEXT,
  UNIT_B_TEXT,
  SAMPLE_STATEMENTS,
  buildReversalStatements,
} from './samples.js';

// 载入计数直接读取 UnitStore#loadCount / totalLoads；重置环境即归零。

function createEnvironment() {
  const store = new UnitStore();
  store.register(UNIT_A_ID, () => Promise.resolve(UNIT_A_TEXT));
  store.register(UNIT_B_ID, () => Promise.resolve(UNIT_B_TEXT));
  const locator = new DiagnosticLocator(store);
  for (const meta of SAMPLE_STATEMENTS) locator.registerStatement(meta);
  for (const meta of buildReversalStatements(23)) locator.registerStatement(meta);
  return { store, locator };
}

let { store, locator } = createEnvironment();
let currentSide = 'left';
let currentUnitId = null;

const $ = (id) => document.getElementById(id);

const selectEl = $('statement-select');
const sourceView = $('source-view');
const diagPanel = $('diag-panel');
const unitBadge = $('unit-badge');

for (const meta of SAMPLE_STATEMENTS) {
  const opt = document.createElement('option');
  opt.value = meta.id;
  opt.textContent = `${meta.id}（单元 ${meta.unitId}，第 ${meta.left.line} 行左右诊断）`;
  selectEl.appendChild(opt);
}

function setActiveSide(side) {
  currentSide = side;
  document.querySelectorAll('.side-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.side === side);
  });
}

function updateStats(scenarioText) {
  $('stat-loads').textContent = String(store.totalLoads());
  const detail = [UNIT_A_ID, UNIT_B_ID]
    .map((id) => `${id}: ${store.loadCount(id)}`)
    .join(' / ');
  $('stat-load-detail').textContent = detail;
  $('stat-cache').textContent = String(locator.cacheSize);
  if (scenarioText) $('stat-scenario').textContent = scenarioText;
}

async function renderSource(unitId, location) {
  const text = await store.load(unitId);
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  currentUnitId = unitId;
  unitBadge.textContent = `发布单元：${escapeHtml(unitId)}（${lines.length} 行，按需载入）`;

  sourceView.innerHTML = lines
    .map((line, idx) => {
      const lineNo = idx + 1;
      const isActive = location && location.line === lineNo;
      const body = isActive
        ? renderLineHtml(line, location)
        : escapeHtml(line) || ' ';
      return `<div class="source-line${isActive ? ' active-line' : ''}">`
        + `<span class="line-number">${lineNo}</span>`
        + `<span class="line-body">${body}</span>`
        + `</div>`;
    })
    .join('');
}

function renderDiag(meta, location) {
  const diag = meta[currentSide];
  const sidePill = currentSide === 'left'
    ? '<span class="pill left">左诊断点</span>'
    : '<span class="pill right">右诊断点</span>';
  diagPanel.classList.remove('empty');
  diagPanel.innerHTML = `
    <table>
      <tr><td>语句 / 诊断侧</td><td>${escapeHtml(meta.id)} ${sidePill}</td></tr>
      <tr><td>诊断消息</td><td>${escapeHtml(diag.message)}</td></tr>
      <tr><td>行号</td><td>${location.line}</td></tr>
      <tr><td>起始列（码点列）</td><td><strong>${location.column}</strong></td></tr>
      <tr><td>UTF-16 下标（对照）</td><td>${location.utf16Index}</td></tr>
      <tr><td>高亮长度（码点）</td><td>${location.length}${location.length === 0 ? '（零宽度插入点）' : ''}</td></tr>
      <tr><td>命中文本</td><td>${location.snippet ? escapeHtml(location.snippet) : '<em>（空）</em>'}</td></tr>
      <tr><td>发布单元</td><td>${escapeHtml(location.unitId)}</td></tr>
    </table>`;
}

async function locateAndRender() {
  const statementId = selectEl.value;
  const meta = locator.getStatementMeta(statementId);
  try {
    const location = await locator.locate(statementId, currentSide);
    await renderSource(meta.unitId, location);
    renderDiag(meta, location);
    updateStats(`手动定位 ${statementId}/${currentSide}`);
  } catch (err) {
    diagPanel.classList.remove('empty');
    diagPanel.innerHTML = `<span class="scenario-bad">定位失败：${escapeHtml(err.message)}</span>`;
  }
}

async function runInterleave32() {
  const metas = [];
  for (let i = 0; i < 16; i += 1) {
    const line = (i % 5) + 1;
    metas.push({
      id: `ui-mix-${i}`,
      unitId: UNIT_A_ID,
      left: { line, column: 0, length: 0, message: `交错#${i}左` },
      right: { line, column: 1, length: 0, message: `交错#${i}右` },
    });
  }
  for (const meta of metas) {
    try {
      locator.getStatementMeta(meta.id);
    } catch {
      locator.registerStatement(meta); // 幂等：已注册则跳过
    }
  }
  const tasks = [];
  for (const meta of metas) {
    tasks.push(locator.locate(meta.id, 'left'), locator.locate(meta.id, 'right'));
  }
  await Promise.all(tasks);
  const loads = store.loadCount(UNIT_A_ID);
  const ok = loads === 1 && locator.cacheSize >= 32;
  updateStats('32 次交错定位');
  diagPanel.classList.remove('empty');
  diagPanel.innerHTML = ok
    ? `<span class="scenario-ok">✓ 32 次交错定位完成：${UNIT_A_ID} 仅载入 ${loads} 次，缓存 ${locator.cacheSize} 项。</span>`
    : `<span class="scenario-bad">✗ 载入次数 ${loads}、缓存 ${locator.cacheSize}，不符合预期。</span>`;
}

async function runReverse45() {
  const reversal = buildReversalStatements(23);
  const sequence = [];
  for (const meta of reversal) {
    sequence.push([meta.id, 'right'], [meta.id, 'left']); // 右侧先抵达
  }
  const first45 = sequence.slice(0, 45);
  const columns = [];
  for (const [id, side] of first45) {
    const loc = await locator.locate(id, side);
    columns.push({ id, side, column: loc.column });
  }
  // 核验：同语句左右列不合并
  let merged = false;
  const byId = new Map();
  for (const c of columns) {
    const entry = byId.get(c.id) ?? {};
    entry[c.side] = c.column;
    byId.set(c.id, entry);
  }
  for (const [, entry] of byId) {
    if (entry.left !== undefined && entry.right !== undefined && entry.left === entry.right) {
      merged = true;
    }
  }
  const loads = store.loadCount(UNIT_A_ID);
  updateStats('45 次左右反向抵达');
  diagPanel.classList.remove('empty');
  diagPanel.innerHTML = !merged
    ? `<span class="scenario-ok">✓ 45 次反向抵达完成：右侧先到、左侧后到，左右列各自保留；${UNIT_A_ID} 仅载入 ${loads} 次，缓存 ${locator.cacheSize} 项。</span>`
    : `<span class="scenario-bad">✗ 检测到同路左右列被合并。</span>`;
}

function resetAll() {
  ({ store, locator } = createEnvironment());
  currentUnitId = null;
  sourceView.innerHTML = '';
  unitBadge.textContent = '未载入';
  diagPanel.className = 'diag-panel empty';
  diagPanel.textContent = '尚未定位';
  updateStats('已重置');
}

// 事件绑定
document.querySelectorAll('.side-btn').forEach((btn) => {
  btn.addEventListener('click', () => setActiveSide(btn.dataset.side));
});
$('locate-btn').addEventListener('click', locateAndRender);
$('toggle-btn').addEventListener('click', async () => {
  setActiveSide(currentSide === 'left' ? 'right' : 'left');
  await locateAndRender();
});
$('interleave-32-btn').addEventListener('click', runInterleave32);
$('reverse-45-btn').addEventListener('click', runReverse45);
$('reset-btn').addEventListener('click', resetAll);

setActiveSide('left');
updateStats();
locateAndRender();
