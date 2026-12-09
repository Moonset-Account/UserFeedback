// app.js —— 本地静态页面的装配与交互（无外部资源、无网络请求）。
import { sanitizeTableElement, countMarkers } from './sanitizer.js';
import { buildSampleTableModel, renderModelToTableElement, SAMPLE_GROUP_COUNT, ROWS_PER_GROUP } from './data.js';
import { naiveSanitizeByDomPosition } from './naive.js';

export const ALLOWED_COLUMNS = [0, 2]; // 逻辑第 1、3 列（0 起）

export function buildPublishedTableElement(result) {
  // 全新节点，绝不 clone/移动源表格节点，保证私有 DOM 与监听器不会夹带外发。
  const table = document.createElement('table');
  table.id = 'published-table';
  const tbody = document.createElement('tbody');
  table.appendChild(tbody);
  result.rows.forEach((fields, r) => {
    const tr = document.createElement('tr');
    fields.forEach((text) => {
      const el = document.createElement(r === 0 ? 'th' : 'td');
      el.textContent = text;
      tr.appendChild(el);
    });
    tbody.appendChild(tr);
  });
  return table;
}

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return 'clipboard-api';
    }
  } catch (_) {
    /* 落到兜底路径 */
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch (_) {
    ok = false;
  }
  document.body.removeChild(ta);
  return ok ? 'exec-command' : 'manual';
}

export function mountApp(root) {
  const { rows: modelRows, expectedOutput } = buildSampleTableModel();
  const internalTable = renderModelToTableElement({ rows: modelRows });
  root.querySelector('[data-slot="internal-table"]').appendChild(internalTable);

  const publishBtn = root.querySelector('[data-action="publish"]');
  const copyBtn = root.querySelector('[data-action="copy"]');
  const tsvBox = root.querySelector('[data-slot="tsv"]');
  const publishedSlot = root.querySelector('[data-slot="published-table"]');
  const statsEl = root.querySelector('[data-slot="stats"]');
  const naiveBox = root.querySelector('[data-slot="naive-output"]');
  const naiveStatsEl = root.querySelector('[data-slot="naive-stats"]');
  const copyStatusEl = root.querySelector('[data-slot="copy-status"]');

  // 对照区：演示“按 DOM 物理位置删格”的错误做法会泄漏多少私有标记。
  const naiveText = naiveSanitizeByDomPosition(internalTable, [0, 2]);
  naiveBox.textContent = naiveText;
  const naiveLeaks = countMarkers(naiveText);
  naiveStatsEl.textContent =
    `错误示范外发文本中检出 ${naiveLeaks} 处私有标记（仅隔离展示，不提供复制入口）。`;

  let lastResult = null;

  function publish() {
    // 始终从源表格重新读取并重新净化，幂等、无累积节点。
    const result = sanitizeTableElement(internalTable, ALLOWED_COLUMNS);
    lastResult = result;

    publishedSlot.innerHTML = '';
    publishedSlot.appendChild(buildPublishedTableElement(result));
    tsvBox.value = result.tsv;

    const pairLines = result.rows.length - 1; // 去掉表头
    const badFieldWidth = result.rows.filter((f) => f.length !== ALLOWED_COLUMNS.length).length;
    const orderOk =
      result.rows.length === expectedOutput.length &&
      result.rows.every((fields, i) =>
        fields.every((v, j) => v === expectedOutput[i][j])
      );

    statsEl.innerHTML = [
      `物理源行（含表头）：${modelRows.length}；外发行（含表头）：${result.rows.length}`,
      `成对行：${SAMPLE_GROUP_COUNT} 组 × ${ROWS_PER_GROUP} 行 = ${pairLines} 行`,
      `保留单元格：${result.retainedCellCount}；剔除单元格：${result.droppedCellCount}`,
      `源表私有标记：${result.sourceMarkerCount}；外发文本私有标记：${result.outgoingMarkerCount}`,
      `每行字段数恒为 ${ALLOWED_COLUMNS.length}：${badFieldWidth === 0 ? '是' : '否'}`,
      `读数/组名/行顺序逐项对应：${orderOk ? '是' : '否'}`,
    ].map((line) => `<li>${line}</li>`).join('');

    copyBtn.disabled = false;
    copyStatusEl.textContent = '';
    return result;
  }

  publishBtn.addEventListener('click', publish);
  copyBtn.addEventListener('click', async () => {
    if (!lastResult) return;
    const method = await copyText(lastResult.tsv);
    copyStatusEl.textContent =
      method === 'manual'
        ? '浏览器未授权剪贴板，请手动全选下方文本框内容复制（内容本身已净化）。'
        : `已复制净化后文本（${method}），共 ${lastResult.rows.length} 行。`;
  });

  publish();

  // 供浏览器端测试访问内部状态。
  return {
    internalTable,
    publish,
    getLastResult: () => lastResult,
    expectedOutput,
  };
}

if (typeof document !== 'undefined') {
  const root = document.getElementById('app');
  if (root) window.__app = mountApp(root);
}
