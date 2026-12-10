/**
 * 色票检索页 —— 共享核心（浏览器与 Node 测试同一份实现，无 DOM 依赖）。
 *
 * 题面约束（公开样例锚定）：
 *  - 索引每页 7 张；末页不足 7 张。
 *  - 公开样例：第 3 页（从 0 起）页内 2 号命中，该页两张结果是 35 和 36；
 *    可观察结果为“缩略图 2 份，索引 4 页”。
 *  - 因此合成目录的卡号从 13 起顺序编号：0 基第 3 页含卡号 34..40，
 *    页内 1 基第 2 号（= 0 基 slot 1）正是卡号 35，其同页直接后继为 36。
 *  - 检索逐页读取索引，在“首个命中页”立即停止，绝不请求下一页；
 *    结果窗口只包含命中项与其同页直接后继（页末命中时只有命中项）。
 *  - 每张缩略图响应固定 4096 字节（4 KiB）。
 */

export const PAGE_SIZE = 7;
export const THUMB_BYTES = 4096;
export const FIRST_CARD_NO = 13;
export const CARD_COUNT = 45; // 卡号 13..57；7 个索引页，末页（第 6 页）仅 3 张

/** 45 个合成色票的固定色值（全部定宽 #rrggbb，便于静态缩略图模板等长）。 */
export const PALETTE = [
  '#C0392B', '#D6336C', '#A0522D', '#F2C200', '#FFE066', '#FFB347', '#FF7F24',
  '#FFBF00', '#8B5A2B', '#C19A6B', '#9C6B30', '#6B3A2A', '#4B2E39', '#7B2D8E',
  '#B784A7', '#5E4B8B', '#B19CD9', '#FF6B9D', '#E86A92', '#D43D2A', '#FF7F50',
  '#DC143C', '#E34234', '#B22222', '#FF007F', '#FFB7C5', '#E8F0F2', '#7FB3A8',
  '#A8D5BA', '#9ACD32', '#78A968', '#2E8B57', '#00A86B', '#2F5D8C', '#1E3A8A',
  '#1F4E79', '#2C3E50', '#1B2A4A', '#0F2B46', '#4A5568', '#232323', '#3B2A20',
  '#333333', '#8C8C8C', '#E6E6E6',
];

/** 与 PALETTE 一一对应的合成中文色名（均唯一）。 */
export const COLOR_NAMES = [
  '朱砂', '胭脂', '赭石', '藤黄', '鹅黄', '杏黄', '橘橙',
  '琥珀', '茶色', '驼色', '焦糖', '栗色', '紫檀', '绛紫',
  '藕荷', '黛紫', '丁香', '桃红', '海棠', '石榴', '珊瑚',
  '绯红', '丹砂', '霁红', '玫红', '樱粉', '月白', '青瓷',
  '豆青', '柳绿', '竹青', '松绿', '翡翠', '石青', '靛蓝',
  '霁蓝', '黛蓝', '藏青', '墨蓝', '鸦青', '玄色', '乌木',
  '炭黑', '烟灰', '银白',
];

function hexToRgb(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex);
  if (!m) throw new Error(`bad hex: ${hex}`);
  const n = Number.parseInt(m[1], 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}

function luminance({ r, g, b }) {
  const chan = (v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b);
}

/** 构造确定性的合成目录。 */
export function buildCatalog() {
  if (PALETTE.length !== CARD_COUNT || COLOR_NAMES.length !== CARD_COUNT) {
    throw new Error('PALETTE / COLOR_NAMES 长度必须等于 CARD_COUNT');
  }
  return PALETTE.map((hex, i) => {
    const cardNo = FIRST_CARD_NO + i;
    const page = Math.floor(i / PAGE_SIZE);
    const slot = i % PAGE_SIZE; // 0 基页内槽位
    const rgb = hexToRgb(hex);
    return {
      cardNo,
      code: `SC-${String(cardNo).padStart(3, '0')}`,
      name: COLOR_NAMES[i],
      hex,
      rgb,
      textOnSwatch: luminance(rgb) > 0.55 ? '#1f2933' : '#ffffff',
      index: i,
      page,
      slot,
      ordinal: slot + 1, // 1 基“页内号”
    };
  });
}

export const CATALOG = buildCatalog();
export const PAGE_COUNT = Math.ceil(CATALOG.length / PAGE_SIZE); // 7
export const LAST_PAGE_SIZE = CATALOG.length - (PAGE_COUNT - 1) * PAGE_SIZE; // 3

/** 取某一索引页的条目（按页内顺序）。 */
export function pageEntries(page) {
  if (!Number.isInteger(page) || page < 0 || page >= PAGE_COUNT) {
    throw new RangeError(`索引页越界: ${page}（共 ${PAGE_COUNT} 页）`);
  }
  return CATALOG.filter((e) => e.page === page);
}

export function normalizeQuery(q) {
  return String(q ?? '').trim().toLowerCase().normalize('NFKC');
}

