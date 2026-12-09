/*
 * receipt-core.js
 * 纯函数回执引擎：无 DOM、无网络，Node 与浏览器共用。
 *
 * 题面约束的本地实现：
 *  - 仅收集“公开(policy=public)”且“当前允许录入(entryEnabled)”的字段。
 *  - internal / disabled-fieldset(legend 豁免除外) / 未勾选 / 空选择 一律不外发。
 *  - 多选项中重复的选中值按 DOM 原顺序全部保留。
 *  - 被抑制的内部项只记录 key 与原因，绝不把值写入任何日志结构（数据最小化）。
 */

export const REASON = Object.freeze({
  INTERNAL: 'internal',
  DISABLED_FIELDSET: 'disabled-fieldset',
  ENTRY_DISABLED: 'entry-disabled',
  UNCHECKED: 'unchecked',
  EMPTY_VALUE: 'empty-value'
});

/** 字段是否被标记为公开可外发；缺省按 internal 处理（默认拒绝）。 */
export function isPublicField(field) {
  return !!field && field.policy === 'public';
}

/** 选项级策略：未显式声明时回退到字段级策略。 */
function optionIsPublic(field, option) {
  const policy = option && option.policy ? option.policy : field.policy;
  return policy === 'public';
}

/**
 * 字段当前是否允许录入。
 * legendAllowed 的字段位于 disabled fieldset 的第一段 legend 内，HTML 规则下豁免禁用。
 */
export function isFieldEffectivelyEnabled(field) {
  if (field.legendAllowed) return !!field.entryEnabled;
  if (field.inDisabledFieldset) return false;
  return !!field.entryEnabled;
}

function pushSuppressed(bucket, key, reason, kind, optionIndex) {
  const record = { key, reason, kind };
  if (optionIndex !== undefined) record.optionIndex = optionIndex;
  bucket.push(record);
}

function textLikeKinds(field) {
  return field.kind === 'text' || field.kind === 'textarea';
}

/**
 * 从字段模型收集合法键值对。
 * @returns {{pairs: Array<{key:string,value:string}>, suppressed: Array<object>}}
 */
export function collectField(field, suppressedBucket) {
  const pairs = [];
  const key = field.key;

  if (!isPublicField(field)) {
    pushSuppressed(suppressedBucket, key, REASON.INTERNAL, field.kind);
    return { pairs, suppressed: suppressedBucket };
  }

  if (!isFieldEffectivelyEnabled(field)) {
    const reason = field.inDisabledFieldset && !field.legendAllowed
      ? REASON.DISABLED_FIELDSET
      : REASON.ENTRY_DISABLED;
    pushSuppressed(suppressedBucket, key, reason, field.kind);
    return { pairs, suppressed: suppressedBucket };
  }

  if (textLikeKinds(field)) {
    if (field.value === '' || field.value === undefined || field.value === null) {
      pushSuppressed(suppressedBucket, key, REASON.EMPTY_VALUE, field.kind);
    } else {
      // 仅空字符串被视为未录入；纯空白是真实输入，必须外发。
      pairs.push({ key, value: String(field.value) });
    }
    return { pairs, suppressed: suppressedBucket };
  }

  if (field.kind === 'select') {
    if (field.value === '' || field.value === undefined || field.value === null) {
      pushSuppressed(suppressedBucket, key, REASON.EMPTY_VALUE, field.kind);
    } else {
      pairs.push({ key, value: String(field.value) });
    }
    return { pairs, suppressed: suppressedBucket };
  }

  if (field.kind === 'radio') {
    const selected = (field.options || []).find((o) => o.checked);
    if (!selected) {
      pushSuppressed(suppressedBucket, key, REASON.UNCHECKED, field.kind);
    } else if (!optionIsPublic(field, selected)) {
      pushSuppressed(suppressedBucket, key, REASON.INTERNAL, field.kind,
        (field.options || []).indexOf(selected));
    } else {
      pairs.push({ key, value: String(selected.value) });
    }
    return { pairs, suppressed: suppressedBucket };
  }

  if (field.kind === 'checkbox') {
    const options = field.options || [];
    options.forEach((option, index) => {
      if (!option.checked) {
        pushSuppressed(suppressedBucket, key, REASON.UNCHECKED, field.kind, index);
        return;
      }
      if (!optionIsPublic(field, option)) {
        pushSuppressed(suppressedBucket, key, REASON.INTERNAL, field.kind, index);
        return;
      }
      // 选中且公开：重复 value 不做去重，保持原顺序。
      pairs.push({ key, value: String(option.value) });
    });
    return { pairs, suppressed: suppressedBucket };
  }

  // 未知类型按最小化原则拒绝外发。
  pushSuppressed(suppressedBucket, key, REASON.INTERNAL, field.kind || 'unknown');
  return { pairs, suppressed: suppressedBucket };
}

