// 展陈壳样例的唯一事实来源：分组、祖先声明、本级声明与内页签名。
// 纯数据、无 DOM 依赖，浏览器与 Node 测试共享同一份配置。

export const LEAF_MODES = {
  DECLARED: 'declared', // 第二级（组页）按其声明写出 allow 属性
  SILENT: 'silent', // 第二级不再申请权限：内页 iframe 不写 allow
};

export const LAYOUTS = {
  SIDE_BY_SIDE: 'side-by-side', // 两组同屏
  SWAPPED: 'swapped', // 两组同屏，次序互换
};

export const GROUPS = [
  {
    id: 'narration',
    label: '讲解组',
    summary: '讲解组子页可申请全屏：祖先允许，本级也允许。',
    // 展陈壳 → 二级组页：祖先声明（HTML iframe allow 属性）。
    ancestorAllow: 'fullscreen',
    ancestorAllows: true,
    // 二级组页 → 内页：本级声明（声明模式下写入）。
    localAllow: 'fullscreen',
    localAllows: true,
    leaves: [
      {
        id: 'narration-primary',
        label: '讲解页 · 一号',
        src: '/previews/narration-primary.html',
        signature: '讲解签名 · 晨光展厅 · 一号讲解页',
        requestsFullscreen: true,
      },
      {
        id: 'narration-secondary',
        label: '讲解页 · 二号',
        src: '/previews/narration-secondary.html',
        signature: '讲解签名 · 晨光展厅 · 二号讲解页',
        requestsFullscreen: true,
      },
    ],
  },
  {
    id: 'attribution',
    label: '署名组',
    summary: '普通署名页即使自己声明需要全屏，有效权限也始终关闭。',
    // 祖先禁止：下级无论怎么写 allow，都无法重新开启。
    ancestorAllow: "fullscreen 'none'",
    ancestorAllows: false,
    // 本级也声明不允许（公共样例：二级页分别声明允许和不允许）。
    localAllow: "fullscreen 'none'",
    localAllows: false,
    leaves: [
      {
        id: 'attribution-primary',
        label: '署名页 · 甲',
        src: '/previews/attribution-primary.html',
        signature: '署名 · 策展研究组 · 合成样例甲',
        requestsFullscreen: true,
      },
      {
        id: 'attribution-secondary',
        label: '署名页 · 乙',
        src: '/previews/attribution-secondary.html',
        signature: '署名 · 灯光设计组 · 合成样例乙',
        requestsFullscreen: true,
      },
    ],
  },
];

export const GROUP_ORDER = ['narration', 'attribution'];

export function getGroup(id) {
  return GROUPS.find((group) => group.id === id) ?? null;
}

export function normalizeLayout(value) {
  return value === LAYOUTS.SWAPPED ? LAYOUTS.SWAPPED : LAYOUTS.SIDE_BY_SIDE;
}

export function normalizeMode(value) {
  return value === LEAF_MODES.SILENT ? LEAF_MODES.SILENT : LEAF_MODES.DECLARED;
}

/**
 * 某个内页 iframe 实际写入的 allow 值。
 * silent（第二级不再申请权限）返回 null，表示不写 allow 属性。
 */
export function resolveLeafAllow(group, mode) {
  if (!group) return null;
  return normalizeMode(mode) === LEAF_MODES.SILENT ? null : group.localAllow;
}

/**
 * 依据祖先声明与本级声明的合取，推算有效全屏资格。
 * silent 模式下本级不写 allow，同源内页回落到浏览器默认 allowlist（self），
 * 因此本级视为允许；祖先声明仍然生效。
 */
export function expectedEffectiveFullscreen(group, mode) {
  const local = normalizeMode(mode) === LEAF_MODES.SILENT ? true : group.localAllows;
  return group.ancestorAllows === true && local === true;
}

export function orderedGroups(layout) {
  const order =
    normalizeLayout(layout) === LAYOUTS.SWAPPED ? [...GROUP_ORDER].reverse() : GROUP_ORDER;
  return order.map((id) => getGroup(id));
}
