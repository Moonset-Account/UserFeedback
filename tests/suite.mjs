/**
 * 共享验收套件（零依赖、环境无关）。
 *
 * 同一份断言被三处执行：
 *   1. scripts/run-tests.mjs  → Node 命令行（npm test）
 *   2. tests/browser.html      → 真实 Chrome/Safari 浏览器内执行
 *   3. index.html?autotest=1   → 页面真实 DOM + 按钮接线的端到端场景（见 src/app.js）
 *
 * 覆盖：正常路径（32 组件、交替标题、顺序、取代/后备）、
 * 边界条件（空白标题、空正文、缺失字段、HTML 特殊字符）、
 * 交换插槽顺序、数据最小化（草稿正文零泄漏、32 个标记全保留）、
 * 导出确定性与性能预算。所有输入均为 src/data.js 的合成样例或套件内临时夹具。
 */

import { COMPONENTS, COMPONENT_COUNT } from '../src/data.js';
import {
  LAYOUT_ORDERS,
  normalizeLayout,
  escapeHtml,
  renderCardHtml,
  renderGridHtml,
  resolveCard,
  extractSlotSequence,
  extractSlotText,
  findDraftLeaks,
  nowMs,
} from '../src/slot-engine.js';
import { buildExportBundle, buildExportRecord, serializeBundle } from '../src/export.js';

function assert(condition, message) {
  if (!condition) throw new Error(message || '断言失败');
}