/**
 * 从整组表单模型构建公开回执（模型层，与 DOM 收集器共用同一套判定规则）。
 */
export function buildReceiptFromModel(groups) {
  const pairs = [];
  const suppressed = [];
  for (const group of groups || []) {
    for (const field of group.fields || []) {
      const result = collectField(field, suppressed);
      for (const pair of result.pairs) pairs.push(pair);
    }
  }

  const suppressedInternal = suppressed.filter((s) => s.reason === REASON.INTERNAL);
  const internalKeys = new Set(suppressedInternal.map((s) => s.key));

  return {
    pairs,
    suppressed,
    stats: {
      pairCount: pairs.length,
      suppressedCount: suppressed.length,
      suppressedInternalCount: suppressedInternal.length,
      // 题面：内部项计数为零（指回执对外可见的内部项数）。
      internalItemsInReceipt: 0,
      distinctInternalKeysSuppressed: internalKeys.size
    }
  };
}

/** application/x-www-form-urlencoded，重复键保留，顺序即收集顺序。 */
export function encodeFormUrlEncoded(pairs) {
  return (pairs || [])
    .map(({ key, value }) => `${encodeURIComponent(key).replace(/%20/g, '+')}=${encodeURIComponent(value).replace(/%20/g, '+')}`)
    .join('&');
}

/** 服务端读回模拟：按原始顺序解析 urlencoded，重复键以重复数组元素返回。 */
export function parseFormUrlEncoded(body) {
  const out = [];
  if (!body) return out;
  for (const segment of body.split('&')) {
    if (segment === '') continue;
    const eq = segment.indexOf('=');
    const rawKey = eq === -1 ? segment : segment.slice(0, eq);
    const rawValue = eq === -1 ? '' : segment.slice(eq + 1);
    out.push({
      key: decodeURIComponent(rawKey.replace(/\+/g, ' ')),
      value: decodeURIComponent(rawValue.replace(/\+/g, ' '))
    });
  }
  return out;
}

/** 公开 JSON 回执：内部项计数固定为零，且不包含任何内部字段值。 */
export function encodeJsonReceipt(receipt, meta = {}) {
  return JSON.stringify({
    format: 'public-receipt/1',
    generatedAt: meta.generatedAt || null,
    datasetId: meta.datasetId || null,
    entryEnabled: meta.entryEnabled !== undefined ? !!meta.entryEnabled : true,
    pairs: receipt.pairs,
    stats: {
      pairCount: receipt.stats.pairCount,
      suppressedCount: receipt.stats.suppressedCount,
      internalItemsInReceipt: 0
    }
  });
}

export function parseJsonReceipt(text) {
  const parsed = JSON.parse(text);
  if (parsed.format !== 'public-receipt/1') throw new Error('unsupported receipt format');
  if (!Array.isArray(parsed.pairs)) throw new Error('receipt pairs must be an array');
  return parsed;
}

/** 顺序敏感的键值对比较（含重复值）。 */
export function pairsEqual(actual, expected) {
  if (actual.length !== expected.length) return false;
  return actual.every((p, i) => p.key === expected[i].key && p.value === expected[i].value);
}

/** 深度泄漏扫描：序列化文本中不得出现任何内部哨兵值。 */
export function containsAny(haystack, needles) {
  return needles.some((n) => n !== '' && haystack.indexOf(n) !== -1);
}
