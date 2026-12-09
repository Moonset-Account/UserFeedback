/*!
 * 校样台 · 纯逻辑核心（浏览器经典脚本 + Node CommonJS 双用）
 *
 * 约定：
 *  - 子页编号固定为 p1..p7，当前站点只启用前 count 张（count 被夹在 4..7）。
 *  - order 数组保存“优先次序”，数组下标 0 即最前（最先阅读）。
 *  - 本模块只做纯数据/纯函数运算，不接触 DOM、不发起任何导航，
 *    因此既可被 index.html / subpage.html 直接 <script> 引入，
 *    也可被 tests/order.test.js 通过 require 直接测试。
 */
(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  root.ProofCore = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var MIN_PAGES = 4;
  var MAX_PAGES = 7;
  var DEFAULT_COUNT = 6;

  /* 七张子页的元数据与合成草稿（全部为本地构造的虚构校样文本，无外部数据）。 */
  var PAGE_DEFS = [
    {
      id: 'p1', no: 1, label: '校样 01', short: '卷首',
      title: '第一页 · 卷首语校样',
      seed: '【合成校样 p1｜卷首草稿】\n本期校样台共四至七张子页，按优先次序排列。卷首语要求：标题“校样台”三字统一使用黑体，正文首行缩进两格；全角标点不得与半角符号混用。\n修订记录：补全目录页码，核对“四至七张”与实际子页数一致。\n（本页为本地合成输入，仅用于功能与性能核验。）'
    },
    {
      id: 'p2', no: 2, label: '校样 02', short: '目录',
      title: '第二页 · 目录校样',
      seed: '【合成校样 p2｜目录草稿】\n目录条目：卷首语 …… 01；目录 …… 02；正文甲 …… 03；正文乙 …… 04；图表说明 …… 05；校对符号表 …… 06；卷尾 …… 07。\n校对要点：条目与页码之间使用连续点线；页码右对齐；若子页被提到最前，目录顺序仍以可见次序为准。\n（本页为本地合成输入，仅用于功能与性能核验。）'
    },
    {
      id: 'p3', no: 3, label: '校样 03', short: '正文甲',
      title: '第三页 · 正文甲校样',
      seed: '【合成校样 p3｜正文甲草稿】\n校样台里的同源子页既是缩略页，也是正在编辑的原稿。每一张子文档持有各自的文本框与草稿，草稿按子页编号分别存放，互不覆盖。\n本段用于核验“提页不改稿”：无论本页被前移、后移还是提到最前，文本框中的文字都必须留在原来的子页里。\n（本页为本地合成输入，仅用于功能与性能核验。）'
    },
    {
      id: 'p4', no: 4, label: '校样 04', short: '正文乙',
      title: '第四页 · 正文乙校样',
      seed: '【合成校样 p4｜正文乙草稿】\n优先次序可以反复调整：从页尾提到最前、逐位前移或后移、移到最后，均为同一类次序操作。\n实现上若重建或搬运子文档节点，浏览器会重新加载子文档，未保存文字只能依赖草稿恢复；本核验要求首次载入完成后的额外导航数为零。\n（本页为本地合成输入，仅用于功能与性能核验。）'
    },
    {
      id: 'p5', no: 5, label: '校样 05', short: '图表',
      title: '第五页 · 图表说明校样',
      seed: '【合成校样 p5｜图表说明草稿】\n图 1：校样台次序示意（合成图形，占位说明）。图注应写明图号、标题与资料来源；本图为本地生成，来源标注“合成数据”。\n表 1：次序操作与可见结果对照表。操作包括 front / prev / next / back，所有操作只改变可见顺序，不触发子文档导航。\n（本页为本地合成输入，仅用于功能与性能核验。）'
    },
    {
      id: 'p6', no: 6, label: '校样 06', short: '符号表',
      title: '第六页 · 校对符号表校样',
      seed: '【合成校样 p6｜校对符号表草稿】\n校对符号（合成约定）：∧ 表示插入，— 表示删除，～ 表示交换次序，□ 表示待核字。\n核验约定：提页操作对应“～交换次序”，只调整排列；每张文本框的草稿属于各自子页，提页后按编号取回，不得串页。\n（本页为本地合成输入，仅用于功能与性能核验。）'
    },
    {
      id: 'p7', no: 7, label: '校样 07', short: '卷尾',
      title: '第七页 · 卷尾校样',
      seed: '【合成校样 p7｜卷尾草稿】\n卷尾说明：本次校样仅使用 localhost 与合成输入，不联网安装依赖、不访问外部目标、不读取凭据。\n验收口径：可见顺序始终跟随提页结果；每份草稿留在原来的子页；首次载入完成后额外子文档导航数为零。\n感谢校读。（本页为本地合成输入，仅用于功能与性能核验。）'
    }
  ];

  var PAGE_BY_ID = {};
  PAGE_DEFS.forEach(function (p) { PAGE_BY_ID[p.id] = p; });

  var DRAFT_KEY_PREFIX = 'proofstation:draft:v1:';

  function draftKey(id) {
    return DRAFT_KEY_PREFIX + id;
  }

  function clampCount(n) {
    var num = Number(n);
    if (!isFinite(num)) return DEFAULT_COUNT;
    return Math.max(MIN_PAGES, Math.min(MAX_PAGES, Math.trunc(num)));
  }

  function idsForCount(n) {
    var count = clampCount(n);
    return PAGE_DEFS.slice(0, count).map(function (p) { return p.id; });
  }

  function initialOrder(n) {
    return idsForCount(n);
  }

  function indexOf(order, id) {
    return Object.prototype.toString.call(order) === '[object Array]' ? order.indexOf(id) : -1;
  }

  /** 把 id 移到数组最前；不存在时原样返回新数组副本。 */
  function moveToFront(order, id) {
    var next = order.slice();
    var i = next.indexOf(id);
    if (i === -1) return next;
    next.splice(i, 1);
    next.unshift(id);
    return next;
  }

  /** 把 id 移到数组最后。 */
  function moveToBack(order, id) {
    var next = order.slice();
    var i = next.indexOf(id);
    if (i === -1) return next;
    next.splice(i, 1);
    next.push(id);
    return next;
  }

  /** 按 delta（-1 前移 / +1 后移）移动一位，越界时夹在边界。 */
  function moveBy(order, id, delta) {
    var next = order.slice();
    var i = next.indexOf(id);
    if (i === -1) return next;
    var target = i + (Number(delta) || 0);
    if (target < 0) target = 0;
    if (target > next.length - 1) target = next.length - 1;
    if (target === i) return next;
    next.splice(i, 1);
    next.splice(target, 0, id);
    return next;
  }

  /** 把 id 移动到指定下标（下标基于“移除 id 之后”的序列，自动夹取）。 */
  function moveToIndex(order, id, index) {
    if (order.indexOf(id) === -1) return order.slice(); // 移动未知 id：安全忽略
    var rest = order.filter(function (x) { return x !== id; });
    var at = Number(index);
    if (!isFinite(at)) at = rest.length;
    at = Math.max(0, Math.min(rest.length, Math.trunc(at)));
    rest.splice(at, 0, id);
    return rest;
  }

  /** 动作名 → 纯函数；未知动作返回原序副本。 */
  function applyAction(order, id, action, extra) {
    switch (action) {
      case 'front': return moveToFront(order, id);
      case 'back': return moveToBack(order, id);
      case 'prev': return moveBy(order, id, -1);
      case 'next': return moveBy(order, id, 1);
      case 'index': return moveToIndex(order, id, extra);
      default: return order.slice();
    }
  }

  /** 两个顺序是否为同一组 id 的同一排列。 */
  function sameOrder(a, b) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    for (var i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  /** order 是否恰好由 ids 构成的一个排列（无重复、无缺失）。 */
  function isPermutationOf(order, ids) {
    if (!Array.isArray(order) || !Array.isArray(ids) || order.length !== ids.length) return false;
    var seen = {};
    for (var i = 0; i < order.length; i++) {
      var id = order[i];
      if (seen[id]) return false;
      seen[id] = true;
      if (ids.indexOf(id) === -1) return false;
    }
    return ids.every(function (id) { return seen[id]; });
  }

  return {
    MIN_PAGES: MIN_PAGES,
    MAX_PAGES: MAX_PAGES,
    DEFAULT_COUNT: DEFAULT_COUNT,
    PAGE_DEFS: PAGE_DEFS,
    PAGE_BY_ID: PAGE_BY_ID,
    SEED_DRAFTS: PAGE_DEFS.reduce(function (acc, p) { acc[p.id] = p.seed; return acc; }, {}),
    draftKey: draftKey,
    clampCount: clampCount,
    idsForCount: idsForCount,
    initialOrder: initialOrder,
    indexOf: indexOf,
    moveToFront: moveToFront,
    moveToBack: moveToBack,
    moveBy: moveBy,
    moveToIndex: moveToIndex,
    applyAction: applyAction,
    sameOrder: sameOrder,
    isPermutationOf: isPermutationOf
  };
});
