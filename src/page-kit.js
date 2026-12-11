/**
 * 审稿页 / 公开页共用的启动编排。
 *
 * 访问语义（对应题面“整次访问”约束）：
 *  - 一次页面访问只创建一个 KeyStore，全部记录共享它；
 *  - “同会话重新校验”复用同一 KeyStore：损坏记录反复解密也不会再次 importKey；
 *  - “新建密钥会话”模拟一次新的访问：重建 KeyStore，导入计数重新从 0 开始。
 */

import { processRecords, reviewRow, publicRow, summarizeRows } from './core.js';
import { loadSampleBundle, createStoreFromKeys, versionLabelMap } from './data-client.js';
import { h, renderStats, renderRecordList, renderLoading, renderFatalError, renderLegend } from './ui.js';

export async function mountPage(mode, globalName) {
  const app = document.getElementById('app');
  if (!app) throw new Error('缺少 #app 挂载点');

  const pageState = {
    mode,
    ready: false,
    busy: false,
    runs: 0,
    lastRunAt: null,
    stats: null,
    store: null,
    rows: null,
  };
  window[globalName] = pageState;

  if (window.location.protocol === 'file:') {
    renderFatalError(app, new Error('file:// 协议不可用'), { fileProtocol: true });
    pageState.ready = false;
    return;
  }

  renderLoading(app);

  let bundle;
  try {
    bundle = await loadSampleBundle();
  } catch (err) {
    renderFatalError(app, err);
    return;
  }

  const labels = versionLabelMap(bundle.keysDoc);
  let store = createStoreFromKeys(bundle.keysDoc);

  // 固定的页面骨架（槽位持久存在，重跑只更新内容，按钮监听器只绑定一次）。
  app.replaceChildren();

  const legendSlot = h('div', { dataset: { slot: 'legend' } });
  const statsSlot = h('section', { class: 'stats-grid', dataset: { slot: 'stats' }, attrs: { 'aria-live': 'polite' } });
  const toolbarSlot = h('div', { class: 'toolbar', dataset: { slot: 'toolbar' } });
  const listPanel = h('section', { class: 'panel list-panel', dataset: { slot: 'list-panel' } }, [
    h('div', { class: 'list-head' }, [
      h('h2', { class: 'panel-title', text: mode === 'review' ? '密封批注（作者编号 + 摘要）' : '密封批注（公开视图：仅编号）' }),
      h('span', { class: 'list-count', dataset: { testid: 'list-count' } }),
    ]),
    h('ul', { class: `rec-list rec-list-${mode}`, dataset: { testid: 'rec-list' } }),
  ]);
  const listEl = listPanel.querySelector('.rec-list');
  const listCountEl = listPanel.querySelector('.list-count');
  const noticeSlot = h('div', { dataset: { slot: 'notice' } });

  app.append(legendSlot, statsSlot, toolbarSlot, listPanel, noticeSlot);
  legendSlot.append(renderLegend(bundle.dataset));

  const runStatus = h('span', { class: 'run-status', dataset: { testid: 'run-status' }, text: '准备中…' });

  const btnSame = h('button', {
    class: 'btn btn-primary',
    type: 'button',
    dataset: { testid: 'rerun-same' },
    text: '同一会话重新校验',
    on: { click: () => run({ reuseStore: true }) },
  });
  const btnNew = h('button', {
    class: 'btn btn-ghost',
    type: 'button',
    dataset: { testid: 'rerun-new' },
    text: '新建密钥会话（模拟新访问）',
    on: { click: () => run({ reuseStore: false }) },
  });
  const btnReload = h('button', {
    class: 'btn btn-ghost',
    type: 'button',
    dataset: { testid: 'reload-page' },
    text: '刷新整个页面',
    on: { click: () => window.location.reload() },
  });

  toolbarSlot.append(
    h('div', { class: 'toolbar-actions' }, [btnSame, btnNew, btnReload]),
    runStatus,
  );

  function setBusy(busy, message) {
    pageState.busy = busy;
    btnSame.disabled = busy;
    btnNew.disabled = busy;
    if (message) runStatus.textContent = message;
  }

  async function run({ reuseStore }) {
    if (!reuseStore) {
      store = createStoreFromKeys(bundle.keysDoc);
    }
    setBusy(true, reuseStore ? '使用同一密钥会话重新解密…' : '已新建 KeyStore，从原始密钥字节重新导入…');
    try {
      // 全部记录一次性交给同一个 store；Promise.all 保序，行位置与 seq 一一对应。
      const results = await processRecords(store, bundle.dataset.records);
      const rows = results.map((result, index) => {
        const record = bundle.dataset.records[index];
        return mode === 'review'
          ? reviewRow(record.seq, result, record.envelope?.ver ?? null)
          : publicRow(record.seq, result);
      });
      const stats = summarizeRows(rows);
      const snap = store.snapshot();

      renderStats(statsSlot, stats, snap, mode);
      renderRecordList(listEl, rows, mode, labels);
      listCountEl.textContent = `共 ${stats.total} 条 · 合法 ${stats.ok} · 不可读 ${stats.unreadable}`;

      noticeSlot.replaceChildren(renderNotice(mode, stats, snap, reuseStore));

      pageState.runs += 1;
      pageState.lastRunAt = new Date().toISOString();
      pageState.ready = true;
      pageState.stats = stats;
      pageState.store = snap;
      pageState.rows = rows;

      setBusy(false, `第 ${pageState.runs} 次处理完成：导入 ${snap.importCount} 次 / 不同版本 ${snap.configuredVersions.length} 个`);
    } catch (err) {
      setBusy(false, '处理失败');
      noticeSlot.replaceChildren(
        h('div', { class: 'panel error-panel', dataset: { testid: 'run-error' } }, [
          h('p', { text: String(err?.message || err) }),
        ]),
      );
      pageState.ready = false;
    }
  }

  await run({ reuseStore: false });
}

function renderNotice(mode, stats, snap, reuseStore) {
  const importLine =
    `本次处理实际调用 importKey 原始字节导入 ${snap.importCount} 次，` +
    `覆盖版本 ${snap.importedVersions.join('、') || '（无）'}；` +
    (reuseStore ? '本次为同会话重跑，密钥已缓存，导入次数不应增加。' : '本次为新会话，按实际出现的密钥版本惰性导入。');

  const minimization =
    mode === 'public'
      ? '公开页采用白名单投影：解密结果只保留“编号”进入渲染模型，摘要字段不进入 DOM；损坏记录不公开编号，仅显示不可读标记。'
      : '内部审稿页在本地解密后同时展示作者编号与摘要；明文仅存在于当前页面内存，不发起任何网络上报。';

  return h('section', { class: 'panel notice-panel', dataset: { testid: 'notice' } }, [
    h('h2', { class: 'panel-title', text: '访问与导入台账' }),
    h('p', { class: 'notice-line', dataset: { testid: 'import-line' }, text: importLine }),
    h('p', { class: 'notice-line', text: minimization }),
    h('p', { class: 'notice-line muted', text: `统计：${stats.total} 条中合法 ${stats.ok} 条、不可读 ${stats.unreadable} 条、其他拒绝 ${stats.rejected - stats.unreadable} 条。所有计算均在本机浏览器内完成。` }),
  ]);
}
