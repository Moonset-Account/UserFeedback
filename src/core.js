// src/core.js
// 索引尺核心：纯逻辑 + 合成文档夹具 + 确定性布局预言 + 几何读取台账 + 预算场景。
// 本文件不依赖 DOM，可同时被浏览器（src/app.js、tests/browser-test.js）与
// Node 测试（tests/core.test.mjs）复用。所有输入均为本地合成数据。

// ---------------------------------------------------------------------------
// 题面常量
// ---------------------------------------------------------------------------

/** 题面给出的两折叠状态几何读取总预算（次）。 */
export const BUDGET_GEOMETRY_READS = 1984;

/** 题面主批次：32 次定位。 */
export const BATCH_SIZE = 32;

/** 扩展批次：查询数增加到 45，预算仍须守住。 */
export const STRESS_BATCH_SIZE = 45;

/** 两个折叠状态。 */
export const STATES = Object.freeze(['expanded', 'collapsed']);

// ---------------------------------------------------------------------------
// 确定性布局常量（必须与 assets/styles.css 中的像素值保持一致；
// 浏览器测试会用真实 getBoundingClientRect 逐项核对该预言）。
// ---------------------------------------------------------------------------

export const LAYOUT = Object.freeze({
  paddingTop: 24, // #doc-content 上内边距
  paddingBottom: 160, // #doc-content 下内边距
  paddingX: 28,
  gap: 16, // #doc-content 的 flex column gap
  headingHeight: 46, // 普通标题固定高度（盒模型 border-box，无边框）
  tieRowHeight: 60, // 同高标题行高度；行内三个标题同高
  paraHeight: 84, // 合成正文占位块默认高度
  collapseBodyHeight: 432, // 折叠区展开时主体高度；折叠时整块 display:none
  scrollViewHeight: 640, // 滚动视口固定高度（与 CSS .doc-scroll 一致）
});

// ---------------------------------------------------------------------------
// 合成文档：32 个标题。H07/H08/H09 是同一高度行内的三个标题；
// H12 之后紧跟折叠区主体（展开 432px，折叠后不占位）。
// ---------------------------------------------------------------------------

const TITLES = [
  '索引尺说明：滚动位置之前的最近标题', // h-01
  '一、文档结构与标题序列', // h-02
  '1.1 标题的文档顺序', // h-03
  '1.2 几何位置的读取方式', // h-04
  '二、同高标题的判定', // h-05
  '2.1 并列标题如何落在同一高度', // h-06
  '同高组 · 甲（H07）', // h-07
  '同高组 · 乙（H08）', // h-08
  '同高组 · 丙（H09）', // h-09
  '2.2 同高时以文档中最后一个为准', // h-10
  '三、折叠区域', // h-11
  '3.1 折叠区：合成历史记录（可折叠）', // h-12
  '3.2 折叠后几何位置整体重排', // h-13
  '3.3 状态切换后的索引重建', // h-14
  '四、批量定位核验', // h-15
  '4.1 三十二次定位批次', // h-16
  '4.2 跨过折叠区的采样', // h-17
  '4.3 折叠前后分别核对', // h-18
  '五、几何读取预算', // h-19
  '5.1 每次定位都逐标题读几何的代价', // h-20
  '5.2 每个折叠状态每个标题只读一次', // h-21
  '5.3 预算一千九百八十四次', // h-22
  '六、边界条件', // h-23
  '6.1 滚动位置恰好落在标题上', // h-24
  '6.2 滚动位置在标题前一像素', // h-25
  '6.3 多个标题完全同高', // h-26
  '七、查询数增长', // h-27
  '7.1 四十五次查询仍守住预算', // h-28
  '7.2 缓存命中的定位不再读取几何', // h-29
  '八、核验结论', // h-30
  '8.1 正常路径全部正确', // h-31
  '8.2 边界路径与预算路径全部通过', // h-32
];

export const HEADING_COUNT = TITLES.length; // 32

export function headingId(index1Based) {
  return `h-${String(index1Based).padStart(2, '0')}`;
}

/** 标题描述符：order 即文档顺序（0 起）。 */
export const HEADINGS = Object.freeze(
  TITLES.map((title, order) => Object.freeze({ id: headingId(order + 1), order, title })),
);

export const HEADING_IDS = Object.freeze(HEADINGS.map((h) => h.id));

export const TIE_GROUP_IDS = Object.freeze(['h-07', 'h-08', 'h-09']);
export const COLLAPSE_HEADER_ID = 'h-12';

/**
 * 文档流描述符（与 src/render-document.js 的真实 DOM 一一对应）：
 *  - { t:'h', id }                 普通标题（直接 flex 子项）
 *  - { t:'tie', ids:[...] }        同高标题行（一个 flex 子项，内含三个 h2）
 *  - { t:'p', h }                  固定高度合成正文块
 *  - { t:'collapse', h }           折叠区主体；collapsed 状态下不渲染占位
 */
