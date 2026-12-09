/**
 * scenario.test.js — 题面规定场景的 Node 级端到端逻辑测试。
 *
 * 直接驱动产品代码 ShareStore 的真实动作（toggleTitle / setCount / swapSlotOrder），
 * 并用一个实现了与 share-renderer.js 相同“稳定身份 + 定向更新”契约的记录式渲染器
 * 跟踪卡片根节点引用、位置与移除事件。真实浏览器 DOM 下的同一指标由
 * src/verify.js + headless Chrome（scripts/run-browser-verify.sh）执行。
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import { ShareStore } from '../src/store.js';
import { findDraftLeaks } from '../src/share-model.js';

const TARGET = 'share-card-01';
const N = 32;

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function extractBlock(text, id) {
  const re = new RegExp(`\\[\\d+\\/\\d+\\] ${escapeRegExp(id)}[\\s\\S]*?(?=\\n-{10,})`);
  return text.match(re)?.[0] ?? null;
}

/**
 * 记录式稳定渲染器：契约与 src/share-renderer.js 一致——
 * 每个 id 一个持久根对象；更新只改字段；换序只移动已有插槽节点。
 */
class RecordingStableRenderer {
  constructor() {
    this.list = { children: [] };
    this.roots = new Map();
    this.slotOrder = ['named', 'default'];
    this.uidCounter = 0;
    this.rootRemovedEvents = [];
    this.rootCreatedEvents = [];
    this.replacementForExistingId = 0;
  }

  render(cards, slotOrder) {
    this.slotOrder = [...slotOrder];
    const wanted = new Set(cards.map((c) => c.id));
    for (const card of cards) {
      let root = this.roots.get(card.id);
      if (!root) {
        root = {
          id: card.id,
          uid: `root-${++this.uidCounter}`,
          connected: true,
          parent: this.list,
          index: -1,
          titleState: card.title == null ? 'fallback' : 'distributed',
          titleText: card.title ?? card.fallbackTitle,
          slotOrder: [...this.slotOrder],
          slots: {
            named: { kind: 'named', content: card.namedSlot.content },
            default: { kind: 'default', content: card.defaultSlot.content },
          },
        };
        this.roots.set(card.id, root);
        this.list.children.push(root);
        this.rootCreatedEvents.push({ id: card.id, uid: root.uid });
      } else {
        // 定向更新：只写字段，不换根对象。
        root.titleState = card.title == null ? 'fallback' : 'distributed';
        root.titleText = card.title ?? card.fallbackTitle;
        root.slots.named.content = card.namedSlot.content;
        root.slots.default.content = card.defaultSlot.content;
        root.slotOrder = [...this.slotOrder];
      }
    }
    for (const [id, root] of [...this.roots]) {
      if (!wanted.has(id)) {
        root.connected = false;
        this.list.children = this.list.children.filter((r) => r !== root);
        this.rootRemovedEvents.push({ id, uid: root.uid });
        this.roots.delete(id);
      }
    }
    // 顺序对齐（与真实渲染器相同的 index 对齐语义）。
    cards.forEach((card, index) => {
      const root = this.roots.get(card.id);
      const ref = this.list.children[index] ?? null;
      if (root && root !== ref) {
        this.list.children = this.list.children.filter((r) => r !== root);
        this.list.children.splice(index, 0, root);
      }
    });
    this.list.children.forEach((r, i) => { r.index = i; });
  }

  /** 模拟“按索引整体重建”的缺陷渲染器，用于验证稳定性度量能抓到替换。 */
  renderNaiveRebuild(cards) {
    const before = new Set(this.list.children);
    this.list.children = cards.map((card) => ({
      id: card.id, uid: `naive-${Math.random()}`, connected: true, naive: true,
    }));
    for (const root of before) {
      if (!this.list.children.includes(root)) this.rootRemovedEvents.push({ id: root.id, uid: root.uid });
    }
  }
}

function createHarness(count = 32) {
  const store = new ShareStore({ count });
  const renderer = new RecordingStableRenderer();
  store.subscribe(({ reason }) => {
    renderer.render(store.cards, store.slotOrder);
    harness.lastReason = reason;
  });
  const harness = {
    store, renderer,
    lastReason: null,
    sync() { renderer.render(store.cards, store.slotOrder); },
    clickTarget() { return store.toggleTitle(TARGET); },
  };
  renderer.render(store.cards, store.slotOrder);
  return harness;
}

