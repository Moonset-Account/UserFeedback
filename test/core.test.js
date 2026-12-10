/**
 * 核心检索逻辑测试（纯 Node，无浏览器/网络）。
 * 运行：node --test test/core.test.js  或  npm test
 * 覆盖：公开样例锚点、目录分页不变量、12 个正常/边界场景契约、
 *       全部 45 张卡号的逐卡窗口规则、索引在首个命中页停止、缩略图 4096 字节。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  CATALOG,
  PAGE_SIZE,
  PAGE_COUNT,
  THUMB_BYTES,
  FIRST_CARD_NO,
  CARD_COUNT,
  LAST_PAGE_SIZE,
  SCENARIOS,
  pageEntries,
  retrieve,
  matchesEntry,
  buildThumbSvg,
  getScenario,
} from '../public/js/core.js';

/** 用内置目录伪造索引页 HTTP 读取，并记录实际请求的页号。 */
function makeIndexReader() {
  const requestedPages = [];
  const fetchIndexPage = async (page) => {
    requestedPages.push(page);
    return { page, pageSize: PAGE_SIZE, pageCount: PAGE_COUNT, entries: pageEntries(page) };
  };
  return { fetchIndexPage, requestedPages };
}

test('目录骨架：45 张、卡号 13..57 唯一、每页 7 张、末页 3 张、共 7 页', () => {
  assert.equal(CATALOG.length, CARD_COUNT);
  assert.equal(CATALOG.length, 45);
  const nos = CATALOG.map((c) => c.cardNo);
  assert.deepEqual(nos, Array.from({ length: 45 }, (_, i) => FIRST_CARD_NO + i));
  assert.equal(new Set(nos).size, 45);
  assert.equal(PAGE_SIZE, 7);
  assert.equal(PAGE_COUNT, 7);
  assert.equal(LAST_PAGE_SIZE, 3);

  for (let p = 0; p < PAGE_COUNT; p += 1) {
    const entries = pageEntries(p);
    const expectedLen = p === PAGE_COUNT - 1 ? LAST_PAGE_SIZE : PAGE_SIZE;
    assert.equal(entries.length, expectedLen, `第 ${p} 页条数`);
    entries.forEach((e, i) => {
      assert.equal(e.page, p);
      assert.equal(e.slot, i);
      assert.equal(e.ordinal, i + 1);
    });
  }
  // 公开样例锚点：0 基第 3 页 = 卡号 34..40；页内 1 基 2 号 = 35，后继 = 36。
  const page3 = pageEntries(3);
  assert.deepEqual(page3.map((e) => e.cardNo), [34, 35, 36, 37, 38, 39, 40]);
  assert.equal(page3[1].cardNo, 35);
  assert.equal(page3[1].ordinal, 2);
  assert.equal(page3[2].cardNo, 36);
});

test('公开样例场景：q=35 → 0基第3页页内2号命中，窗口 [35,36]，只读 4 个索引页', async () => {
  const sc = getScenario('sample');
  assert.ok(sc);
  const { fetchIndexPage, requestedPages } = makeIndexReader();
  const result = await retrieve({ query: sc.query, fetchIndexPage });

  assert.equal(result.status, 'hit');
  assert.equal(result.hitPage, 3);
  assert.equal(result.hitSlot, 1);
  assert.equal(result.hitOrdinal, 2);
  assert.equal(result.hitCardNo, 35);
  assert.deepEqual(result.visibleCardNos, [35, 36]);
  assert.equal(result.visibleCount, 2);
  assert.deepEqual(requestedPages, [0, 1, 2, 3]);
  assert.equal(result.indexPagesRequested, 4);
  // 索引绝不能越过首个命中页。
  assert.ok(!requestedPages.includes(4));
  assert.equal(requestedPages.at(-1), result.hitPage);
});

test('场景矩阵：12 个正常/边界场景的规划结果全部符合契约', async () => {
  assert.equal(SCENARIOS.length, 12);
  for (const sc of SCENARIOS) {
    const { fetchIndexPage, requestedPages } = makeIndexReader();
    const result = await retrieve({ query: sc.query, fetchIndexPage });
    const exp = sc.expect;

    assert.equal(result.status, exp.status, `[${sc.id}] status`);
    assert.deepEqual(result.visibleCardNos, exp.cardNos, `[${sc.id}] 窗口卡号`);
    assert.equal(result.visibleCount, exp.thumbResponses, `[${sc.id}] 可见张数=契约缩略图数`);
    assert.equal(result.indexPagesRequested, exp.indexPages, `[${sc.id}] 索引页数`);
    assert.deepEqual(requestedPages, Array.from({ length: exp.indexPages }, (_, i) => i), `[${sc.id}] 页号序列`);

    if (exp.status === 'hit') {
      assert.equal(result.hitPage, exp.hitPage, `[${sc.id}] hitPage`);
      assert.equal(result.hitSlot, exp.hitSlot, `[${sc.id}] hitSlot`);
      assert.equal(result.hitOrdinal, exp.hitOrdinal, `[${sc.id}] hitOrdinal`);
      // 窗口规则：长度 1 当且仅当命中位于所在页末槽；否则长度 2 且后继同页。
      const pageLen = pageEntries(result.hitPage).length;
      const atPageEnd = result.hitSlot + 1 >= pageLen;
      if (atPageEnd) {
        assert.equal(result.window.length, 1, `[${sc.id}] 页末仅一张`);
        assert.equal(result.window[0].cardNo, result.hitCardNo);
      } else {
        assert.equal(result.window.length, 2, `[${sc.id}] 非页末两张`);
        assert.equal(result.window[1].page, result.hitPage, `[${sc.id}] 后继必须同页`);
        assert.equal(result.window[1].slot, result.hitSlot + 1);
      }
      // 命中页之后绝不发起索引读取。
      assert.ok(Math.max(...requestedPages) <= result.hitPage);
    } else {
      assert.equal(result.window.length, 0);
      assert.equal(requestedPages.length, PAGE_COUNT);
    }
  }
});