export const FLOW = Object.freeze([
  { t: 'h', id: 'h-01' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-02' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-03' },
  { t: 'p', h: 64 },
  { t: 'h', id: 'h-04' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-05' },
  { t: 'p', h: 72 },
  { t: 'h', id: 'h-06' },
  { t: 'p', h: 56 },
  { t: 'tie', ids: TIE_GROUP_IDS.slice() },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-10' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-11' },
  { t: 'p', h: 72 },
  { t: 'h', id: COLLAPSE_HEADER_ID },
  { t: 'collapse', h: LAYOUT.collapseBodyHeight },
  { t: 'h', id: 'h-13' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-14' },
  { t: 'p', h: 64 },
  { t: 'h', id: 'h-15' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-16' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-17' },
  { t: 'p', h: 72 },
  { t: 'h', id: 'h-18' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-19' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-20' },
  { t: 'p', h: 64 },
  { t: 'h', id: 'h-21' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-22' },
  { t: 'p', h: 72 },
  { t: 'h', id: 'h-23' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-24' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-25' },
  { t: 'p', h: 64 },
  { t: 'h', id: 'h-26' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-27' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-28' },
  { t: 'p', h: 72 },
  { t: 'h', id: 'h-29' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-30' },
  { t: 'p', h: LAYOUT.paraHeight },
  { t: 'h', id: 'h-31' },
  { t: 'p', h: 64 },
  { t: 'h', id: 'h-32' },
]);

const TITLE_BY_ID = new Map(HEADINGS.map((h) => [h.id, h.title]));
export function titleOf(id) {
  return TITLE_BY_ID.get(id) || id;
}
export function orderOf(id) {
  return HEADINGS[HEADING_IDS.indexOf(id)]?.order ?? -1;
}

function itemHeight(item) {
  if (item.t === 'h') return LAYOUT.headingHeight;
  if (item.t === 'tie') return LAYOUT.tieRowHeight;
  return item.h || LAYOUT.paraHeight; // p / collapse
}

/**
 * 确定性布局预言：按与 CSS 完全相同的盒模型规则，计算每个标题在
 * #doc-content 内容坐标系中的顶部 Y（与 scroller.scrollTop 同坐标系）。
 *
 * @param {'expanded'|'collapsed'} state
 * @returns {{state:string, tops:Object<string,number>, totalH:number, maxScroll:number, entries:Array<{id:string,order:number,top:number}>}}
 */
export function computeLayout(state = 'expanded') {
  const collapsed = state === 'collapsed';
  // 折叠主体在 collapsed 时 display:none，不再是 flex 子项，也不产生 gap。
  const visible = FLOW.filter((it) => !(it.t === 'collapse' && collapsed));

  const tops = {};
  let cursor = LAYOUT.paddingTop;
  visible.forEach((item, i) => {
    if (i > 0) cursor += LAYOUT.gap; // flex column gap
    const top = cursor;
    if (item.t === 'h') {
      tops[item.id] = top;
    } else if (item.t === 'tie') {
      item.ids.forEach((id) => {
        tops[id] = top; // 同一 flex 行、align-items:flex-start、等高 → 顶部完全相同
      });
    }
    cursor += itemHeight(item);
  });

  const sumHeights = visible.reduce((acc, it) => acc + itemHeight(it), 0);
  const totalH =
    LAYOUT.paddingTop + sumHeights + LAYOUT.gap * Math.max(0, visible.length - 1) + LAYOUT.paddingBottom;
  const maxScroll = Math.max(0, totalH - LAYOUT.scrollViewHeight);

  const entries = HEADING_IDS.map((id, order) => ({ id, order, top: tops[id] }));
  return { state, tops, totalH, maxScroll, entries };
}

// ---------------------------------------------------------------------------
// 索引尺核心算法
// ---------------------------------------------------------------------------

/**
 * 由几何快照构建有序索引。排序键 (top 升序, 文档 order 升序)。
 * 同高标题在数组中按文档顺序相邻排列。
 */
export function buildIndex(entries) {
  const sorted = entries
    .map((e) => ({ id: e.id, order: e.order, top: e.top }))
    .sort((a, b) => (a.top === b.top ? a.order - b.order : a.top - b.top));
  return { entries: sorted };
}

/**
 * 索引尺回答：当前滚动位置 y（内容坐标系）之前（含恰好落在 y）最近的标题。
 * 二分求最后一个 top <= y 的条目；同高时排序后位于末尾的即文档序最后者，
 * 因此“同高以文档中最后一个为准”由上界二分自然保证。
 * y 早于第一个标题时返回 null（严格语义：尚未到达任何标题）。
 */
export function resolveIndex(index, y) {
  const arr = index.entries;
  let lo = 0;
  let hi = arr.length; // 右开区间
  while (lo < hi) {
    const mid = (lo + 1) >> 1;
    if (arr[mid].top <= y) lo = mid + 1;
    else hi = mid;
  }
  return lo === 0 ? null : arr[lo - 1];
}

/**
 * 独立的线性参考实现（朴素语义 / 测试预言）：枚举全部标题，
 * 取 top <= y 中 top 最大者；top 相同取 order 最大（文档最后）。
 */
export function bruteResolve(entries, y) {
  let best = null;
  for (const e of entries) {
    if (e.top <= y) {
      if (
        best === null ||
        e.top > best.top ||
        (e.top === best.top && e.order > best.order)
      ) {
        best = e;
      }
    }
  }
  return best;
}

/** 生成 count 个确定性采样 Y：从首个标题顶部均匀铺到可滚动下限，保证跨过折叠区。 */
export function generateQueryYs(layout, count, viewH = LAYOUT.scrollViewHeight) {
  const firstTop = layout.tops[HEADING_IDS[0]];
  const maxY = Math.max(firstTop, layout.totalH - viewH);
  const ys = [];
  for (let k = 0; k < count; k += 1) {
    const y = count === 1 ? firstTop : Math.round(firstTop + ((maxY - firstTop) * k) / (count - 1));
    ys.push(y);
  }
  return ys;
}

/** 用线性参考实现计算一批 y 的期望标题 id。 */
export function expectedIdsForYs(layout, ys) {
  return ys.map((y) => {
    const hit = bruteResolve(layout.entries, y);
    return hit ? hit.id : null;
  });
}

// ---------------------------------------------------------------------------
// 几何读取台账与带缓存的索引尺
// ---------------------------------------------------------------------------

/** 几何读取计数：标题级读取按 id 累计（用于“每标题两状态合计至多两次”）。 */
export function createLedger() {
  return {
    headingReads: 0,
    containerReads: 0,
    perId: new Map(),
    recordHeading(id) {
      this.headingReads += 1;
      this.perId.set(id, (this.perId.get(id) || 0) + 1);
    },
    recordContainer() {
      this.containerReads += 1;
    },
    readsOf(id) {
      return this.perId.get(id) || 0;
    },
    maxPerHeading() {
      let m = 0;
      for (const v of this.perId.values()) if (v > m) m = v;
      return m;
    },
    snapshot() {
      return {
        headingReads: this.headingReads,
        containerReads: this.containerReads,
        maxPerHeading: this.maxPerHeading(),
        perId: Object.fromEntries([...this.perId.entries()].sort((a, b) => a[0].localeCompare(b[0]))),
      };
    },
  };
}

/**
 * 带快照缓存的索引尺：
 *  - measure(state, source)：每个标题几何位置只读一次，构建该状态的有序索引；
 *  - resolve(state, y)：纯二分，不再发生任何几何读取。
 */
export class IndexRuler {
  constructor(ledger) {
    this.ledger = ledger || createLedger();
    this.indexes = new Map();
    this.resolveCalls = 0;
  }

  measure(state, source, ids = HEADING_IDS) {
    const tops = source.measureAll(state, ids);
    const entries = ids.map((id, order) => ({ id, order, top: tops.get(id) }));
    const index = buildIndex(entries);
    this.indexes.set(state, index);
    return index;
  }

  resolve(state, y) {
    this.resolveCalls += 1;
    return resolveIndex(this.indexes.get(state), y);
  }

  answerId(state, y) {
    const hit = this.resolve(state, y);
    return hit ? hit.id : null;
  }
}

/**
 * Node / 测试用假几何源：几何位置来自确定性布局预言，
 * 每次 read/measure 同样经过台账计数，与真实 DOM 源语义一致。
 */
export class FakeGeometrySource {
  constructor(layouts, ledger) {
    this.layouts = layouts; // { expanded: computeLayout('expanded'), collapsed: ... }
    this.ledger = ledger || createLedger();
  }

  measureOrigin() {
    this.ledger.recordContainer();
  }

  measureAll(state, ids = HEADING_IDS) {
    this.measureOrigin();
    const layout = this.layouts[state];
    const tops = new Map();
    for (const id of ids) {
      this.ledger.recordHeading(id);
      tops.set(id, layout.tops[id]);
    }
    return tops;
  }

  readOne(state, id) {
    this.ledger.recordHeading(id);
    return this.layouts[state].tops[id];
  }
}

/**
 * 朴素基线（题面中的失败实现）：每次定位都枚举全部标题并逐个读取几何，
 * 用线性比较得到答案。返回每个 y 的答案 id；读取全部计入同一台账。
 */
export function naiveLocateAll(source, state, ys, ids = HEADING_IDS) {
  return ys.map((y) => {
    source.measureOrigin(state); // 每次定位重新取容器原点（真实朴素写法）
    const entries = ids.map((id, order) => ({ id, order, top: source.readOne(state, id) }));
    const hit = bruteResolve(entries, y);
    return hit ? hit.id : null;
  });
}

/** 预算裁决的纯计算部分，便于 Node 与浏览器共用。 */
export function evaluateBudget(ledger) {
  const snap = ledger.snapshot();
  return {
    budget: BUDGET_GEOMETRY_READS,
    headingReads: snap.headingReads,
    containerReads: snap.containerReads,
    totalGeometryReads: snap.headingReads + snap.containerReads,
    maxPerHeading: snap.maxPerHeading,
    perId: snap.perId,
    withinBudget: snap.headingReads <= BUDGET_GEOMETRY_READS,
    perHeadingAtMostTwo: snap.maxPerHeading <= 2,
  };
}