/** 逐步断言一次标题切换后的导出与稳定性；返回本步问题列表。 */
function assertStep(harness, localStep, baseline) {
  const { store, renderer } = harness;
  const problems = [];
  const result = harness.clickTarget();
  const card = store.getCard(TARGET);
  const expectDistributed = result.action === 'add';
  // 返回的 step 是 Store 内累计切换序号（阶段 B 从 33 继续），与本阶段局部步数区分。
  assert.equal(result.step, store.titleToggleCount);
  assert.equal(card.title != null, expectDistributed);

  const expectedTitle = expectDistributed ? card.title : card.fallbackTitle;
  const tag = expectDistributed ? '分发标题' : '后备标题（标题省略）';

  // 导出在动作返回后立即读取（UI 中订阅同步完成，面板内容等价于这两个序列化结果）。
  const text = store.exportText();
  const json = store.exportJSON();
  const block = extractBlock(text, TARGET);
  if (!block) problems.push('缺少目标卡片块');
  else {
    if (!block.includes(`标题（${tag}）：${expectedTitle}`)) problems.push('标题行不符合当前状态');
    const markers = store.slotOrder.map((k) => (k === 'named' ? '〔具名插槽 #meta｜' : '〔无名插槽（默认插槽）｜'));
    const pos = markers.map((m) => block.indexOf(m));
    if (pos.some((p) => p < 0) || !(pos[0] < pos[1])) problems.push('插槽顺序不符合画面顺序');
  }
  const parsed = JSON.parse(json);
  const pub = parsed.cards.find((c) => c.id === TARGET);
  if (pub.title !== expectedTitle || pub.titleSource !== (expectDistributed ? 'distributed' : 'fallback')) {
    problems.push('JSON 标题投影不符合');
  }
  if (parsed.cards.length !== store.cards.length) problems.push('JSON 组件数量不符');

  if (findDraftLeaks(text, store.cards).length) problems.push('文本导出存在草稿泄漏');
  if (findDraftLeaks(json, store.cards).length) problems.push('JSON 导出存在草稿泄漏');

  // 其余卡片身份/位置稳定性。
  for (const [id, before] of baseline) {
    const now = renderer.roots.get(id);
    if (now !== before.root) problems.push(`${id} 根节点被替换`);
    if (!now?.connected || now.parent !== renderer.list) problems.push(`${id} 脱离列表`);
    if (now.index !== before.index) problems.push(`${id} 位置变化 ${before.index}->${now?.index}`);
    if (now.uid !== before.uid) problems.push(`${id} 实例 uid 变化`);
  }
  return { problems, action: result.action, expectedTitle };
}

test('阶段A：32 个组件上对 share-card-01 连续 32 次加/移标题，每步导出即时正确，其余 31 张零扰动', () => {
  const harness = createHarness(32);
  const { store, renderer } = harness;
  assert.equal(store.cards.length, 32);
  assert.equal(store.slotOrder.join('+'), 'named+default');

  const otherIds = store.cards.map((c) => c.id).filter((id) => id !== TARGET);
  assert.equal(otherIds.length, 31);
  const baseline = new Map(otherIds.map((id) => {
    const root = renderer.roots.get(id);
    return [id, { root, uid: root.uid, index: root.index }];
  }));
  const removedBefore = renderer.rootRemovedEvents.length;

  const stepDetails = [];
  for (let step = 1; step <= 32; step += 1) {
    const { problems, action, expectedTitle } = assertStep(harness, step, baseline);
    stepDetails.push({ step, action, expectedTitle, problems });
    assert.deepEqual(problems, [], `第 ${step} 步失败：${problems.join('；')}`);
    // 奇偶交替：奇数次加上（且每次分发标题带递增序号，证明无陈旧缓存），偶数次移去回退。
    assert.equal(action, step % 2 === 1 ? 'add' : 'remove');
    if (step % 2 === 1) assert.match(expectedTitle, new RegExp(`第 ${(step + 1) / 2} 次分发`));
  }

  // 32 次操作后：16 次加、16 次移，目标最终处于“省略标题”状态。
  assert.equal(store.titleToggleCount, 32);
  assert.equal(store.addSequence, 16);
  assert.equal(store.targetCard.title, null);
  const finalText = store.exportText();
  const finalBlock = extractBlock(finalText, TARGET);
  assert.ok(finalBlock.includes('标题（后备标题（标题省略））：' + '未命名分享 · 后备标题文案'));

  // 测量窗口内没有任何卡片根移除事件（32 次切换只改目标卡内部文本）。
  assert.equal(renderer.rootRemovedEvents.length - removedBefore, 0);
  // 其余 31 个根对象仍是初始引用、仍在原位。
  for (const [id, before] of baseline) {
    assert.equal(renderer.roots.get(id), before.root);
    assert.equal(renderer.roots.get(id).index, before.index);
  }
});

