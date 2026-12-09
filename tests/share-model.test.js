/**
 * share-model.test.js — 纯逻辑层的正常用例与边界条件测试（node:test，零依赖）。
 * 运行：npm test 或 node --test tests/share-model.test.js
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  CANONICAL_SLOT_ORDERS,
  DEFAULT_FALLBACK_TITLE,
  SLOT_KINDS,
  buildPublicCopy,
  collectPrivateStrings,
  findDraftLeaks,
  findForbiddenKeys,
  hasDistributedTitle,
  makeSyntheticCards,
  normalizeSlotOrder,
  projectPublicCard,
  renderPublicJSON,
  renderPublicText,
  swapSlotOrder,
} from '../src/share-model.js';
import { legacyExportJSON, legacyExportText } from './helpers/legacy-export.js';

test('合成样例：默认生成 32 张卡片，每张都有唯一内部草稿与哨兵', () => {
  const cards = makeSyntheticCards(32);
  assert.equal(cards.length, 32);
  assert.deepEqual(cards.map((c) => c.id), Array.from({ length: 32 }, (_, i) => `share-card-${String(i + 1).padStart(2, '0')}`));
  for (const card of cards) {
    assert.match(card.draft, /DRAFT_SECRET_\d{2}/);
    assert.ok(card.namedSlot.content.includes('具名插槽内容'));
    assert.ok(card.defaultSlot.content.includes('无名插槽内容'));
  }
  // 目标卡片 share-card-01 初始省略标题（null）。
  assert.equal(cards[0].id, 'share-card-01');
  assert.equal(cards[0].title, null);
});

test('回归基线：旧的整体序列化导出确实会找回全部 32 份内部草稿（证明断言有效）', () => {
  const cards = makeSyntheticCards(32);
  const legacyJson = legacyExportJSON(cards);
  const legacyText = legacyExportText(cards);
  const legacyLeaksJson = findDraftLeaks(legacyJson, cards);
  const legacyLeaksText = findDraftLeaks(legacyText, cards);
  // 每张卡片至少命中 draft 全文 + 哨兵 + internalNote，这里只要求 32 个卡片都被命中。
  assert.equal(new Set(legacyLeaksJson.map((l) => l.cardId)).size, 32);
  assert.equal(new Set(legacyLeaksText.map((l) => l.cardId)).size, 32);
  assert.ok(legacyJson.includes('DRAFT_SECRET_01'));
  assert.ok(legacyText.includes('INTERNAL_NOTE_32'));
});

test('公开投影：只保留白名单字段，不含任何内部键或草稿字符串', () => {
  const cards = makeSyntheticCards(32);
  for (const card of cards) {
    const pub = projectPublicCard(card);
    assert.deepEqual(Object.keys(pub).sort(), ['id', 'slots', 'title', 'titleSource'].sort());
    assert.equal(findForbiddenKeys(pub).length, 0);
    const json = JSON.stringify(pub);
    for (const secret of collectPrivateStrings(card)) {
      assert.ok(!json.includes(secret), `卡片 ${card.id} 的私有内容泄漏到投影 JSON`);
    }
  }
});

test('标题规则：有分发标题时使用分发值并标记 distributed', () => {
  const card = makeSyntheticCards(1)[0];
  card.title = '  分发的标题文本  ';
  const pub = projectPublicCard(card);
  assert.equal(pub.title, '分发的标题文本'); // trim
  assert.equal(pub.titleSource, 'distributed');
  assert.equal(hasDistributedTitle('x'), true);
});

test('标题边界：null / 空串 / 纯空白 / 非字符串 都回退后备文案并标记 fallback', () => {
  const base = makeSyntheticCards(1)[0];
  for (const omitted of [null, undefined, '', '   ', '\t\n', 123, {}]) {
    const card = { ...base, title: omitted };
    const pub = projectPublicCard(card);
    assert.equal(pub.title, DEFAULT_FALLBACK_TITLE, `omitted=${JSON.stringify(omitted)}`);
    assert.equal(pub.titleSource, 'fallback');
  }
});

test('标题边界：后备文案缺失时使用内置默认后备文案', () => {
  const card = { id: 'x', title: null, fallbackTitle: '', namedSlot: {}, defaultSlot: {} };
  const pub = projectPublicCard(card);
  assert.equal(pub.title, DEFAULT_FALLBACK_TITLE);
  assert.equal(pub.titleSource, 'fallback');
});

test('插槽顺序：默认按 具名→无名 写入，且文本中标记位置一致', () => {
  const cards = makeSyntheticCards(1);
  const text = renderPublicText(cards, CANONICAL_SLOT_ORDERS.NAMED_FIRST);
  const namedPos = text.indexOf('〔具名插槽 #meta｜');
  const defPos = text.indexOf('〔无名插槽（默认插槽）｜');
  assert.ok(namedPos >= 0 && defPos >= 0);
  assert.ok(namedPos < defPos, '默认顺序应为具名插槽在前');

  const copy = buildPublicCopy(cards, CANONICAL_SLOT_ORDERS.NAMED_FIRST);
  assert.deepEqual(copy.cards[0].slots.map((s) => s.kind), ['named', 'default']);
});

test('插槽顺序交换：export 严格按 无名→具名 的画面顺序输出', () => {
  const cards = makeSyntheticCards(32);
  const swapped = swapSlotOrder(CANONICAL_SLOT_ORDERS.NAMED_FIRST);
  assert.deepEqual(swapped, ['default', 'named']);

  const text = renderPublicText(cards, swapped);
  const block = text.match(/\[1\/32\] share-card-01[\s\S]*?(?=\n-{10,})/)[0];
  const defPos = block.indexOf('〔无名插槽（默认插槽）｜');
  const namedPos = block.indexOf('〔具名插槽 #meta｜');
  assert.ok(defPos < namedPos, '交换后无名插槽应在具名插槽之前');

  const json = renderPublicJSON(cards, swapped);
  const parsed = JSON.parse(json);
  assert.deepEqual(parsed.slotOrder, ['default', 'named']);
  for (const pub of parsed.cards) {
    assert.deepEqual(pub.slots.map((s) => s.kind), ['default', 'named']);
  }
});

test('顺序规范化：非法/缺项/重复顺序回退默认，不抛异常', () => {
  assert.deepEqual(normalizeSlotOrder(null), ['named', 'default']);
  assert.deepEqual(normalizeSlotOrder(['named']), ['named', 'default']);
  assert.deepEqual(normalizeSlotOrder(['named', 'named']), ['named', 'default']);
  assert.deepEqual(normalizeSlotOrder(['x', 'y']), ['named', 'default']);
  assert.deepEqual(normalizeSlotOrder(['default', 'named']), ['default', 'named']);
});

test('缺字段边界：插槽对象缺失时投影为空内容而不报错', () => {
  const card = { id: 'broken', title: null, fallbackTitle: 'F', namedSlot: null, defaultSlot: undefined };
  const pub = projectPublicCard(card);
  assert.equal(pub.slots[0].content, '');
  assert.equal(pub.slots[1].content, '');
  assert.equal(pub.title, 'F');
  const text = renderPublicText([card]);
  assert.ok(text.includes('[1/1] broken'));
});

test('空集合边界：0 个组件时导出结构与文本确定', () => {
  const json = renderPublicJSON([]);
  const parsed = JSON.parse(json);
  assert.equal(parsed.count, 0);
  assert.deepEqual(parsed.cards, []);
  const text = renderPublicText([]);
  assert.ok(text.includes('组件数量：0'));
  assert.ok(text.includes('（当前没有组件）'));
  assert.deepEqual(findDraftLeaks(text, []), []);
});

test('防御性：插槽/标题中的 HTML 与脚本片段被原样保留为数据，投影不解释执行', () => {
  const payload = '<img src=x onerror="window.__x=1"><script>alert(1)</script>';
  const card = makeSyntheticCards(1)[0];
  card.title = payload;
  card.namedSlot.content = payload;
  const json = renderPublicJSON([card]);
  const text = renderPublicText([card]);
  // 数据完整保留（JSON 中引号会被转义，因此按解析后的值断言），不做静默改写。
  const parsed = JSON.parse(json);
  assert.equal(parsed.cards[0].title, payload);
  assert.equal(parsed.cards[0].slots[0].content, payload);
  assert.ok(text.includes('<script>alert(1)</script>'));
  assert.ok(text.includes('onerror="window.__x=1"'));
  assert.equal(findDraftLeaks(json, [card]).length, 0);
});

test('全量 32 张公开副本：文本与 JSON 对所有草稿哨兵零命中', () => {
  const cards = makeSyntheticCards(32);
  for (const order of [CANONICAL_SLOT_ORDERS.NAMED_FIRST, CANONICAL_SLOT_ORDERS.DEFAULT_FIRST]) {
    const text = renderPublicText(cards, order);
    const json = renderPublicJSON(cards, order);
    assert.deepEqual(findDraftLeaks(text, cards), []);
    assert.deepEqual(findDraftLeaks(json, cards), []);
    assert.ok(!text.includes('内部草稿'));
    assert.ok(!json.includes('draft'));
  }
});

test('全量 45 张公开副本：编号连续且零草稿泄漏（第二阶段规模）', () => {
  const cards = makeSyntheticCards(45);
  assert.equal(cards.length, 45);
  assert.equal(cards[32].id, 'share-card-33');
  assert.equal(cards[44].id, 'share-card-45');
  const json = renderPublicJSON(cards, CANONICAL_SLOT_ORDERS.DEFAULT_FIRST);
  const parsed = JSON.parse(json);
  assert.equal(parsed.count, 45);
  assert.deepEqual(findDraftLeaks(json, cards), []);
  // 每张公开卡片都恰好含两个插槽，顺序与全局一致。
  for (const pub of parsed.cards) {
    assert.equal(pub.slots.length, 2);
    assert.deepEqual(pub.slots.map((s) => s.kind), [SLOT_KINDS.DEFAULT, SLOT_KINDS.NAMED]);
  }
});

test('findDraftLeaks 能定位真实命中（扫描器自身有效性）', () => {
  const cards = makeSyntheticCards(1);
  const evilOutput = `前缀 ${cards[0].draft} 后缀`;
  const leaks = findDraftLeaks(evilOutput, cards);
  assert.equal(leaks.length > 0, true);
  assert.equal(leaks[0].cardId, 'share-card-01');
  assert.match(leaks[0].marker, /DRAFT_SECRET_01|INTERNAL_NOTE_01/);
});
