/**
 * 纯 DOM 渲染层。所有来自解密明文的文本一律走 textContent / createTextNode，
 * 不使用 innerHTML 拼接，从渲染侧杜绝注入面。
 */

import { UNREADABLE_TEXT } from './core.js';

/** 极简 hyperscript：h('li', {class:'x', dataset:{seq:1}}, [childTextOrNode])。 */
export function h(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class' || key === 'className') {
      node.className = String(value);
    } else if (key === 'text') {
      node.textContent = String(value);
    } else if (key === 'dataset') {
      Object.assign(node.dataset, value);
    } else if (key === 'attrs' && value && typeof value === 'object') {
      for (const [attr, attrValue] of Object.entries(value)) node.setAttribute(attr, String(attrValue));
    } else if (key === 'on' && value && typeof value === 'object') {
      for (const [event, handler] of Object.entries(value)) node.addEventListener(event, handler);
    } else if (key in node && typeof value !== 'object') {
      try {
        node[key] = value;
      } catch {
        node.setAttribute(key, String(value));
      }
    } else {
      node.setAttribute(key, String(value));
    }
  }
  const kids = Array.isArray(children) ? children : [children];
  for (const child of kids) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function lockIcon() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute(
    'd',
    'M12 2a5 5 0 0 0-5 5v3H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8a2 2 0 0 0-2-2h-1V7a5 5 0 0 0-5-5Zm-3 8V7a3 3 0 1 1 6 0v3H9Zm3 4a1.6 1.6 0 0 1 1 2.87V19a1 1 0 1 1-2 0v-2.13A1.6 1.6 0 0 1 12 14Z',
  );
  svg.append(path);
  return svg;
}

function checkIcon() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M9.55 17.4 4.6 12.45l1.42-1.42 3.53 3.53 8.43-8.43 1.42 1.42-9.85 9.85Z');
  svg.append(path);
  return svg;
}

export function unreadableMarker(extraClass = '') {
  return h(
    'span',
    { class: `marker-unreadable ${extraClass}`.trim(), attrs: { role: 'status', 'aria-label': '记录不可读' } },
    [lockIcon(), h('span', { class: 'marker-text', text: UNREADABLE_TEXT })],
  );
}

function okChip(text = '校验通过 · 已归位') {
  return h('span', { class: 'chip chip-ok' }, [checkIcon(), h('span', { text })]);
}

function versionChip(version, labels) {
  const label = labels?.[String(version)] || `v${version}`;
  return h('span', { class: 'chip chip-ver', attrs: { title: `密钥版本 ${version}` } }, [
    h('span', { class: 'chip-dot', dataset: { version: String(version) } }),
    h('span', { text: label }),
  ]);
}

function failureNote(row) {
  const status = row.status;
  const code = row.code;
  const version = row.version ? `v${row.version}` : '该版本';
  const map = {
    unreadable: 'AES-GCM 认证标签校验未通过：该记录的正文与作者编号均不予展示，仅保留不可读标记。',
    malformed: `信封结构或编码非法（${code || 'malformed'}），无法进入解密流程，仅显示不可读标记。`,
    'missing-key': `本次访问未配置 ${version} 的原始密钥（${code || 'no-key'}），该记录无法归位。`,
    error: `解密流程发生未预期错误（${code || 'error'}），按防御性默认拒绝处理。`,
  };
  return map[status] || map.error;
}

