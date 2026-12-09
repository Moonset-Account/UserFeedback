/*
 * synthetic-data.js
 * 确定性合成表单数据：仅包含本地生成的样例值，不读取任何凭据或外部数据。
 *  - makeDataset(32) / makeDataset(45)：每组均含一个带唯一哨兵值的内部字段。
 *  - makeEdgeDataset()：手工边界夹具（重复值、未勾选、内部选项、空值、disabled fieldset 等）。
 */

function mulberry32(seed) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const INTERNAL_SENTINEL_PREFIX = 'INTERNAL_SENTINEL_';

export function internalSentinelFor(groupIndex, fieldIndex) {
  return `${INTERNAL_SENTINEL_PREFIX}G${groupIndex}_F${fieldIndex}`;
}

/** 收集数据集中全部内部哨兵值，供泄漏扫描使用。 */
export function collectInternalSentinels(dataset) {
  const needles = [];
  for (const group of dataset.groups) {
    for (const field of group.fields) {
      if (field.policy !== 'public') {
        if (typeof field.value === 'string' && field.value.indexOf(INTERNAL_SENTINEL_PREFIX) === 0) {
          needles.push(field.value);
        }
        for (const option of field.options || []) {
          const policy = option.policy || field.policy;
          if (policy !== 'public' && typeof option.value === 'string' &&
              option.value.indexOf(INTERNAL_SENTINEL_PREFIX) === 0) {
            needles.push(option.value);
          }
        }
      } else {
        for (const option of field.options || []) {
          if (option.policy && option.policy !== 'public' &&
              typeof option.value === 'string' &&
              option.value.indexOf(INTERNAL_SENTINEL_PREFIX) === 0) {
            needles.push(option.value);
          }
        }
      }
    }
  }
  return needles;
}

function makeRegularFields(groupIndex, rand) {
  const fields = [];
  const base = groupIndex * 10;
  const pick = (arr) => arr[Math.floor(rand() * arr.length)];

  fields.push({
    key: `g${groupIndex}.title`,
    label: `第 ${groupIndex} 组标题（公开文本）`,
    kind: 'text',
    policy: 'public',
    entryEnabled: true,
    value: `公开文本 ${base + 1}`
  });

  fields.push({
    key: `g${groupIndex}.note`,
    label: `第 ${groupIndex} 组备注（公开多行文本，含空白与符号）`,
    kind: 'textarea',
    policy: 'public',
    entryEnabled: true,
    value: pick(['  前后空格保留  ', 'a+b=c&d=e', '中文=值%100', '换行\n第二行'])
  });

  fields.push({
    key: `g${groupIndex}.choice`,
    label: `第 ${groupIndex} 组下拉选择`,
    kind: 'select',
    policy: 'public',
    entryEnabled: true,
    value: pick(['option-a', 'option-b', 'option-c', '']),
    options: [
      { value: '', label: '请选择（空占位）' },
      { value: 'option-a', label: '选项 A' },
      { value: 'option-b', label: '选项 B' },
      { value: 'option-c', label: '选项 C' }
    ]
  });

  // 单选：含一个内部选项（不会出现在公开字段组的默认策略中，但选项级策略要拦截）。
  // 归一化：同名 radio 最多一个选中，模拟浏览器原生互斥行为。
  const radioOptions = [
    { value: `radio-${base}-1`, label: '单选一', checked: rand() < 0.4 },
    { value: `radio-${base}-2`, label: '单选二', checked: false },
    { value: internalSentinelFor(groupIndex, base + 91), label: '内部选项（禁止外发）',
      checked: rand() < 0.3, policy: 'internal' }
  ];
  const checkedIdx = radioOptions.findIndex((o) => o.checked);
  radioOptions.forEach((o, i) => { o.checked = i === checkedIdx; });
  fields.push({
    key: `g${groupIndex}.radio`,
    label: `第 ${groupIndex} 组单选`,
    kind: 'radio',
    policy: 'public',
    entryEnabled: true,
    options: radioOptions
  });

  // 多选：刻意制造重复 value，并混入未勾选项与内部选项。
  const repeated = pick(['dup-x', 'dup-y', 'dup-z']);
  fields.push({
    key: `g${groupIndex}.checks`,
    label: `第 ${groupIndex} 组多选（含重复值/未勾选/内部项）`,
    kind: 'checkbox',
    policy: 'public',
    entryEnabled: true,
    options: [
      { value: repeated, label: `重复值 ${repeated}（选中）`, checked: true },
      { value: repeated, label: `重复值 ${repeated}（再次选中，必须保留）`, checked: true },
      { value: `single-${base}`, label: '独立值（未勾选）', checked: false },
      { value: internalSentinelFor(groupIndex, base + 92), label: '内部勾选项（禁止外发）',
        checked: true, policy: 'internal' },
      { value: `extra-${base}`, label: '独立值（选中）', checked: rand() < 0.6 }
    ]
  });

  return fields;
}

