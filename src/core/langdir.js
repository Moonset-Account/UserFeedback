/**
 * langdir.js — 有效语言 / 书写方向 / 分词 / 读音解析（纯逻辑，无 DOM 依赖）。
 *
 * 约定（与题面验收口径一致）：
 * 1. 有效语言 = 从词所在文本节点的父元素开始、沿祖先链向上，第一个非空的 lang；
 *    整条链都没有时为 'und'（未定义）。空字符串 lang 视为未声明，继续向外继承。
 * 2. 有效书写方向：链上最近的显式 dir="ltr|rtl" 优先；dir="auto"/空值不直接决定；
 *    没有任何显式方向时，按有效语言的文字脚本推导（阿拉伯语系 → rtl，其余 → ltr）。
 * 3. 分词：汉字按单个字切分（逐词/逐字核对），其他字母与标记序列作为一个词，
 *    数字单独成词；标点与空白仅作分隔符，不进入词元。
 *
 * 该模块同时被浏览器页面与 Node 测试引用，保证测试与生产使用同一套规则。
 */

export const RTL_LANG_PREFIXES = [
  'ar', // Arabic
  'he', 'iw', // Hebrew（iw 为旧标签）
  'fa', // Persian
  'ur', // Urdu
  'ps', // Pashto
  'sd', // Sindhi
  'yi', // Yiddish
  'ku', // Kurdish（阿拉伯字母变体在样例中按 ar 语境处理）
  'dv', // Dhivehi
];

/** 取语言标签的主语言子标签，例如 zh-Hans -> zh，ar-SA -> ar。 */
export function primaryLang(tag) {
  if (tag === null || tag === undefined) return '';
  return String(tag).trim().toLowerCase().split(/[-_]/)[0];
}

/** 按语言主标签推导默认书写方向。 */
export function dirForLang(lang) {
  return RTL_LANG_PREFIXES.includes(primaryLang(lang)) ? 'rtl' : 'ltr';
}

/**
 * 从祖先属性链解析有效语言。
 * @param {Array<{lang?:string|null, dir?:string|null}>} chain 最近祖先在前
 * @returns {string} BCP 47 风格语言标签，或 'und'
 */
export function effectiveLangFromChain(chain) {
  if (!Array.isArray(chain)) return 'und';
  for (const attrs of chain) {
    const v = attrs && attrs.lang;
    if (v !== null && v !== undefined && String(v).trim() !== '') {
      return String(v).trim();
    }
  }
  return 'und';
}

/**
 * 从祖先属性链解析有效书写方向。
 * @param {Array<{lang?:string|null, dir?:string|null}>} chain 最近祖先在前
 * @param {string} [lang] 可选的已解析有效语言，避免重复计算
 */
export function directionFromChain(chain, lang) {
  const effectiveLang = lang || effectiveLangFromChain(chain);
  if (Array.isArray(chain)) {
    for (const attrs of chain) {
      const d = attrs && attrs.dir;
      if (d === null || d === undefined) continue;
      const v = String(d).trim().toLowerCase();
      if (v === 'ltr' || v === 'rtl') return v;
      // dir="auto" 或空值：交给更外层的显式 dir；全部缺失时按语言脚本推导。
    }
  }
  return dirForLang(effectiveLang);
}

/** 词元正则：单个汉字（逐字核对）| 连续字母/组合标记 | 连续数字。 */
export const TOKEN_REGEX_SOURCE = String.raw`\p{Script=Han}|[\p{L}\p{M}]+|\d+`;

/**
 * 把一段文本切成词元。
 * @param {string} text
 * @returns {Array<{text:string, index:number}>}
 */
export function tokenizeText(text) {
  const out = [];
  if (!text || typeof text !== 'string') return out;
  const re = new RegExp(TOKEN_REGEX_SOURCE, 'gu');
  let m;
  while ((m = re.exec(text)) !== null) {
    out.push({ text: m[0], index: m.index });
    if (re.lastIndex === m.index) re.lastIndex += 1; // 防御零宽匹配死循环
  }
  return out;
}

/** 读音查表用词形归一化：小写 + 去掉阿拉伯语附加音符/通用组合记号（词面本身保持原样展示）。 */
export function normalizeLookupWord(s) {
  return String(s)
    .toLowerCase()
    .normalize('NFD')
    .replace(/[ؐ-ًؚ-ٰٟۖ-ۭ̀-ͯ]/g, '');
}

/** 读音表索引缓存：按表对象缓存“归一化键 -> 读音”，避免每个词元重复归一化整张表。 */
const readingIndexCache = new WeakMap();

function readingIndex(table) {
  let idx = readingIndexCache.get(table);
  if (!idx) {
    idx = new Map();
    for (const [key, value] of Object.entries(table)) {
      const sep = key.indexOf('|');
      if (sep < 0) continue;
      const lang = key.slice(0, sep);
      const word = normalizeLookupWord(key.slice(sep + 1));
      idx.set(`${lang}|${word}`, value);
    }
    readingIndexCache.set(table, idx);
  }
  return idx;
}

/**
 * 从随题合成读音表中解析读音。
 * 键优先使用完整语言标签（如 zh-Hans|多、ar|عند、en|as），再回退主语言标签；
 * 词形按小写并忽略阿拉伯语音符匹配（英文句首大写不影响读音）。
 * @param {Record<string,string>} table
 * @param {string} lang 有效语言标签
 * @param {string} tokenText 词面
 * @returns {string|null}
 */
export function readingFor(table, lang, tokenText) {
  if (!table || !tokenText) return null;
  const idx = readingIndex(table);
  const t = normalizeLookupWord(tokenText);
  return idx.get(`${lang}|${t}`) ?? idx.get(`${primaryLang(lang)}|${t}`) ?? null;
}

/** 折叠空白并去除首尾，用于段落级文本保真比对（标点保留）。 */
export function normalizeText(text) {
  return String(text || '').replace(/\s+/g, ' ').trim();
}

/** 统计词元中各有效语言/方向的分布，供汇总卡片使用。 */
export function summarizeTokens(tokens) {
  const byLang = new Map();
  const byDir = new Map();
  for (const t of tokens) {
    byLang.set(t.lang, (byLang.get(t.lang) || 0) + 1);
    byDir.set(t.dir, (byDir.get(t.dir) || 0) + 1);
  }
  return {
    total: tokens.length,
    byLang: Object.fromEntries(byLang),
    byDir: Object.fromEntries(byDir),
    readingMissing: tokens.filter((t) => t.reading === null || t.reading === undefined).length,
  };
}