function renderReviewRow(row, labels) {
  const seqLabel = String(row.seq).padStart(2, '0');
  if (row.status === 'ok') {
    return h('li', {
      class: 'rec rec-ok',
      dataset: { seq: String(row.seq), status: row.status, version: row.version },
    }, [
      h('div', { class: 'rec-seq', attrs: { 'aria-hidden': 'true' }, text: seqLabel }),
      h('div', { class: 'rec-body' }, [
        h('div', { class: 'rec-meta' }, [versionChip(row.version, labels), okChip()]),
        h('dl', { class: 'fields' }, [
          h('dt', { text: '作者编号' }),
          h('dd', { class: 'field-author' }, [
            h('span', { class: 'author-code', text: row.authorNo ?? '（空编号）' }),
          ]),
          h('dt', { text: '摘要' }),
          h('dd', { class: 'field-summary', text: row.summary || '（无摘要文本）' }),
        ]),
      ]),
    ]);
  }
  return h('li', {
    class: `rec rec-fail rec-${row.status}`,
    dataset: { seq: String(row.seq), status: row.status, code: row.code || '' },
  }, [
    h('div', { class: 'rec-seq rec-seq-fail', attrs: { 'aria-hidden': 'true' }, text: seqLabel }),
    h('div', { class: 'rec-body' }, [
      h('div', { class: 'rec-meta' }, [
        row.version ? versionChip(row.version, labels) : h('span', { class: 'chip chip-ver', text: '版本未知' }),
        unreadableMarker(),
      ]),
      h('p', { class: 'fail-note', text: failureNote(row) }),
    ]),
  ]);
}

function renderPublicRow(row, labels) {
  const seqLabel = String(row.seq).padStart(2, '0');
  if (row.status === 'ok') {
    // 公开页唯一渲染的业务字段就是“编号”；row 本身也由 publicRow 白名单投影产生。
    return h('li', {
      class: 'rec public-rec rec-ok',
      dataset: { seq: String(row.seq), status: row.status },
    }, [
      h('div', { class: 'rec-seq', attrs: { 'aria-hidden': 'true' }, text: seqLabel }),
      h('div', { class: 'rec-body public-body' }, [
        h('span', { class: 'public-label', text: '编号' }),
        h('span', { class: 'author-code public-author', text: row.authorNo ?? '（空编号）' }),
        h('span', { class: 'public-ok-hint', text: '已校验' }),
      ]),
    ]);
  }
  return h('li', {
    class: `rec public-rec rec-fail rec-${row.status}`,
    dataset: { seq: String(row.seq), status: row.status, code: row.code || '' },
  }, [
    h('div', { class: 'rec-seq rec-seq-fail', attrs: { 'aria-hidden': 'true' }, text: seqLabel }),
    h('div', { class: 'rec-body public-body' }, [
      h('span', { class: 'public-label', text: '编号' }),
      unreadableMarker(),
      h('span', { class: 'public-fail-hint', text: '该条不公开编号' }),
    ]),
  ]);
}

export function renderRecordList(listEl, rows, mode, labels) {
  listEl.replaceChildren();
  const fragment = document.createDocumentFragment();
  for (const row of rows) {
    fragment.append(mode === 'review' ? renderReviewRow(row, labels) : renderPublicRow(row, labels));
  }
  listEl.append(fragment);
}

function statCard({ label, value, testId, tone = '', hint = '' }) {
  return h('div', { class: `stat-card ${tone}`.trim(), dataset: { testid: testId || '' } }, [
    h('div', { class: 'stat-value', dataset: { statValue: testId || '' }, text: String(value) }),
    h('div', { class: 'stat-label', text: label }),
    hint ? h('div', { class: 'stat-hint', text: hint }) : null,
  ]);
}