test('穷尽规则：对 45 张卡号逐个检索，窗口与停页位置均正确', async () => {
  for (const card of CATALOG) {
    const { fetchIndexPage, requestedPages } = makeIndexReader();
    const result = await retrieve({ query: String(card.cardNo), fetchIndexPage });
    assert.equal(result.status, 'hit', `卡号 ${card.cardNo} 应命中`);
    assert.equal(result.hitCardNo, card.cardNo);
    assert.equal(result.hitPage, card.page);
    assert.equal(result.hitSlot, card.slot);
    assert.deepEqual(requestedPages, Array.from({ length: card.page + 1 }, (_, i) => i));

    const page = pageEntries(card.page);
    const expectedWindow = page.slice(card.slot, card.slot + 2).map((e) => e.cardNo);
    assert.deepEqual(result.visibleCardNos, expectedWindow, `卡号 ${card.cardNo} 的窗口`);
  }
});

test('匹配输入：卡号补零、色号、中文色名、色值均可命中且指向同一卡片', async () => {
  const cases = [
    ['35', 35],
    ['035', 35],
    ['SC-035', 35],
    ['sc-035', 35],
    ['丹砂', 35],
    ['#E34234', 35],
    ['e34234', 35],
    ['竹青', 43],
    ['  57  ', 57],
  ];
  for (const [q, expectedNo] of cases) {
    assert.ok(matchesEntry(CATALOG.find((c) => c.cardNo === expectedNo), q), `匹配 ${q}`);
    const { fetchIndexPage } = makeIndexReader();
    const result = await retrieve({ query: q, fetchIndexPage });
    assert.equal(result.status, 'hit', `检索 ${q}`);
    assert.equal(result.hitCardNo, expectedNo, `检索 ${q} 应命中 ${expectedNo}`);
  }
  assert.equal(matchesEntry(CATALOG[0], ''), false);
  assert.equal(matchesEntry(CATALOG[0], '不存在的颜色'), false);
});

test('无命中：任意不匹配输入都读完全部 7 页并返回 empty，窗口为空', async () => {
  for (const q of ['999', 'ZZZ', '不存在的色票', 'SC-999']) {
    const { fetchIndexPage, requestedPages } = makeIndexReader();
    const result = await retrieve({ query: q, fetchIndexPage });
    assert.equal(result.status, 'empty', q);
    assert.deepEqual(requestedPages, [0, 1, 2, 3, 4, 5, 6]);
    assert.equal(result.indexPagesRequested, PAGE_COUNT);
    assert.deepEqual(result.visibleCardNos, []);
  }
});

test('中止信号：AbortController 中止后检索抛出 AbortError', async () => {
  const ac = new AbortController();
  const fetchIndexPage = async () => {
    ac.abort();
    return { pageCount: PAGE_COUNT, entries: pageEntries(0) };
  };
  await assert.rejects(
    retrieve({ query: '35', fetchIndexPage, signal: ac.signal }),
    /AbortError|中止/,
  );
});

test('缩略图构造：45 张 SVG 均严格 4096 字节、结构合法且含卡号', () => {
  for (const entry of CATALOG) {
    const svg = buildThumbSvg(entry, THUMB_BYTES);
    const bytes = new TextEncoder().encode(svg);
    assert.equal(bytes.length, THUMB_BYTES, `card-${entry.cardNo} 字节数`);
    assert.ok(svg.startsWith('<svg xmlns="http://www.w3.org/2000/svg"'), `card-${entry.cardNo} 根元素`);
    assert.ok(svg.trimEnd().endsWith('</svg>'), `card-${entry.cardNo} 闭合`);
    assert.ok(svg.includes(`>${String(entry.cardNo).padStart(2, '0')}</text>`), `card-${entry.cardNo} 卡号文本`);
    // 填充只发生在一个 XML 注释内，且注释中只有空格，保证 XML 可解析。
    const commentMatch = svg.match(/<!--( *)-->/);
    assert.ok(commentMatch, `card-${entry.cardNo} 填充注释存在`);
    assert.ok(svg.includes(entry.hex), `card-${entry.cardNo} 色值`);
  }
  assert.equal(THUMB_BYTES, 4096);
});