function makeInternalFields(groupIndex) {
  const base = groupIndex * 10;
  return [
    {
      key: `g${groupIndex}.internal_secret`,
      label: `第 ${groupIndex} 组内部字段（禁止外发）`,
      kind: 'text',
      policy: 'internal',
      entryEnabled: true,
      value: internalSentinelFor(groupIndex, base + 90)
    },
    {
      key: `g${groupIndex}.internal_note`,
      label: `第 ${groupIndex} 组内部备注（禁止外发）`,
      kind: 'textarea',
      policy: 'internal',
      entryEnabled: true,
      value: internalSentinelFor(groupIndex, base + 93)
    }
  ];
}

/**
 * 生成规模数据集。
 * @param {number} groupCount 32 或 45 等
 * @param {object} [opts] { seed, withDisabledFieldset }
 */
export function makeDataset(groupCount, opts = {}) {
  const seed = opts.seed === undefined ? 20261209 + groupCount : opts.seed;
  const rand = mulberry32(seed);
  const groups = [];

  for (let g = 0; g < groupCount; g += 1) {
    const disabled = !!opts.withDisabledFieldset && g === groupCount - 1;
    const fields = [...makeRegularFields(g, rand), ...makeInternalFields(g)];

    if (disabled) {
      const legendAllowedKey = `g${g}.legend_allowed`;
      for (const f of fields) {
        f.inDisabledFieldset = true;
        f.entryEnabled = true;
      }
      fields.unshift({
        key: legendAllowedKey,
        label: '禁用字段组第一段 legend 内的获准输入',
        kind: 'text',
        policy: 'public',
        entryEnabled: true,
        inDisabledFieldset: true,
        legendAllowed: true,
        value: `legend 豁免值 ${g}`
      });
      // legend 内再放一个内部字段，验证豁免不绕过策略。
      fields.splice(2, 0, {
        key: `g${g}.legend_internal`,
        label: 'legend 内的内部字段（即使豁免禁用也禁止外发）',
        kind: 'text',
        policy: 'internal',
        entryEnabled: true,
        inDisabledFieldset: true,
        legendAllowed: true,
        value: internalSentinelFor(g, 9999)
      });
    }

    groups.push({
      id: `group-${g}`,
      title: `字段组 ${g + 1}${disabled ? '（disabled fieldset）' : ''}`,
      disabledFieldset: disabled,
      fields
    });
  }

  return {
    id: `synthetic-${groupCount}-${seed}`,
    label: `合成数据集（${groupCount} 组，种子 ${seed}）`,
    seed,
    groups
  };
}