/** 检索匹配：卡号（含 3 位补零）、色号、色名、色值均可作为合成输入。 */
export function matchesEntry(entry, rawQuery) {
  const q = normalizeQuery(rawQuery);
  if (!q) return false;
  if (String(entry.cardNo) === q) return true;
  if (String(entry.cardNo).padStart(3, '0') === q) return true;
  if (entry.code.toLowerCase() === q) return true;
  if (entry.name.includes(q)) return true;
  if (entry.code.toLowerCase().includes(q)) return true;
  if (entry.hex.toLowerCase() === q || entry.hex.toLowerCase().slice(1) === q) return true;
  return false;
}

/**
 * 逐页检索的纯逻辑驱动（浏览器与 HTTP 测试共用，保证行为一致）。
 *
 * @param {object} opts
 * @param {string} opts.query 检索输入
 * @param {(page:number)=>Promise<{pageCount:number, entries:Array}>} opts.fetchIndexPage
 *        读取一个索引页（真实实现走 HTTP /api/index，静态预览可回退到内置目录）
 * @param {AbortSignal} [opts.signal]
 * @param {(page:number, data:object)=>void} [opts.onPage] 每读到一页的回调（用于索引轨迹/对照模式）
 * @returns {Promise<object>} hit 结果（含 window 窗口）或 empty 结果
 */
export async function retrieve({ query, fetchIndexPage, signal, onPage }) {
  const pages = [];
  for (let page = 0; ; page += 1) {
    if (signal?.aborted) {
      const err = new DOMException('检索已中止', 'AbortError');
      throw err;
    }
    const data = await fetchIndexPage(page);
    pages.push(page);
    onPage?.(page, data);

    const slot = data.entries.findIndex((e) => matchesEntry(e, query));
    if (slot !== -1) {
      const hit = data.entries[slot];
      // 窗口只露出命中项与“同页”的直接后继；页末（含末页末张）时没有后继。
      const successor = slot + 1 < data.entries.length ? data.entries[slot + 1] : null;
      const window = successor ? [hit, successor] : [hit];
      return {
        status: 'hit',
        query: String(query ?? ''),
        pages,
        indexPagesRequested: pages.length,
        hitPage: page,
        hitSlot: slot,
        hitOrdinal: slot + 1,
        hitCardNo: hit.cardNo,
        hit,
        successor,
        window,
        visibleCardNos: window.map((e) => e.cardNo),
        visibleCount: window.length,
      };
    }

    if (page + 1 >= data.pageCount) {
      return {
        status: 'empty',
        query: String(query ?? ''),
        pages,
        indexPagesRequested: pages.length,
        window: [],
        visibleCardNos: [],
        visibleCount: 0,
      };
    }
  }
}

/**
 * 公开样例 + 正常/边界条件场景矩阵。
 * expect 中的计数即“这次应当发生的真实网络响应数”的契约：
 * 正确实现下 缩略图响应数 === visibleCount，索引页数 === indexPages。
 */