function eq(actual, expected, message) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${message || '相等断言失败'}：期望 ${e}，实际 ${a}`);
}

/** 构造一个最小合成组件夹具（用于边界测试，不进入 32 组件数据集）。 */
function makeFixture(overrides = {}) {
  return {
    id: 'fixture-01',
    ordinal: 999,
    category: '边界夹具',
    fallback: {
      title: '夹具合法后备标题',
      defaultBlocks: [{ kind: 'paragraph', text: '夹具合法后备正文' }],
    },
    distributed: { title: '夹具已分发标题', body: [{ kind: 'paragraph', text: '夹具已分发正文' }] },
    internalDraft: { marker: 'DRAFT-MARKER-FIX', ref: 'internal-drafts/fixture', text: '夹具草稿密文', secret: 'FIX-SECRET', privateSentence: 'FIX-PRIVATE' },
    ...overrides,
  };
}

const SUITE = [
  {
    name: '数据规模：恰好 32 个合成组件，id / 草稿标记 / 密令各自唯一',
    run() {
      assert(COMPONENTS.length === COMPONENT_COUNT && COMPONENTS.length === 32, `组件数应为 32，实际 ${COMPONENTS.length}`);
      const ids = new Set(COMPONENTS.map((c) => c.id));
      const markers = new Set(COMPONENTS.map((c) => c.internalDraft.marker));
      const secrets = new Set(COMPONENTS.map((c) => c.internalDraft.secret));
      eq(ids.size, 32, '组件 id 唯一');
      eq(markers.size, 32, '草稿标记唯一');
      eq(secrets.size, 32, '草稿密令唯一');
      COMPONENTS.forEach((c, i) => {
        assert(c.ordinal === i + 1, `ordinal 应为 ${i + 1}，实际 ${c.ordinal}`);
        assert(/^share-\d{2}$/.test(c.id), `id 形态异常：${c.id}`);
        assert(/^DRAFT-MARKER-\d{2}$/.test(c.internalDraft.marker), `marker 形态异常：${c.internalDraft.marker}`);
      });
    },
  },
  {
    name: '交替标题：奇数编号分发标题（16），偶数编号省略标题（16）',
    run() {
      const provided = COMPONENTS.filter((c) => c.distributed.title !== null && String(c.distributed.title).trim() !== '');
      const omitted = COMPONENTS.filter((c) => c.distributed.title === null);
      eq(provided.length, 16, '已分发标题数量');
      eq(omitted.length, 16, '省略标题数量');
      provided.forEach((c) => assert(c.ordinal % 2 === 1, `提供标题的应为奇数编号：${c.id}`));
      omitted.forEach((c) => assert(c.ordinal % 2 === 0, `省略标题的应为偶数编号：${c.id}`));
    },
  },
  {
    name: '正常渲染（模板顺序）：32 张卡片，每张插槽序列都是 title→default',
    run() {
      const html = renderGridHtml(COMPONENTS, 'template');
      const cardCount = (html.match(/data-share-card="/g) || []).length;
      eq(cardCount, 32, '渲染卡片数');
      const cards = html.split('<article class="share-card"').slice(1);
      eq(cards.length, 32, '可切分出 32 张卡片');
      cards.forEach((card, i) => {
        const id = COMPONENTS[i].id;
        assert(card.includes(`data-share-card="${id}"`), `卡片顺序/归属错误：第 ${i + 1} 张应是 ${id}`);
        eq(extractSlotSequence(card), ['title', 'default'], `${id} 插槽出口顺序`);
        const titlePos = card.indexOf('data-slot="title"');
        const defaultPos = card.indexOf('data-slot="default"');
        assert(titlePos !== -1 && defaultPos !== -1 && titlePos < defaultPos, `${id} 标题出口应在无名正文出口之前`);
      });
    },
  },
  {
    name: '具名标题（已分发）：分发内容取代后备文案，后备标题不重复出现',
    run() {
      COMPONENTS.filter((c) => c.distributed.title !== null).forEach((c) => {
        const html = renderCardHtml(c, 'template');
        const titleBlock = extractSlotText(html, 'title');
        assert(titleBlock.includes(c.distributed.title), `${c.id} 标题块应包含已分发标题`);
        assert(!html.includes(c.fallback.title), `${c.id} 已分发标题时不得再写入后备标题`);
        const blockMatch = html.match(/<header[^>]*data-slot="title"[^>]*>/);
        assert(blockMatch && blockMatch[0].includes('data-title-source="distributed"'), `${c.id} 标题来源标记应为 distributed`);
      });
    },
  },
  {
    name: '具名标题（省略）：保留合法后备标题并标记 fallback',
    run() {
      COMPONENTS.filter((c) => c.distributed.title === null).forEach((c) => {
        const html = renderCardHtml(c, 'template');
        const titleBlock = extractSlotText(html, 'title');
        assert(titleBlock.includes(c.fallback.title), `${c.id} 应渲染合法后备标题：${c.fallback.title}`);
        assert(html.includes('合法后备标题'), `${c.id} 应有后备来源徽标`);
        const openTag = html.match(/<header[^>]*data-slot="title"[^>]*>/)[0];
        assert(openTag.includes('data-title-source="fallback"'), `${c.id} 标题来源标记应为 fallback`);
        // 后备标题是公开模板文案，允许出现在输出中（与草稿严格区分）。
        assert(html.includes(c.fallback.title), `${c.id} 后备标题必须在输出文本中可找回`);
      });
    },
  },
  {
    name: '无名插槽：32 张卡片均展示已分发正文，且位于标题出口之后',
    run() {
      COMPONENTS.forEach((c) => {
        const html = renderCardHtml(c, 'template');
        const defaultText = extractSlotText(html, 'default');
        c.distributed.body.forEach((block) => {
          assert(defaultText.includes(block.text), `${c.id} 无名插槽应包含已分发正文段落`);
        });
        const openTag = html.match(/<section[^>]*data-slot="default"[^>]*>/)[0];
        assert(openTag.includes('data-body-source="distributed"'), `${c.id} 正文来源应为 distributed`);
      });
    },
  },
  {
    name: '顺序与分发先后无关：按相反键序构造插槽数据，渲染序列不变',
    run() {
      const a = makeFixture();
      const reversed = {
        internalDraft: a.internalDraft,
        fallback: a.fallback,
        ordinal: a.ordinal,
        category: a.category,
        id: a.id,
        distributed: { body: a.distributed.body, title: a.distributed.title },
      };
      const htmlA = renderCardHtml(a, 'template');
      const htmlReversed = renderCardHtml(reversed, 'template');
      eq(extractSlotSequence(htmlReversed), ['title', 'default'], '反序键数据的出口序列');
      eq(htmlReversed, htmlA, '对象键序/分发先后不得改变渲染结果');
    },
  },
  {
    name: '交换插槽顺序（swapped）：序列变为 default→title，内容与来源全部保持正确',
    run() {
      const grid = renderGridHtml(COMPONENTS, 'swapped');
      const cards = grid.split('<article class="share-card"').slice(1);
      eq(cards.length, 32, '交换后仍为 32 张卡片');
      COMPONENTS.forEach((c, i) => {
        const card = cards[i];
        eq(extractSlotSequence(card), ['default', 'title'], `${c.id} 交换后序列`);
        const defaultPos = card.indexOf('data-slot="default"');
        const titlePos = card.indexOf('data-slot="title"');
        assert(defaultPos !== -1 && titlePos !== -1 && defaultPos < titlePos, `${c.id} 交换后正文出口应在标题出口之前`);
        // 内容不变
        const titleText = extractSlotText(card, 'title');
        const expectedTitle = c.distributed.title ?? c.fallback.title;
        assert(titleText.includes(expectedTitle), `${c.id} 交换后标题内容仍正确`);
        const defaultText = extractSlotText(card, 'default');
        c.distributed.body.forEach((block) => assert(defaultText.includes(block.text), `${c.id} 交换后正文仍完整`));
        // 来源标记不变
        assert(card.includes(`data-title-source="${c.distributed.title === null ? 'fallback' : 'distributed'}"`), `${c.id} 交换后标题来源不变`);
      });
      eq(normalizeLayout('swapped'), LAYOUT_ORDERS.swapped, '布局名解析');
      eq(normalizeLayout(['default', 'title']), ['default', 'title'], '显式数组布局');
      eq(normalizeLayout(null), ['title', 'default'], '缺省布局回退模板顺序');
    },
  },
  {
    name: '隐私（屏幕渲染）：两种布局的预览 HTML 不含草稿正文/密令/私有句，也不含标记/ref',
    run() {
      for (const layout of ['template', 'swapped']) {
        const html = renderGridHtml(COMPONENTS, layout);
        const leaks = findDraftLeaks(html, COMPONENTS, { includeMarkers: true });
        eq(leaks, [], `${layout} 布局屏幕 HTML 的草稿泄漏`);
        // 逐卡再扫一次，定位更精确
        COMPONENTS.forEach((c) => {
          const cardHtml = renderCardHtml(c, layout);
          const cardLeaks = findDraftLeaks(cardHtml, [c], { includeMarkers: true });
          eq(cardLeaks, [], `${c.id}@${layout} 卡片级泄漏`);
        });
      }
    },
  },
  {
    name: '导出：bundle 恰好 32 条，每条都保留唯一草稿标记且标记集合与数据集一致',
    run() {
      const bundle = buildExportBundle(COMPONENTS, 'template');
      eq(bundle.count, 32, '导出条数');
      eq(bundle.components.length, 32, 'components 长度');
      const exportedMarkers = bundle.components.map((r) => r.draftMarker).sort();
      const expectedMarkers = COMPONENTS.map((c) => c.internalDraft.marker).sort();
      eq(exportedMarkers, expectedMarkers, '导出标记集合');
      bundle.components.forEach((record) => {
        assert(/^DRAFT-MARKER-\d{2}$/.test(record.draftMarker), `${record.id} 标记形态`);
        assert(record.dataMinimization.draftContentIncluded === false, `${record.id} 必须声明草稿正文未导出`);
        assert(record.dataMinimization.markerRetained === true, `${record.id} 必须保留标记`);
        assert(record.exportHtmlWithDraftMarker.includes(`draft-marker:${record.draftMarker}`), `${record.id} 归档 HTML 注释应含标记`);
      });
      eq(bundle.draftMarkers.length, 32, 'draftMarkers 索引长度');
    },
  },
  {
    name: '导出最小化：bundle 与每条记录的 JSON 文本均不含任何隐藏草稿正文',
    run() {
      const bundle = buildExportBundle(COMPONENTS, 'template');
      const bundleJson = serializeBundle(bundle);
      const bundleLeaks = findDraftLeaks(bundleJson, COMPONENTS, { includeMarkers: false });
      eq(bundleLeaks, [], 'bundle JSON 草稿正文泄漏');
      COMPONENTS.forEach((c) => {
        const record = buildExportRecord(c, 'template');
        const recordJson = JSON.stringify(record);
        const leaks = findDraftLeaks(recordJson, [c], { includeMarkers: false });
        eq(leaks, [], `${c.id} 导出记录 JSON 草稿泄漏`);
        assert(!recordJson.includes(c.internalDraft.text), `${c.id} 记录不得含草稿全文`);
        assert(!recordJson.includes(c.internalDraft.secret), `${c.id} 记录不得含草稿密令`);
        assert(!recordJson.includes(c.internalDraft.privateSentence), `${c.id} 记录不得含私有句`);
      });
    },
  },
  {
    name: '导出可找回：32 个草稿标记字符串都能在导出 JSON 原文中检索到',
    run() {
      const json = serializeBundle(buildExportBundle(COMPONENTS, 'template'));
      COMPONENTS.forEach((c) => {
        assert(json.includes(c.internalDraft.marker), `导出 bundle 中找不到 ${c.internalDraft.marker}`);
        assert(json.includes(c.internalDraft.ref), `导出 bundle 中找不到 ${c.internalDraft.ref}`);
      });
    },
  },
  {
    name: '交换顺序后导出同样验收：32 标记齐全且草稿正文零泄漏',
    run() {
      const swappedBundle = buildExportBundle(COMPONENTS, 'swapped');
      eq(swappedBundle.count, 32, '交换后导出条数');
      eq(swappedBundle.layout, 'default > title', '交换后导出记录的布局');
      const json = serializeBundle(swappedBundle);
      const leaks = findDraftLeaks(json, COMPONENTS, { includeMarkers: false });
      eq(leaks, [], '交换布局导出的草稿泄漏');
      COMPONENTS.forEach((c) => {
        assert(json.includes(c.internalDraft.marker), `交换后导出缺少 ${c.internalDraft.marker}`);
        const record = swappedBundle.components.find((r) => r.id === c.id);
        eq(record.slotOrder, ['default', 'title'], `${c.id} 导出 slotOrder`);
        assert(record.publicRenderedHtml.includes('data-slot="default"'), `${c.id} 公开 HTML 含正文出口`);
      });
    },
  },
  {
    name: '导出一致性：publicRenderedHtml 与屏幕渲染函数输出完全一致',
    run() {
      COMPONENTS.forEach((c) => {
        const record = buildExportRecord(c, 'template');
        eq(record.publicRenderedHtml, renderCardHtml(c, 'template'), `${c.id} 导出公开 HTML`);
      });
    },
  },
  {
    name: '确定性：同一布局两次导出的 JSON 逐字节一致',
    run() {
      const a = serializeBundle(buildExportBundle(COMPONENTS, 'template'));
      const b = serializeBundle(buildExportBundle(COMPONENTS, 'template'));
      eq(b, a, '导出应确定性输出');
    },
  },
  {
    name: '边界：标题为空字符串或纯空白时回退合法后备标题，不产生空标题',
    run() {
      for (const blank of ['', '   ', '\t\n  ']) {
        const fixture = makeFixture({ distributed: { title: blank, body: [{ kind: 'paragraph', text: '正文仍分发' }] } });
        const html = renderCardHtml(fixture, 'template');
        const titleText = extractSlotText(html, 'title');
        assert(titleText.includes('夹具合法后备标题'), `空白标题（${JSON.stringify(blank)}）应回退后备`);
        assert(!/<h3 class="slot__title">\s*<\/h3>/.test(html), '不得渲染空 h3');
        assert(html.includes('data-title-source="fallback"'), '来源应为 fallback');
      }
      const missingTitle = makeFixture({ distributed: { body: [] } });
      // distributed.title 缺省（undefined）
      const html2 = renderCardHtml(missingTitle, 'template');
      assert(extractSlotText(html2, 'title').includes('夹具合法后备标题'), 'title 字段缺失应回退');
    },
  },
  {
    name: '边界：无名正文为空数组 / 全空白块时回退合法后备正文',
    run() {
      const emptyBody = makeFixture({ distributed: { title: '标题在', body: [] } });
      const html1 = renderCardHtml(emptyBody, 'template');
      assert(extractSlotText(html1, 'default').includes('夹具合法后备正文'), '空正文数组应回退');
      assert(html1.includes('data-body-source="fallback"'), '正文来源应为 fallback');

      const blankBlocks = makeFixture({ distributed: { title: '标题在', body: [{ text: '   ' }, { text: '' }] } });
      const html2 = renderCardHtml(blankBlocks, 'template');
      assert(extractSlotText(html2, 'default').includes('夹具合法后备正文'), '全空白块应回退');

      const missingDistributed = makeFixture({ distributed: undefined });
      const html3 = renderCardHtml(missingDistributed, 'swapped');
      assert(extractSlotText(html3, 'default').includes('夹具合法后备正文'), 'distributed 缺失不应抛错并回退');
      assert(extractSlotText(html3, 'title').includes('夹具合法后备标题'), 'distributed 缺失时标题也回退');
    },
  },
  {
    name: '防御转义：已分发内容中的 HTML 特殊字符被编码，不形成可执行标签',
    run() {
      const hostile = '<script>alert("xss-synthetic")</script> <img src="x" onerror="alert(1)"> & <b>\'q\'</b>';
      const fixture = makeFixture({
        distributed: {
          title: hostile,
          body: [{ kind: 'paragraph', text: `正文特殊字符 ${hostile}` }],
        },
      });
      const html = renderCardHtml(fixture, 'template');
      assert(html.includes(escapeHtml(hostile)), '特殊字符应整体转义');
      assert(!html.includes('<script>alert("xss-synthetic")</script>'), '不得出现原始 script 标签');
      assert(!html.includes('onerror="alert(1)"'), '不得保留原始事件属性');
      assert(html.includes('&lt;script&gt;'), '应出现转义后的 script 文本');
      // 属性上下文：id 来自受控合成值；再直接验证 escapeHtml 自身
      eq(escapeHtml(`a&b<c>"d"'e`), 'a&amp;b&lt;c&gt;&quot;d&quot;&#39;e', 'escapeHtml 五个字符');
    },
  },
  {
    name: '性能：32 张卡片 × 100 轮完整渲染在 1000ms 预算内，单次网格 < 100ms',
    run() {
      const rounds = 100;
      const start = nowMs();
      let sink = '';
      for (let r = 0; r < rounds; r += 1) {
        sink = renderGridHtml(COMPONENTS, r % 2 === 0 ? 'template' : 'swapped');
      }
      const elapsed = nowMs() - start;
      assert(sink.includes('data-share-card="share-32"'), '性能循环末轮应完整渲染');
      assert(elapsed < 1000, `100 轮渲染耗时 ${elapsed.toFixed(1)}ms 超过 1000ms 预算`);

      const oneStart = nowMs();
      renderGridHtml(COMPONENTS, 'template');
      const oneMs = nowMs() - oneStart;
      assert(oneMs < 100, `单次 32 卡渲染 ${oneMs.toFixed(2)}ms 超过 100ms`);
      return { rounds, elapsedMs: Number(elapsed.toFixed(2)), oneMs: Number(oneMs.toFixed(2)) };
    },
  },
];

/**
 * 执行整套验收。
 * @returns {{total:number, passed:number, failed:number, results:Array<{name:string,ok:boolean,message?:string,detail?:any}>}}
 */
export function runSuite() {
  const results = SUITE.map((testCase) => {
    try {
      const detail = testCase.run();
      return { name: testCase.name, ok: true, detail: detail ?? null };
    } catch (error) {
      return { name: testCase.name, ok: false, message: error?.message || String(error) };
    }
  });
  const passed = results.filter((r) => r.ok).length;
  return { total: results.length, passed, failed: results.length - passed, results };
}

export { SUITE };
