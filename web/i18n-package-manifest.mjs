// 语言包清单（浏览器与 Node 测试共用的唯一事实来源）。
//
// 题面给定的字节数是“语言脚本正文”的精确大小：
//   第一展厅加拿大法语主包      512 B  -> fr-CA.hall1.main
//   第二展厅加拿大法语新版主包  512 B  -> fr-CA.hall2.main
//   两间展厅共用的法语补充包    768 B  -> fr-CA.supplement
//   通用包                      384 B  -> fr-CA.common
// 冷页面走过两厅、每个包只实际传输一次：512 + 512 + 768 + 384 = 2176 B（预算上限）。
// 从未打开的德语展对应 de.main，冷走读计划中绝不包含它。

export const BUDGET_MAX_BYTES = 2176;

// 分层解析优先级（每个展厅各自一条链，高优先级在前）：
//   本厅主包(main) -> 共用法语补充包(supplement) -> 通用包(common)
// 关键路由（题面事实）：
//   h1.a 不在 h1 主包 -> 落到 supplement.a
//   h2.a 在新版 h2 主包 -> 命中 h2.main.a（不再被共用补充包覆盖）
//   h1.b / h2.b 始终命中各自主包
//   h1.c / h2.c 始终命中通用包

export const PACKAGE_SPECS = [
  {
    id: 'fr-CA.common',
    file: 'i18n/common.fr-CA.js',
    targetBytes: 384,
    lang: 'fr-CA',
    layer: 'common',
    hall: null,
    version: '1.4.0',
    title: '通用包',
    summary: '两厅共用的通用文案，c 始终取自这里。',
    messages: {
      c: 'Carte des salles — Suivez les étiquettes du pavillon.'
    }
  },
  {
    id: 'fr-CA.supplement',
    file: 'i18n/supplement.fr-CA.js',
    targetBytes: 768,
    lang: 'fr-CA',
    layer: 'supplement',
    hall: null,
    version: '1.2.0',
    title: '法语补充包（两厅共用）',
    summary: '第一厅的 a 取自本包；第二厅新版主包已有 a，按厅优先命中主包。',
    messages: {
      a: 'La salle des origines — Le canot d’écorce et les premiers échanges',
      extra_note: 'Notices supplémentaires communes aux deux salles.',
      timeline: 'Des premiers échanges aux réseaux d’aujourd’hui.',
      audio_hint: 'Écoutez le récit des gardiens du savoir.'
    }
  },
  {
    id: 'fr-CA.hall1.main',
    file: 'i18n/hall1.fr-CA.js',
    targetBytes: 512,
    lang: 'fr-CA',
    layer: 'main',
    hall: 'h1',
    version: '1.0.0',
    title: '第一展厅 · 加拿大法语主包',
    summary: '首屏展厅主包；注意：旧版主包没有 a，第一厅的 a 回退到共用补充包。',
    messages: {
      b: 'Le canot d’écorce — Savoir-faire ancestral des Premières Nations',
      hall_title: 'Salle 1 — Les premiers gestes',
      hall_intro: 'Les objets racontent les gestes fondateurs du pavillon.'
    }
  },
  {
    id: 'fr-CA.hall2.main',
    file: 'i18n/hall2.fr-CA.js',
    targetBytes: 512,
    lang: 'fr-CA',
    layer: 'main',
    hall: 'h2',
    version: '2.0.0',
    title: '第二展厅 · 加拿大法语新版主包',
    summary: '切换到第二厅时按需加载；新版主包已自带 a 的译文，优先级高于共用补充包。',
    messages: {
      a: 'La nouvelle galerie — Lumière, numérique et création contemporaine',
      b: 'L’œuvre interactive — Le dialogue entre la matière et l’écran',
      hall_title: 'Salle 2 — La nouvelle galerie',
      hall_intro: 'Une scénographie nouvelle pour les œuvres récentes.'
    }
  },
  {
    id: 'de.main',
    file: 'i18n/de/de.main.js',
    targetBytes: 600,
    lang: 'de',
    layer: 'main',
    hall: 'de',
    version: '1.0.0',
    title: '德语展主包（从未开放）',
    summary: '磁盘上存在的合成德语包；冷页面只走法语两厅，运行时绝不请求它。',
    messages: {
      a: 'Neue Galerie – Licht, Digitales und zeitgenössische Kunst',
      b: 'Interaktives Werk – Dialog zwischen Material und Bildschirm',
      c: 'Saalkarte – Folgen Sie den Etiketten durch die Ausstellung.'
    }
  }
];

const specById = new Map(PACKAGE_SPECS.map((spec) => [spec.id, spec]));

export function getPackageSpec(id) {
  return specById.get(id) ?? null;
}

// 把清单规格编译成“语言脚本正文”文件内容：
// 一个可被运行时 fetch 后用注册函数求值的普通 JS 脚本（非 ESM import，
// 以便同一套核心在浏览器与 Node 的真实 HTTP 测试中运行）。
// 末尾用纯 ASCII 校准注释把文件精确填充到 spec.targetBytes 字节。
export function buildPackageScript(spec) {
  // 紧凑单行头：保留包身份与目标字节，尽量把 384/512 的小目标留给脚本正文。
  const header =
    '/* i18n-package ' + spec.id + ' ' + spec.lang + '/' + spec.layer +
    ' hall=' + (spec.hall ?? '-') + ' v' + spec.version +
    ' target=' + spec.targetBytes + ' bytes; synthetic fixture */\n';

  const payloadObject = {
    id: spec.id,
    lang: spec.lang,
    layer: spec.layer,
    hall: spec.hall ?? null,
    version: spec.version,
    messages: spec.messages
  };
  const payload = 'registerI18nPackage(' + JSON.stringify(payloadObject) + ');\n';
  const base = header + payload;
  const baseBytes = new TextEncoder().encode(base).length;

  // 填充块形如 /*<N spaces>*/\n，固定开销 5 字节（/*、*/、\n）。
  const paddingOverhead = 5;
  const padCount = spec.targetBytes - baseBytes - paddingOverhead;
  if (!Number.isInteger(padCount) || padCount < 0) {
    throw new Error(
      `Package ${spec.id}: content is ${baseBytes} bytes but target is ${spec.targetBytes}; ` +
      `need at least ${baseBytes + paddingOverhead} bytes.`
    );
  }
  const padding = '/*' + ' '.repeat(padCount) + '*/\n';
  const output = base + padding;
  const finalBytes = new TextEncoder().encode(output).length;
  if (finalBytes !== spec.targetBytes) {
    throw new Error(`Package ${spec.id}: internal byte math error (${finalBytes} !== ${spec.targetBytes})`);
  }
  return output;
}