export const SCENARIOS = [
  {
    id: 'sample',
    group: 'public',
    label: '公开样例｜0基第3页·页内2号命中（35，后继36）',
    query: '35',
    expect: {
      status: 'hit', hitPage: 3, hitSlot: 1, hitOrdinal: 2,
      cardNos: [35, 36], indexPages: 4, thumbResponses: 2,
      note: '第3页（从0起）页内2号命中，两张结果 35 和 36；缩略图2份、索引4页。',
    },
  },
  {
    id: 'first-page-first-slot',
    group: 'boundary',
    label: '边界｜首页第1号 13（窗口 13/14，索引1页）',
    query: '13',
    expect: {
      status: 'hit', hitPage: 0, hitSlot: 0, hitOrdinal: 1,
      cardNos: [13, 14], indexPages: 1, thumbResponses: 2,
    },
  },
  {
    id: 'page1-cold',
    group: 'cold',
    label: '冷页｜0基第1页（物理第2页）首槽 20（20/21）',
    query: '20',
    expect: {
      status: 'hit', hitPage: 1, hitSlot: 0, hitOrdinal: 1,
      cardNos: [20, 21], indexPages: 2, thumbResponses: 2,
    },
  },
  {
    id: 'page2-cold',
    group: 'cold',
    label: '冷页｜0基第2页 页内3号 29（29/30）',
    query: '29',
    expect: {
      status: 'hit', hitPage: 2, hitSlot: 2, hitOrdinal: 3,
      cardNos: [29, 30], indexPages: 3, thumbResponses: 2,
    },
  },
  {
    id: 'page3-first-slot',
    group: 'boundary',
    label: '边界｜样例同页首槽 34（34/35）',
    query: '34',
    expect: {
      status: 'hit', hitPage: 3, hitSlot: 0, hitOrdinal: 1,
      cardNos: [34, 35], indexPages: 4, thumbResponses: 2,
    },
  },
  {
    id: 'page4-cold',
    group: 'cold',
    label: '冷页｜0基第4页 页内3号 43（43/44）',
    query: '43',
    expect: {
      status: 'hit', hitPage: 4, hitSlot: 2, hitOrdinal: 3,
      cardNos: [43, 44], indexPages: 5, thumbResponses: 2,
    },
  },
  {
    id: 'full-page-end-p2',
    group: 'boundary',
    label: '页末命中｜0基第2页第7号 33（仅显示 33 一张）',
    query: '33',
    expect: {
      status: 'hit', hitPage: 2, hitSlot: 6, hitOrdinal: 7,
      cardNos: [33], indexPages: 3, thumbResponses: 1,
    },
  },
  {
    id: 'full-page-end-p4',
    group: 'boundary',
    label: '页末命中｜0基第4页第7号 47（仅显示 47 一张）',
    query: '47',
    expect: {
      status: 'hit', hitPage: 4, hitSlot: 6, hitOrdinal: 7,
      cardNos: [47], indexPages: 5, thumbResponses: 1,
    },
  },
  {
    id: 'last-partial-middle',
    group: 'boundary',
    label: '末页不足7张｜末页第2号 56（56/57，索引7页）',
    query: '56',
    expect: {
      status: 'hit', hitPage: 6, hitSlot: 1, hitOrdinal: 2,
      cardNos: [56, 57], indexPages: 7, thumbResponses: 2,
    },
  },
  {
    id: 'last-item-end',
    group: 'boundary',
    label: '全目录末项｜末页末张 57（仅显示 57 一张）',
    query: '57',
    expect: {
      status: 'hit', hitPage: 6, hitSlot: 2, hitOrdinal: 3,
      cardNos: [57], indexPages: 7, thumbResponses: 1,
    },
  },
  {
    id: 'name-keyword',
    group: 'keyword',
    label: '关键字｜按色名“竹青”命中 43（43/44）',
    query: '竹青',
    expect: {
      status: 'hit', hitPage: 4, hitSlot: 2, hitOrdinal: 3,
      cardNos: [43, 44], indexPages: 5, thumbResponses: 2,
    },
  },
  {
    id: 'no-hit',
    group: 'empty',
    label: '无命中｜卡号 999（翻完 7 页后明确结束，0 缩略图）',
    query: '999',
    expect: {
      status: 'empty', hitPage: null, hitSlot: null, hitOrdinal: null,
      cardNos: [], indexPages: 7, thumbResponses: 0,
      note: '索引全部读完仍无命中，显示明确结束态，不请求任何缩略图。',
    },
  },
];

export function getScenario(id) {
  return SCENARIOS.find((s) => s.id === id) ?? null;
}

/**
 * 缩略图 URL（相对当前文档解析）。浏览器只在窗口确定后为可见卡片创建 <img>。
 * 在 `node server.js`（public 为根）下解析为 /thumbs/card-N.svg；
 * 在“工作区根目录起静态服务、打开 /public/index.html”的布局下解析为 /public/thumbs/card-N.svg。
 */
export function thumbUrl(cardNo) {
  return `thumbs/card-${cardNo}.svg`;
}

/**
 * 构造一张合法的 SVG 色票缩略图标记。
 * 所有可变字段均定宽（卡号两位、色值 #rrggbb、色号 SC-NNN），
 * 因此不同卡片的基础模板长度一致；用注释中的空格把响应精确填充到 targetBytes。
 */
export function buildThumbSvg(entry, targetBytes = THUMB_BYTES) {
  const textColor = entry.textOnSwatch || '#ffffff';
  const template = (padSpaces) => `<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128" role="img" aria-label="色票 ${entry.cardNo} ${entry.name}">
<rect width="128" height="128" fill="${entry.hex}"/>
<rect x="0" y="0" width="128" height="14" fill="#000000" opacity="0.20"/>
<rect x="0" y="114" width="128" height="14" fill="#ffffff" opacity="0.25"/>
<rect x="10" y="10" width="108" height="108" fill="none" stroke="#ffffff" stroke-opacity="0.55" stroke-width="2"/>
<text x="64" y="74" font-family="Arial, 'Helvetica Neue', sans-serif" font-size="46" font-weight="700" fill="${textColor}" text-anchor="middle">${String(entry.cardNo).padStart(2, '0')}</text>
<text x="64" y="99" font-family="Arial, 'Helvetica Neue', sans-serif" font-size="14" letter-spacing="2" fill="${textColor}" text-anchor="middle">${entry.code}</text>
<!--${' '.repeat(padSpaces)}-->
</svg>
`;
  const zeroPad = template(0);
  const byteLen = (s) => new TextEncoder().encode(s).length;
  const currentBytes = byteLen(zeroPad);
  const pad = targetBytes - currentBytes;
  if (!Number.isInteger(pad) || pad < 0) {
    throw new Error(`缩略图模板无法填充到 ${targetBytes} 字节（基础长度 ${currentBytes}）`);
  }
  const out = template(pad);
  if (byteLen(out) !== targetBytes) {
    throw new Error('缩略图填充长度计算错误');
  }
  return out;
}
