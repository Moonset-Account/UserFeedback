/*
 * fixtures.js — 纯合成测试夹具（不包含任何真实凭据，不访问网络）
 *
 * 每个“输入组”按固定模板生成一组控件，刻意制造三类不可外发数据：
 *   A. 内部字段（hidden / internal.* 名 / data-internal），值带 SECRET_MARKER；
 *   B. 禁用控件（含被禁用 fieldset 整体禁用的控件），值带 SECRET_MARKER；
 *   C. 未勾选的 checkbox / radio（公开但当前未选中）。
 * 并刻意让多选出现重复值，验证重复个数被保留。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  root.Fixtures = api;
})(typeof self !== 'undefined' ? self : globalThis, function () {
  'use strict';

  const SECRET_MARKER = 'NEVER-LEAK';
  const OPTION_VALUES = ['alpha', 'beta', 'gamma'];

  function buildDescriptors(n) {
    if (!Number.isInteger(n) || n <= 0) throw new Error('n must be a positive integer');
    const descriptors = [];

    for (let i = 0; i < n; i++) {
      const g = 'g' + i;
      const push = (d) => { descriptors.push(d); };

      // 1) 公开文本（合法，应外发）
      push({ name: g + '.note', kind: 'text', internal: false, disabled: false, fieldsetDisabled: false, value: 'note-' + i });

      // 2) 内部字段 A：hidden，值不可外发（每组 1 个 → n 组共 n 个内部字段）
      push({ name: g + '.hidden_token', kind: 'hidden', internal: true, disabled: false, fieldsetDisabled: false, value: SECRET_MARKER + '-hidden-' + i });

      // 3) 内部字段 A：internal. 前缀名（内部项计数必须为 0）
      push({ name: 'internal.' + g + '.score', kind: 'text', internal: true, disabled: false, fieldsetDisabled: false, value: SECRET_MARKER + '-score-' + i });

      // 4) 公开未勾选 radio（当前未选中 → 不外发；另提供一个已勾选 radio）
      push({ name: g + '.channel', kind: 'radio', internal: false, disabled: false, fieldsetDisabled: false, checked: false, value: 'off' });
      push({ name: g + '.channel', kind: 'radio', internal: false, disabled: false, fieldsetDisabled: false, checked: true, value: 'on' });

      // 5) 公开未勾选 checkbox（不外发）
      push({ name: g + '.flag', kind: 'checkbox', internal: false, disabled: false, fieldsetDisabled: false, checked: false, value: 'flag-off' });

      // 6) 多选 select，两个 option 值相同（重复值，个数必须保留），第三个不选
      push({
        name: g + '.pick', kind: 'select', internal: false, disabled: false, fieldsetDisabled: false,
        multiple: true,
        selected: ['beta', 'beta']
      });

      // 7) 禁用 fieldset：内部一个普通输入被整体禁用（不可外发），
      //    第一个 legend 内的输入不受 fieldset 禁用影响（获准输入，应外发）。
      // 描述符按 DOM 树顺序：legend 输入在前，fieldset 主体输入在后。
      push({ name: g + '.legend_note', kind: 'text', internal: false, disabled: false, fieldsetDisabled: false, value: 'legend-ok-' + i });
      push({ name: g + '.locked_note', kind: 'text', internal: false, disabled: false, fieldsetDisabled: true, value: SECRET_MARKER + '-locked-' + i });

      // 8) 直接禁用的公开输入（不可外发）
      push({ name: g + '.frozen', kind: 'text', internal: false, disabled: true, fieldsetDisabled: false, value: SECRET_MARKER + '-frozen-' + i });

      // 9) 带 data-internal 的公开控件（内部项，不可外发）
      push({ name: g + '.shadow', kind: 'text', internal: true, disabled: false, fieldsetDisabled: false, value: SECRET_MARKER + '-shadow-' + i });
    }
    return descriptors;
  }

  /* 期望的合法键值对：独立于核心函数重新推导，作为交叉校验 */
  function expectedPairs(n) {
    const out = [];
    for (let i = 0; i < n; i++) {
      const g = 'g' + i;
      out.push({ name: g + '.note', value: 'note-' + i });
      out.push({ name: g + '.channel', value: 'on' });
      out.push({ name: g + '.pick', value: 'beta' });
      out.push({ name: g + '.pick', value: 'beta' });          // 重复值，计数必须为 2
      out.push({ name: g + '.legend_note', value: 'legend-ok-' + i });
    }
    return out;
  }

  /* 期望的内部项计数（进入收集器的内部键值对必须为 0） */
  function expectedInternalCount() { return 0; }

  function secretValues(n) {
    const values = [];
    for (let i = 0; i < n; i++) {
      values.push(SECRET_MARKER + '-hidden-' + i);
      values.push(SECRET_MARKER + '-score-' + i);
      values.push(SECRET_MARKER + '-locked-' + i);
      values.push(SECRET_MARKER + '-frozen-' + i);
      values.push(SECRET_MARKER + '-shadow-' + i);
    }
    return values;
  }

  /* 把描述符渲染为真实 DOM（浏览器与 Node 内置 DOM 均可用） */
  function buildForm(doc, n) {
    const form = doc.createElement('form');
    form.id = 'entry-form';
    const descriptors = buildDescriptors(n);

    for (let i = 0; i < descriptors.length; i++) {
      const d = descriptors[i];

      if (d.name && d.name.indexOf('.legend_note') !== -1) {
        // 禁用 fieldset：第一个 legend 内放置获准输入
        const fs = doc.createElement('fieldset');
        fs.disabled = true;
        fs.dataset.group = d.name.split('.')[0];
        const legend = doc.createElement('legend');
        legend.textContent = '第 ' + (i + 1) + ' 段说明（禁用字段组，仅本段说明内可输入）';
        const legendInput = doc.createElement('input');
        legendInput.type = 'text';
        legendInput.name = d.name;
        legendInput.value = d.value;
        legend.appendChild(legendInput);
        fs.appendChild(legend);

        // 同一 fieldset 主体内的禁用输入（下一个描述符就是 locked_note）
        const locked = descriptors[i + 1];
        const lockedInput = doc.createElement('input');
        lockedInput.type = 'text';
        lockedInput.name = locked.name;
        lockedInput.value = locked.value;
        fs.appendChild(lockedInput);
        form.appendChild(fs);
        i++; // 跳过已消费的 locked 描述符
        continue;
      }

      let el;
      if (d.kind === 'hidden') {
        el = doc.createElement('input');
        el.type = 'hidden';
      } else if (d.kind === 'text' || d.kind === 'textarea') {
        el = doc.createElement('input');
        el.type = 'text';
        el.value = d.value || '';
      } else if (d.kind === 'checkbox' || d.kind === 'radio') {
        el = doc.createElement('input');
        el.type = d.kind;
        if (d.checked) el.checked = true;
        el.value = d.value;
      } else if (d.kind === 'select') {
        el = doc.createElement('select');
        if (d.multiple) el.multiple = true;
        const selectedCounts = {};
        for (const v of d.selected) selectedCounts[v] = (selectedCounts[v] || 0) + 1;
        // 普通选项
        for (const optValue of OPTION_VALUES) {
          const o = doc.createElement('option');
          o.value = optValue;
          o.textContent = optValue;
          el.appendChild(o);
        }
        // 重复选中项：用同名 option 表示，保证 DOM 中存在两个 selected 的同值 option
        for (const optValue of d.selected) {
          const o = doc.createElement('option');
          o.value = optValue;
          o.textContent = optValue + '-sel';
          o.selected = true;
          el.appendChild(o);
        }
        void selectedCounts;
      }
      if (!el) continue;
      el.name = d.name;
      if (d.disabled) el.disabled = true;
      if (d.internal && el.type !== 'hidden') el.setAttribute('data-internal', '');
      form.appendChild(el);
    }
    return form;
  }

  return { SECRET_MARKER, OPTION_VALUES, buildDescriptors, expectedPairs, expectedInternalCount, secretValues, buildForm };
});
