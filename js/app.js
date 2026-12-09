/*
 * app.js
 * 浏览器录入回执应用：
 *  - 真实渲染 fieldset/legend、disabled 级联、checkbox/radio/select/textarea。
 *  - 录入状态切换：关闭录入后公开字段也不得进入回执。
 *  - 32 组 / 45 组合成数据切换，重复值、未勾选、内部字段全覆盖。
 *  - “外发”仅在本机模拟：序列化为 urlencoded / JSON，再由本地解析器按原顺序读回。
 */

import {
  buildReceiptFromModel,
  encodeFormUrlEncoded,
  parseFormUrlEncoded,
  encodeJsonReceipt,
  parseJsonReceipt,
  pairsEqual,
  containsAny,
  REASON
} from './receipt-core.js';
import { collectReceiptFromDom } from './dom-collector.js';
import {
  makeDataset,
  makeEdgeDataset,
  collectInternalSentinels
} from './synthetic-data.js';

const REASON_LABEL = {
  [REASON.INTERNAL]: '内部字段（禁止外发）',
  [REASON.DISABLED_FIELDSET]: '禁用字段组拦截',
  [REASON.ENTRY_DISABLED]: '录入状态关闭',
  [REASON.UNCHECKED]: '未勾选',
  [REASON.EMPTY_VALUE]: '空值未录入'
};

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name === 'class') node.className = value;
    else if (name === 'text') node.textContent = value;
    else if (name === 'dataset') {
      for (const [dk, dv] of Object.entries(value)) node.dataset[dk] = dv;
    } else if (value !== null && value !== undefined && value !== false) {
      node.setAttribute(name, value === true ? '' : String(value));
    }
  }
  for (const child of [].concat(children)) {
    if (child !== null && child !== undefined) node.appendChild(child);
  }
  return node;
}