export function renderStats(statsEl, stats, storeSnap, mode) {
  statsEl.replaceChildren();
  const cards = [
    statCard({ label: '收到记录', value: stats.total, testId: 'stat-total' }),
    statCard({ label: '合法正文归位', value: stats.ok, testId: 'stat-ok', tone: 'tone-ok' }),
    statCard({ label: '不可读标记', value: stats.unreadable, testId: 'stat-unreadable', tone: 'tone-bad' }),
    statCard({
      label: '原始密钥字节导入次数',
      value: storeSnap.importCount,
      testId: 'stat-imports',
      tone: 'tone-brand',
      hint: `不同密钥版本 ${storeSnap.configuredVersions.length} 个，每版本至多导入 1 次`,
    }),
  ];
  if (stats.malformed || stats.missingKey || stats.error) {
    cards.push(
      statCard({
        label: '其他拒绝',
        value: stats.malformed + stats.missingKey + stats.error,
        testId: 'stat-other-fail',
        tone: 'tone-warn',
        hint: `畸形 ${stats.malformed} / 缺钥 ${stats.missingKey} / 错误 ${stats.error}`,
      }),
    );
  }
  statsEl.append(...cards);

  // 版本导入明细条：直观证明两个版本各自只导入一次。
  const detail = h('div', { class: 'key-version-strip', dataset: { testid: 'key-version-strip' } }, [
    h('span', { class: 'kvs-title', text: '密钥导入台账：' }),
    ...storeSnap.configuredVersions.map((v) => {
      const imported = storeSnap.importedVersions.includes(v);
      const logEntry = storeSnap.importLog.find((entry) => entry.version === v);
      return h('span', {
        class: `kvs-item ${imported ? 'kvs-imported' : 'kvs-waiting'}`,
        dataset: { version: v, imported: imported ? 'true' : 'false', importSeq: logEntry ? String(logEntry.importSeq) : '' },
      }, [
        h('span', { class: 'kvs-dot' }),
        h('span', { text: `v${v}` }),
        h('span', { class: 'kvs-state', text: imported ? `已从原始字节导入 ×1（第 ${logEntry?.importSeq ?? '?'} 次 importKey）` : '尚未使用' }),
      ]);
    }),
  ]);
  statsEl.append(detail);
}

export function renderLoading(container, message = '正在加载合成样例并执行本地 AES-GCM 解密…') {
  container.replaceChildren(
    h('div', { class: 'panel loading-panel', dataset: { testid: 'loading' } }, [
      h('span', { class: 'spinner', attrs: { 'aria-hidden': 'true' } }),
      h('p', { class: 'loading-text', text: message }),
    ]),
  );
}

export function renderFatalError(container, error, { fileProtocol = false } = {}) {
  const children = [
    h('h2', { class: 'error-title', text: '页面无法启动' }),
  ];
  if (fileProtocol) {
    children.push(
      h('p', {
        text: '当前通过 file:// 直接打开，浏览器会阻止 ES 模块与 fetch 读取本地 JSON。请在工作区根目录启动本地静态服务后访问：',
      }),
      h('pre', { class: 'code-block', text: 'python3 -m http.server 8123 --bind 127.0.0.1\n# 然后打开 http://127.0.0.1:8123/' }),
      h('p', { class: 'muted', text: '也可以运行 ./serve.sh 或 bash verify.sh。' }),
    );
  } else {
    children.push(h('p', { class: 'error-detail', text: String(error?.message || error) }));
    children.push(
      h('p', { class: 'muted', text: '请确认 data/keys.json 与 data/annotations.json 已由 node scripts/generate-fixtures.mjs 生成，并通过本地 HTTP 服务访问。' }),
    );
  }
  container.replaceChildren(h('div', { class: 'panel error-panel', dataset: { testid: 'fatal-error' } }, children));
}

/** 样例规则说明卡（解释合成数据中每 7 条翻转标签的设定，不涉及任何真实数据）。 */
export function renderLegend(dataset) {
  const corruptList = dataset.corruptRule?.corruptSeqs?.join('、') || '';
  return h('section', { class: 'panel legend-panel', dataset: { testid: 'legend' } }, [
    h('h2', { class: 'panel-title', text: '样例与核验规则' }),
    h('ul', { class: 'legend-list' }, [
      h('li', { text: `两代正文使用不同的 16 字节 AES-128-GCM 密钥（v1 旧钥 / v2 新钥），记录按序号交替携带版本。` }),
      h('li', { text: `每条信封携带版本、唯一 12 字节 IV 与 16 字节认证标签；共 ${dataset.records.length} 条合成记录。` }),
      h('li', {
        text: `按题面规则，每隔 ${dataset.corruptRule?.every ?? 7} 条翻转一次标签末位：损坏序号为 ${corruptList}；这些记录只显示“不可读”标记。`,
      }),
      h('li', { text: '所有解密均在浏览器本地通过 WebCrypto 完成；数据仅来自随题合成文件与 localhost 静态服务。' }),
    ]),
  ]);
}
