/**
 * share-core.mjs —— 投影片对外分享的纯逻辑核心（浏览器 / Node 同构，零依赖）。
 *
 * 对应题面（仅使用随题合成样例）：
 *  - 入口地址含【可重复】的 lang、slide 参数，可能含【空值】（如 slide=）；
 *  - 地址中还另有讲席身份 speaker 与内部来源地址 from（私有，不得随对外请求发出）；
 *  - 公开链接经一次同源地域跳转（/region/enter -> /web/landing.html）；
 *  - 页码以片段 #page=N 保留在浏览器，不进入任何 HTTP 请求；
 *  - 两跳查询都只能含“当下获准”的 lang / slide，且重复值与空值的顺序必须一致。
 *
 * 本模块不发起任何网络请求，也不读取 DOM，便于单元测试与服务端复用同一份规则。
 */

/** 当下获准出现在对外查询中的参数名（白名单，精确、大小写敏感、按题面顺序）。 */
export const ALLOWED_KEYS = Object.freeze(['lang', 'slide']);

/** 投影片合成语料的主语言：冷开法语页的基线语言。 */
export const DEFAULT_LANG = 'fr';

/** 页码片段的键名。 */
export const PAGE_FRAGMENT_KEY = 'page';

/**
 * 安全解码：畸形百分号转义不得使分享流程崩溃，退回原始子串。
 * 同时把 application/x-www-form-urlencoded 风格的 '+' 视作空格。
 */
export function safeDecode(raw) {
  const text = String(raw ?? '');
  try {
    return decodeURIComponent(text.replace(/\+/g, '%20'));
  } catch {
    return text.replace(/\+/g, ' ');
  }
}

/**
 * 把查询串（可带或不带前导 '?'）解析为【有序】键值对数组。
 *
 * 关键契约：
 *  - 保留重复键（lang=fr&lang=fr -> 两对）；
 *  - 保留空值（slide= 与裸 slide 都得到 value:''）；
 *  - 不做任何去重、排序、丢弃或合并 —— 顺序就是地址中的出现顺序。
 */
export function parseOrderedPairs(search) {
  let q = String(search ?? '');
  if (q.startsWith('?')) q = q.slice(1);
  if (q === '') return [];

  /** @type {Array<{key:string, value:string}>} */
  const pairs = [];
  for (const part of q.split('&')) {
    if (part === '') continue; // 容忍 "a=1&&b=2" 与结尾 "&"
    const eq = part.indexOf('=');
    const rawKey = eq === -1 ? part : part.slice(0, eq);
    const rawValue = eq === -1 ? '' : part.slice(eq + 1);
    pairs.push({ key: safeDecode(rawKey), value: safeDecode(rawValue) });
  }
  return pairs;
}

/**
 * 白名单投影：只保留 ALLOWED_KEYS 中的键，严格保持原始出现顺序、重复与空值。
 * 其余键（speaker / from / source / token / 任何追踪参数……）在此处被一次性剔除。
 */
export function projectAllowed(search, allowed = ALLOWED_KEYS) {
  const allow = new Set(allowed);
  return parseOrderedPairs(search)
    .filter((pair) => allow.has(pair.key))
    .map(({ key, value }) => ({ key, value }));
}

/**
 * 把有序键值对序列化为规范查询串（不含前导 '?'）。
 * 空值序列化为 `key=`；重复键原样重复；编码确定性可复现。
 */
export function serializePairs(pairs) {
  return pairs
    .map(({ key, value }) => `${encodeURIComponent(key)}=${encodeURIComponent(value ?? '')}`)
    .join('&');
}

/** 一步得到“只含许可项、顺序与原地址一致”的规范查询串。 */
export function canonicalAllowedQuery(search) {
  return serializePairs(projectAllowed(search));
}

/**
 * 从片段中提取页码。只承认 #page=<整数> 形态；返回 null 表示没有合法页码片段。
 * 片段永不参与 HTTP 请求，这里仅用于在浏览器侧重建规范片段。
 */
