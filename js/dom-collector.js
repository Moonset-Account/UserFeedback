/*
 * dom-collector.js
 * 浏览器端 DOM 收集器：遍历真实渲染的表单控件，
 * 与模型层 receipt-core 共用同一套策略判定与抑制原因。
 * 纯本地运行，不发起任何网络请求。
 */

import { REASON } from './receipt-core.js';

function pushSuppressed(bucket, key, reason, kind, optionIndex) {
  const record = { key, reason, kind };
  if (optionIndex !== undefined) record.optionIndex = optionIndex;
  bucket.push(record);
}

function controlIsPublic(control) {
  return control.dataset.policy === 'public';
}

function fieldKey(control) {
  return control.name || control.dataset.key;
}

function kindOf(control) {
  return control.dataset.kind || control.type || 'unknown';
}

/**
 * 从渲染根节点收集公开回执。
 * 遍历顺序即 DOM 顺序，重复 checkbox 值天然保留。
 *
 * @param {HTMLElement} root 表单容器
 * @returns {{pairs: Array, suppressed: Array, stats: object}}
 */
export function collectReceiptFromDom(root) {
  const pairs = [];
  const suppressed = [];
  const uncheckedRadioGroups = new Set();

  const controls = root.querySelectorAll(
    'input[name], textarea[name], select[name]'
  );

  controls.forEach((control) => {
    const key = fieldKey(control);
    const kind = kindOf(control);
    const modelEnabled = control.dataset.entryEnabled === 'true';

    // 隐藏的内部字段：策略门禁必须先于任何值读取。
    if (control.type === 'hidden') {
      if (!controlIsPublic(control)) {
        pushSuppressed(suppressed, key, REASON.INTERNAL, kind);
      } else if (!modelEnabled) {
        pushSuppressed(suppressed, key, REASON.ENTRY_DISABLED, kind);
      } else {
        pairs.push({ key, value: control.value });
      }
      return;
    }

    // 原生禁用态（disabled fieldset 会级联 disabled=true；legend 豁免控件保持 false）。
    if (control.disabled) {
      pushSuppressed(suppressed, key, REASON.DISABLED_FIELDSET, kind);
      return;
    }

    if (!controlIsPublic(control)) {
      pushSuppressed(suppressed, key, REASON.INTERNAL, kind);
      return;
    }

    if (!modelEnabled) {
      pushSuppressed(suppressed, key, REASON.ENTRY_DISABLED, kind);
      return;
    }

    if (control.tagName === 'TEXTAREA' ||
        (control.tagName === 'INPUT' &&
         (control.type === 'text' || control.type === 'search' ||
          control.type === 'email' || control.type === 'url'))) {
      if (control.value === '') {
        pushSuppressed(suppressed, key, REASON.EMPTY_VALUE, kind);
      } else {
        pairs.push({ key, value: control.value });
      }
      return;
    }

    if (control.tagName === 'SELECT') {
      if (control.value === '' || control.selectedIndex === -1) {
        pushSuppressed(suppressed, key, REASON.EMPTY_VALUE, kind);
      } else {
        pairs.push({ key, value: control.value });
      }
      return;
    }

    if (control.type === 'radio') {
      if (control.checked) {
        // 若同组先前因未遇到选中项记过 UNCHECKED，在此撤销（按 key 精确移除一条）。
        if (uncheckedRadioGroups.has(key)) {
          uncheckedRadioGroups.delete(key);
          const idx = suppressed.findIndex(
            (s) => s.key === key && s.reason === REASON.UNCHECKED
          );
          if (idx !== -1) suppressed.splice(idx, 1);
        }
        // 与模型 collectField 同源：选中的内部选项按 INTERNAL 抑制，不外发。
        if (controlIsPublic(control)) {
          pairs.push({ key, value: control.value });
        } else {
          pushSuppressed(suppressed, key, REASON.INTERNAL, kind);
        }
      } else if (!uncheckedRadioGroups.has(key)) {
        // 同名 radio 整组未选中时只记账一次；若后续遍历到选中项则撤销该记账。
        uncheckedRadioGroups.add(key);
        pushSuppressed(suppressed, key, REASON.UNCHECKED, kind);
      }
      return;
    }

    if (control.type === 'checkbox') {
      // 与模型 collectField 同源：先判勾选，再判选项级策略；重复选中值全部保留。
      if (!control.checked) {
        pushSuppressed(suppressed, key, REASON.UNCHECKED, kind);
      } else if (!controlIsPublic(control)) {
        pushSuppressed(suppressed, key, REASON.INTERNAL, kind);
      } else {
        pairs.push({ key, value: control.value });
      }
      return;
    }

    // 未知控件：默认拒绝。
    pushSuppressed(suppressed, key, REASON.INTERNAL, kind);
  });

  // 统计阶段（radio 记账为局部 Set，无需清理 DOM 标记）。
  const suppressedInternal = suppressed.filter((s) => s.reason === REASON.INTERNAL);
  const internalKeys = new Set(suppressedInternal.map((s) => s.key));

  return {
    pairs,
    suppressed,
    stats: {
      pairCount: pairs.length,
      suppressedCount: suppressed.length,
      suppressedInternalCount: suppressedInternal.length,
      internalItemsInReceipt: 0,
      distinctInternalKeysSuppressed: internalKeys.size
    }
  };
}