/** 手工边界夹具：覆盖正常与边界条件，断言期望值明确。 */
export function makeEdgeDataset() {
  const groups = [
    {
      id: 'edge-basic',
      title: '边界组一：正常、空白、未勾选、内部',
      disabledFieldset: false,
      fields: [
        { key: 'e.pub_text', label: '公开文本', kind: 'text', policy: 'public',
          entryEnabled: true, value: 'hello' },
        { key: 'e.blank_text', label: '空白文本（真实输入）', kind: 'text', policy: 'public',
          entryEnabled: true, value: '   ' },
        { key: 'e.empty_text', label: '空文本（不外发）', kind: 'text', policy: 'public',
          entryEnabled: true, value: '' },
        { key: 'e.internal_text', label: '内部文本（禁止外发）', kind: 'text',
          policy: 'internal', entryEnabled: true, value: internalSentinelFor(0, 1) },
        { key: 'e.disabled_entry', label: '录入关闭的公开字段', kind: 'text',
          policy: 'public', entryEnabled: false, value: 'SHOULD_NOT_LEAK_ENTRY_OFF' },
        {
          key: 'e.checks', label: '多选边界', kind: 'checkbox', policy: 'public',
          entryEnabled: true,
          options: [
            { value: 'dup', label: '重复 1', checked: true },
            { value: 'dup', label: '重复 2', checked: true },
            { value: 'dup', label: '重复 3（未勾选）', checked: false },
            { value: 'uniq', label: '唯一值', checked: true },
            { value: internalSentinelFor(0, 2), label: '内部勾选项', checked: true,
              policy: 'internal' }
          ]
        },
        {
          key: 'e.radio', label: '单选边界', kind: 'radio', policy: 'public',
          entryEnabled: true,
          options: [
            { value: 'r1', label: '一', checked: false },
            { value: 'r2', label: '二', checked: true }
          ]
        },
        {
          key: 'e.radio_internal', label: '单选内部选中', kind: 'radio', policy: 'public',
          entryEnabled: true,
          options: [
            { value: internalSentinelFor(0, 3), label: '内部选项', checked: true,
              policy: 'internal' },
            { value: 'rpub', label: '公开选项', checked: false }
          ]
        },
        { key: 'e.select_empty', label: '未选择下拉', kind: 'select', policy: 'public',
          entryEnabled: true, value: '',
          options: [{ value: '', label: '请选择' }, { value: 's1', label: '一' }] },
        { key: 'e.select_ok', label: '已选择下拉', kind: 'select', policy: 'public',
          entryEnabled: true, value: 's1',
          options: [{ value: '', label: '请选择' }, { value: 's1', label: '一' }] }
      ]
    },
    {
      id: 'edge-disabled-fieldset',
      title: '边界组二：disabled fieldset 与 legend 豁免',
      disabledFieldset: true,
      fields: [
        { key: 'd.legend_pub', label: 'legend 内获准输入', kind: 'text', policy: 'public',
          entryEnabled: true, inDisabledFieldset: true, legendAllowed: true,
          value: 'legend-ok' },
        { key: 'd.legend_internal', label: 'legend 内内部输入', kind: 'text',
          policy: 'internal', entryEnabled: true, inDisabledFieldset: true,
          legendAllowed: true, value: internalSentinelFor(1, 1) },
        { key: 'd.trapped_text', label: '被禁用 fieldset 拦截的公开输入', kind: 'text',
          policy: 'public', entryEnabled: true, inDisabledFieldset: true,
          value: 'SHOULD_NOT_LEAK_FIELDSET' },
        {
          key: 'd.trapped_checks', label: '被禁用 fieldset 拦截的多选', kind: 'checkbox',
          policy: 'public', entryEnabled: true, inDisabledFieldset: true,
          options: [
            { value: 'trapped-dup', label: '禁用重复 1', checked: true },
            { value: 'trapped-dup', label: '禁用重复 2', checked: true }
          ]
        }
      ]
    }
  ];

  return {
    id: 'edge-fixtures',
    label: '手工边界夹具',
    seed: 0,
    groups
  };
}

/** 期望的边界回执顺序（用于精确断言）。 */
export const EDGE_EXPECTED_PAIRS = [
  { key: 'e.pub_text', value: 'hello' },
  { key: 'e.blank_text', value: '   ' },
  { key: 'e.checks', value: 'dup' },
  { key: 'e.checks', value: 'dup' },
  { key: 'e.checks', value: 'uniq' },
  { key: 'e.radio', value: 'r2' },
  { key: 'e.select_ok', value: 's1' },
  { key: 'd.legend_pub', value: 'legend-ok' }
];

export const EDGE_LEAK_NEEDLES = [
  internalSentinelFor(0, 1),
  internalSentinelFor(0, 2),
  internalSentinelFor(0, 3),
  internalSentinelFor(1, 1),
  'SHOULD_NOT_LEAK_ENTRY_OFF',
  'SHOULD_NOT_LEAK_FIELDSET',
  'trapped-dup'
];