export function createApp(rootElement) {
  const state = {
    datasets: {
      edge: makeEdgeDataset(),
      d32: makeDataset(32, { withDisabledFieldset: true }),
      d45: makeDataset(45, { withDisabledFieldset: true })
    },
    currentKey: 'edge',
    entryEnabled: true,
    lastReceipt: null,
    lastDomReceipt: null,
    transmissions: []
  };

  function currentDataset() {
    return state.datasets[state.currentKey];
  }

  function setEntryEnabled(enabled) {
    state.entryEnabled = !!enabled;
    // 同步模型层：内部字段始终禁止；公开字段（含 legend 豁免字段）跟随全局录入开关。
    for (const group of currentDataset().groups) {
      for (const field of group.fields) {
        if (field.policy === 'public') field.entryEnabled = state.entryEnabled;
      }
    }
    render();
  }

  function loadDataset(key) {
    if (!state.datasets[key]) throw new Error(`unknown dataset: ${key}`);
    state.currentKey = key;
    // 新数据集套用当前录入开关。
    for (const group of currentDataset().groups) {
      for (const field of group.fields) {
        if (field.policy === 'public') field.entryEnabled = state.entryEnabled;
      }
    }
    state.lastReceipt = null;
    state.lastDomReceipt = null;
    render();
  }

  function renderField(field) {
    // legend 只允许 phrasing content：legend 槽位内用 span 而非 div，保持 HTML 合法。
    const wrap = el(field.legendAllowed ? 'span' : 'div', {
      class: `field field--${field.kind} field--${field.policy}`
    });
    const header = el(field.legendAllowed ? 'span' : 'div', { class: 'field__head' });
    const badge = el('span', {
      class: `badge badge--${field.policy}`,
      text: field.policy === 'public' ? '公开' : '内部'
    });
    header.appendChild(el('label', { class: 'field__label', text: field.label }));
    header.appendChild(badge);

    if (field.inDisabledFieldset) {
      header.appendChild(el('span', {
        class: `badge badge--${field.legendAllowed ? 'legend' : 'trapped'}`,
        text: field.legendAllowed ? 'legend 豁免' : 'fieldset 禁用'
      }));
    }
    if (field.policy === 'public' && (!field.inDisabledFieldset || field.legendAllowed)) {
      header.appendChild(el('span', {
        class: `badge badge--${field.entryEnabled ? 'entry-on' : 'entry-off'}`,
        text: field.entryEnabled ? '录入开' : '录入关'
      }));
    }
    wrap.appendChild(header);

    const commonAttrs = {
      name: field.key,
      dataset: {
        key: field.key,
        kind: field.kind,
        policy: field.policy,
        // dataset 键会写入 data-entry-enabled，供收集器读取。
        entryEnabled: String(!!field.entryEnabled)
      }
    };

    let control;
    if (field.kind === 'text' || field.kind === 'textarea') {
      control = field.kind === 'textarea'
        ? el('textarea', { ...commonAttrs, rows: '2' })
        : el('input', { ...commonAttrs, type: 'text' });
      // 内部字段值仍渲染（题面要求页面上存在这些输入），但策略层保证不外发。
      control.value = field.value || '';
      wrap.appendChild(control);
      if (field.policy === 'internal') {
        wrap.appendChild(el('div', {
          class: 'field__hint', text: '内部字段：仅供页面展示，公开回执永不包含其值。'
        }));
      }
    } else if (field.kind === 'select') {
      control = el('select', commonAttrs);
      for (const option of field.options || []) {
        const opt = el('option', { value: option.value, text: option.label });
        if (field.value === option.value) opt.selected = true;
        control.appendChild(opt);
      }
      wrap.appendChild(control);
    } else if (field.kind === 'radio') {
      const box = el('div', { class: 'option-list' });
      for (const option of field.options || []) {
        const label = el('label', { class: 'option' });
        const input = el('input', {
          ...commonAttrs,
          type: 'radio',
          value: option.value,
          dataset: {
            ...commonAttrs.dataset,
            policy: option.policy || field.policy
          }
        });
        // 必须设置 IDL 属性而非 content attribute，保证 control.checked 真实反映状态。
        input.checked = !!option.checked;
        label.appendChild(input);
        label.appendChild(document.createTextNode(option.label));
        box.appendChild(label);
      }
      wrap.appendChild(box);
    } else if (field.kind === 'checkbox') {
      const box = el('div', { class: 'option-list' });
      for (const option of field.options || []) {
        const label = el('label', { class: 'option' });
        const input = el('input', {
          ...commonAttrs,
          type: 'checkbox',
          value: option.value,
          dataset: {
            ...commonAttrs.dataset,
            policy: option.policy || field.policy
          }
        });
        input.checked = !!option.checked;
        label.appendChild(input);
        label.appendChild(document.createTextNode(option.label));
        box.appendChild(label);
      }
      wrap.appendChild(box);
    }

    return wrap;
  }

  function renderGroup(group) {
    const tag = group.disabledFieldset ? 'fieldset' : 'section';
    const container = el(tag, { class: 'group', dataset: { groupId: group.id } });
    if (group.disabledFieldset) container.setAttribute('disabled', '');

    const legendOrH = group.disabledFieldset
      ? el('legend', { class: 'group__title', text: group.title })
      : el('h2', { class: 'group__title', text: group.title });
    container.appendChild(legendOrH);

    // HTML 规范：fieldset 第一个 legend 的后代表单控件豁免级联禁用。
    // legend 内容模型只允许 phrasing content，因此把豁免字段包在 span 内。
    if (group.disabledFieldset) {
      const legendFields = group.fields.filter((f) => f.legendAllowed);
      if (legendFields.length) {
        const legendSlot = el('span', { class: 'legend-slot' });
        for (const lf of legendFields) legendSlot.appendChild(renderField(lf));
        legendOrH.appendChild(legendSlot);
      }
    }

    const normalFields = group.fields.filter((f) => !(group.disabledFieldset && f.legendAllowed));
    for (const field of normalFields) {
      container.appendChild(renderField(field));
    }
    return container;
  }

  function render() {
    rootElement.innerHTML = '';
    const dataset = currentDataset();

    const toolbar = el('div', { class: 'toolbar' });
    for (const [key, label] of [
      ['edge', '边界夹具'],
      ['d32', '32 组字段'],
      ['d45', '45 组字段']
    ]) {
      const btn = el('button', {
        type: 'button',
        class: `btn btn--dataset${key === state.currentKey ? ' is-active' : ''}`,
        dataset: { datasetKey: key },
        text: label
      });
      btn.addEventListener('click', () => loadDataset(key));
      toolbar.appendChild(btn);
    }

    const entryBtn = el('button', {
      type: 'button',
      class: `btn btn--entry${state.entryEnabled ? ' is-on' : ' is-off'}`,
      text: state.entryEnabled ? '录入状态：开（点击关闭）' : '录入状态：关（点击开启）'
    });
    entryBtn.addEventListener('click', () => setEntryEnabled(!state.entryEnabled));
    toolbar.appendChild(entryBtn);

    const sendBtn = el('button', {
      type: 'button', class: 'btn btn--send', text: '生成本地公开回执（模拟外发）'
    });
    sendBtn.addEventListener('click', () => transmit());
    toolbar.appendChild(sendBtn);
    rootElement.appendChild(toolbar);

    rootElement.appendChild(el('p', {
      class: 'dataset-meta',
      text: `${dataset.label}｜字段组 ${dataset.groups.length} 个｜录入开关：${state.entryEnabled ? '开' : '关'}`
    }));

    const formRoot = el('form', {
      id: 'receipt-form', class: 'form-root', dataset: { datasetId: dataset.id }
    });
    for (const group of dataset.groups) formRoot.appendChild(renderGroup(group));

    // 隐藏内部字段：验证 DOM 收集器对 hidden internal 的策略门禁。
    const hiddenInternal = el('input', {
      type: 'hidden',
      name: 'system.internal_hidden',
      value: 'HIDDEN_INTERNAL_NEVER_LEAK',
      dataset: { key: 'system.internal_hidden', kind: 'hidden', policy: 'internal', entryEnabled: 'true' }
    });
    formRoot.appendChild(hiddenInternal);
    rootElement.appendChild(formRoot);

    const receiptPanel = el('section', { class: 'receipt-panel', id: 'receipt-panel' });
    receiptPanel.appendChild(el('h2', { text: '公开回执（本地模拟外发载荷）' }));
    receiptPanel.appendChild(el('pre', { id: 'receipt-json', class: 'receipt-code', text: '尚未生成。' }));
    receiptPanel.appendChild(el('h3', { text: 'urlencoded（服务端按顺序读回）' }));
    receiptPanel.appendChild(el('pre', { id: 'receipt-form', class: 'receipt-code', text: '尚未生成。' }));
    receiptPanel.appendChild(el('div', { id: 'receipt-stats', class: 'receipt-stats' }));
    receiptPanel.appendChild(el('div', { id: 'suppression-log', class: 'suppression-log' }));
    rootElement.appendChild(receiptPanel);
  }

  function renderReceiptOutput(modelReceipt, domReceipt, urlBody, jsonBody, readback, leakCheck) {
    document.getElementById('receipt-json').textContent = jsonBody;
    document.getElementById('receipt-form').textContent = urlBody || '(空回执)';

    const stats = document.getElementById('receipt-stats');
    stats.innerHTML = '';
    const lines = [
      `合法键值对：${modelReceipt.stats.pairCount}`,
      `DOM 收集键值对：${domReceipt.stats.pairCount}`,
      `模型与 DOM 顺序一致：${pairsEqual(modelReceipt.pairs, domReceipt.pairs) ? '是' : '否'}`,
      `回执内内部项计数：${modelReceipt.stats.internalItemsInReceipt}`,
      `被抑制内部项（仅计数，不含值）：${modelReceipt.stats.suppressedInternalCount}`,
      `服务端读回键值对数：${readback.length}`,
      `读回顺序与发送一致：${pairsEqual(readback, modelReceipt.pairs) ? '是' : '否'}`,
      `内部哨兵泄漏扫描：${leakCheck.leaked ? '发现泄漏（失败）' : '无泄漏（通过）'}`
    ];
    for (const line of lines) {
      stats.appendChild(el('div', { class: 'stat-line', text: line }));
    }

    const log = document.getElementById('suppression-log');
    log.innerHTML = '';
    log.appendChild(el('h3', { text: '抑制明细（数据最小化：仅记录键与原因，不记录被抑制的值）' }));
    const counts = new Map();
    for (const s of modelReceipt.suppressed) {
      const label = REASON_LABEL[s.reason] || s.reason;
      counts.set(label, (counts.get(label) || 0) + 1);
    }
    for (const [label, count] of counts) {
      log.appendChild(el('div', { class: 'stat-line', text: `${label}：${count} 项` }));
    }
  }

  function transmit() {
    const dataset = currentDataset();
    const formRoot = document.getElementById('receipt-form');

    const modelReceipt = buildReceiptFromModel(dataset.groups);
    const domReceipt = collectReceiptFromDom(formRoot);

    const urlBody = encodeFormUrlEncoded(modelReceipt.pairs);
    const jsonBody = encodeJsonReceipt(modelReceipt, {
      generatedAt: new Date(0).toISOString(), // 固定时间戳，保证可复现
      datasetId: dataset.id,
      entryEnabled: state.entryEnabled
    });

    // 本地“服务端”读回：解析器与真实 HTTP 表单解析规则一致，仅访问 localhost 内存数据。
    const readback = parseFormUrlEncoded(urlBody);
    const parsedJson = parseJsonReceipt(jsonBody);

    const needles = collectInternalSentinels(dataset).concat([
      'HIDDEN_INTERNAL_NEVER_LEAK',
      'SHOULD_NOT_LEAK_ENTRY_OFF',
      'SHOULD_NOT_LEAK_FIELDSET',
      'trapped-dup'
    ]);
    const leaked = containsAny(jsonBody, needles) ||
      containsAny(urlBody, needles) ||
      containsAny(JSON.stringify(parsedJson), needles);

    const record = {
      at: new Date(0).toISOString(),
      datasetId: dataset.id,
      pairCount: modelReceipt.pairs.length,
      readbackCount: readback.length,
      leaked,
      urlBody,
      jsonBody
    };
    state.transmissions.push(record);
    state.lastReceipt = modelReceipt;
    state.lastDomReceipt = domReceipt;

    renderReceiptOutput(modelReceipt, domReceipt, urlBody, jsonBody, readback, { leaked });
    return record;
  }

  return {
    state,
    render,
    loadDataset,
    setEntryEnabled,
    transmit,
    // 测试辅助：直接拿到当前数据集与 DOM 根。
    getDataset: currentDataset,
    getFormRoot: () => document.getElementById('receipt-form')
  };
}

export {
  makeDataset,
  makeEdgeDataset,
  collectInternalSentinels,
  buildReceiptFromModel,
  collectReceiptFromDom,
  encodeFormUrlEncoded,
  parseFormUrlEncoded,
  encodeJsonReceipt,
  parseJsonReceipt,
  pairsEqual,
  containsAny
};