test('阶段B：增至 45 个并交换插槽顺序后再 32 次，其余 44 张保持原位且导出顺序反转', () => {
  const harness = createHarness(32);
  const { store, renderer } = harness;

  // 先完成阶段 A 的 32 次（与核验页一致的前置）。
  const baselineA = new Map(
    store.cards.filter((c) => c.id !== TARGET).map((c) => {
      const r = renderer.roots.get(c.id);
      return [c.id, { root: r, uid: r.uid, index: r.index }];
    }),
  );
  for (let step = 1; step <= 32; step += 1) {
    const { problems } = assertStep(harness, step, baselineA);
    assert.deepEqual(problems, [], `阶段A 第 ${step} 步：${problems.join('；')}`);
  }

  // 增至 45：已有 32 张根引用与顺序不变，尾部新增 13 张。
  const existingRefs = new Map(store.cards.map((c) => [c.id, renderer.roots.get(c.id)]));
  const countResult = store.setCount(45);
  harness.sync();
  assert.equal(countResult.added, 13);
  assert.equal(store.cards.length, 45);
  assert.equal(renderer.list.children.length, 45);
  assert.equal(renderer.roots.get('share-card-33')?.id, 'share-card-33');
  assert.equal(renderer.roots.get('share-card-45')?.id, 'share-card-45');
  for (const [id, root] of existingRefs) {
    assert.equal(renderer.roots.get(id), root, `扩容后已有卡片 ${id} 根被替换`);
  }
  assert.equal(renderer.roots.get('share-card-02').index, 1);
  assert.equal(renderer.roots.get('share-card-32').index, 31);
  assert.equal(renderer.roots.get('share-card-33').index, 32);

  // 交换两种插槽显示顺序：卡片根全部不动，仅插槽排列反转。
  const rootsBeforeSwap = new Map([...renderer.roots].map(([id, r]) => [id, { root: r, index: r.index, uid: r.uid }]));
  const order = store.swapSlotOrder();
  harness.sync();
  assert.deepEqual(order, ['default', 'named']);
  for (const [id, before] of rootsBeforeSwap) {
    assert.equal(renderer.roots.get(id), before.root, `换序后卡片 ${id} 根被替换`);
    assert.equal(renderer.roots.get(id).index, before.index, `换序后卡片 ${id} 移位`);
    assert.deepEqual(renderer.roots.get(id).slotOrder, ['default', 'named']);
  }
  const swappedText = store.exportText();
  const firstBlock = extractBlock(swappedText, 'share-card-01');
  assert.ok(firstBlock.indexOf('〔无名插槽（默认插槽）｜') < firstBlock.indexOf('〔具名插槽 #meta｜'));

  // 阶段 B 的稳定性基线：除目标外 44 张（含新增 13 张）。
  const otherIdsB = store.cards.map((c) => c.id).filter((id) => id !== TARGET);
  assert.equal(otherIdsB.length, 44);
  const baselineB = new Map(otherIdsB.map((id) => {
    const root = renderer.roots.get(id);
    return [id, { root, uid: root.uid, index: root.index }];
  }));
  const removedBeforeB = renderer.rootRemovedEvents.length;

  for (let step = 1; step <= 32; step += 1) {
    const { problems } = assertStep(harness, step, baselineB);
    assert.deepEqual(problems, [], `阶段B 第 ${step} 步：${problems.join('；')}`);
  }
  assert.equal(renderer.rootRemovedEvents.length - removedBeforeB, 0);
  for (const [id, before] of baselineB) {
    assert.equal(renderer.roots.get(id), before.root);
    assert.equal(renderer.roots.get(id).index, before.index);
  }
  // 最终导出仍零泄漏、顺序仍为交换后的顺序。
  const finalJson = store.exportJSON();
  assert.deepEqual(findDraftLeaks(store.exportText(), store.cards), []);
  assert.deepEqual(findDraftLeaks(finalJson, store.cards), []);
  assert.deepEqual(JSON.parse(finalJson).slotOrder, ['default', 'named']);
});

test('度量有效性：若渲染器按索引整体重建，稳定性计数必须立刻抓到 31 张替换', () => {
  const harness = createHarness(32);
  const { renderer } = harness;
  const baseline = new Map(
    harness.store.cards.filter((c) => c.id !== TARGET).map((c) => [c.id, renderer.roots.get(c.id)]),
  );
  // 模拟一次“加标题”触发的粗暴全量重建（等价于 innerHTML = 全量列表）。
  renderer.renderNaiveRebuild(harness.store.cards);
  // 与浏览器核验相同的口径：按 id 从当前列表取回根节点并比对引用。
  const currentById = new Map(renderer.list.children.map((root) => [root.id, root]));
  let replaced = 0;
  for (const [id, originalRoot] of baseline) {
    if (currentById.get(id) !== originalRoot) replaced += 1;
  }
  assert.equal(replaced, 31, '稳定性度量应当识别出其余 31 张全部被替换');
});

test('setCount 裁剪尾部时只移除尾部卡片，目标与前部卡片保持稳定', () => {
  const harness = createHarness(45);
  const { store, renderer } = harness;
  const headRef = renderer.roots.get('share-card-01');
  const card10Ref = renderer.roots.get('share-card-10');
  store.setCount(32);
  harness.sync();
  assert.equal(store.cards.length, 32);
  assert.equal(renderer.list.children.length, 32);
  assert.equal(renderer.roots.has('share-card-33'), false);
  assert.equal(renderer.roots.get('share-card-01'), headRef);
  assert.equal(renderer.roots.get('share-card-10'), card10Ref);
});

test('resetScenario 回到 32 + 默认顺序 + 目标省略标题的题面初始态', () => {
  const harness = createHarness(32);
  harness.store.setCount(45);
  harness.sync();
  harness.store.swapSlotOrder();
  harness.store.toggleTitle(TARGET);
  harness.store.resetScenario();
  harness.sync();
  assert.equal(harness.store.cards.length, 32);
  assert.deepEqual(harness.store.slotOrder, ['named', 'default']);
  assert.equal(harness.store.targetCard.title, null);
  assert.equal(harness.store.titleToggleCount, 0);
});