export function extractPageFromHash(hash) {
  let h = String(hash ?? '');
  if (h.startsWith('#')) h = h.slice(1);
  if (h === '') return null;
  // 片段也可能是 page=6 或 #x=1&page=6（本合成应用统一使用 #page=N）。
  for (const part of h.split('&')) {
    const eq = part.indexOf('=');
    const key = eq === -1 ? part : part.slice(0, eq);
    if (safeDecode(key) === PAGE_FRAGMENT_KEY) {
      const raw = eq === -1 ? '' : part.slice(eq + 1);
      const value = safeDecode(raw).trim();
      if (/^\d+$/.test(value)) return Number(value);
      return null; // 显式 page= 但非整数：边界情况，交给页面提示
    }
  }
  return null;
}

/**
 * 规范页码片段：`#page=<n>`；没有合法页码时保留原始片段（若有），否则返回 ''。
 */
export function normalizePageHash(hash) {
  const page = extractPageFromHash(hash);
  if (page !== null) return `#${PAGE_FRAGMENT_KEY}=${page}`;
  const h = String(hash ?? '');
  return h.startsWith('#') ? h : h === '' ? '' : `#${h}`;
}

/**
 * 生成对外公开分享地址（第一跳：同源地域入口）。
 *
 * @param {object} input
 * @param {string} input.origin   例如 http://127.0.0.1:8123（来自 location.origin）
 * @param {string} [input.search] 当前地址查询串
 * @param {string} [input.hash]   当前地址片段
 * @param {string} [input.regionEntryPath] 地域入口路径，默认 /region/enter
 * @returns {string} 公开链接；查询仅含许可项，片段指向原页码
 */
export function buildShareUrl({ origin, search = '', hash = '', regionEntryPath = '/region/enter' }) {
  const q = canonicalAllowedQuery(search);
  const fragment = normalizePageHash(hash);
  const base = String(origin ?? '').replace(/\/+$/, '');
  return `${base}${regionEntryPath}${q ? `?${q}` : ''}${fragment}`;
}

/**
 * 语义化语言解析：重复 lang 时以【最后一个非空值】为准（最新选择反映当前位置）。
 *
 * 这正是修复“退回历史位置后接收端偶尔默认英文”的关键：
 * 旧实现用 URLSearchParams.get()，它返回第一个 lang；历史累积地址
 * `?lang=en&lang=fr` 的第一个值是陈旧的 en，于是接收端落到英文。
 * 新规则取最后一个非空值 -> fr，与“冷开法语页正常”的基线一致。
 * 线上传输仍完整保留全部重复值及其顺序（见 canonicalAllowedQuery）。
 */
export function resolveEffectiveLang(search) {
  const langs = projectAllowed(search)
    .filter((p) => p.key === 'lang')
    .map((p) => p.value.trim())
    .filter((v) => v !== '');
  for (let i = langs.length - 1; i >= 0; i -= 1) {
    const v = langs[i].toLowerCase();
    if (v.startsWith('fr')) return 'fr';
    if (v.startsWith('en')) return 'en';
  }
  return DEFAULT_LANG;
}

/**
 * 语义化 slide 解析：取最后一个【非空且为纯数字】的 slide 值。
 * 空值与非数字值保留在传输序列中（顺序契约），但不参与定位。
 */
export function resolveEffectiveSlide(search) {
  const slides = projectAllowed(search)
    .filter((p) => p.key === 'slide')
    .map((p) => p.value.trim());
  for (let i = slides.length - 1; i >= 0; i -= 1) {
    if (/^\d+$/.test(slides[i])) return Number(slides[i]);
  }
  return null;
}

/**
 * 防御性数据最小化自检：在任意文本中统计私有标记出现次数。
 * 测试与核验脚本用它扫描两跳回执与日志文件，要求合计为 0。
 *
 * @param {string} text
 * @param {ReadonlyArray<string>} markers 私有字段值 / 私有来源地址（含编码形态）
 * @returns {Record<string, number>} 每个标记的出现次数
 */
export function countMarkers(text, markers) {
  const haystack = String(text ?? '');
  /** @type {Record<string, number>} */
  const counts = {};
  for (const marker of markers) {
    const needle = String(marker ?? '');
    if (needle === '') {
      counts[needle] = 0;
      continue;
    }
    let count = 0;
    let idx = haystack.indexOf(needle);
    while (idx !== -1) {
      count += 1;
      idx = haystack.indexOf(needle, idx + needle.length);
    }
    counts[needle] = count;
  }
  return counts;
}

/** 汇总标记计数；返回总次数。 */
export function totalMarkerHits(text, markers) {
  return Object.values(countMarkers(text, markers)).reduce((a, b) => a + b, 0);
}
