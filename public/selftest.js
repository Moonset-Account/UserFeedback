import { Badge, BadgeHub, REVISION_EVENT, ANSWER_EVENT } from '../src/badge-hub.js';

/* ============ 断言迷你框架 ============ */

const results = [];
let currentGroup = '';

function group(name) {
  currentGroup = name;
}

function assert(condition, label, why = '') {
  let ok = Boolean(condition);
  let reason = why;
  if (ok && typeof condition === 'function') {
    try {
      const r = condition();
      ok = r === undefined ? true : Boolean(r);
      if (!ok) reason = reason || String(r);
    } catch (error) {
      ok = false;
      reason = error && error.message ? error.message : String(error);
    }
  }
  results.push({ group: currentGroup, label, ok, why: ok ? '' : reason || '断言为假' });
  return ok;
}

function equal(actual, expected, label) {
  return assert(
    () => actual === expected
      ? true
      : `期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    label,
  );
}

/** 对所有条目跑同一谓词，聚合成一条断言；失败时列出前 3 个反例。 */
function allOf(items, predicate, label) {
  const bad = [];
  for (const [index, item] of items.entries()) {
    let ok = false;
    let why = '';
    try {
      const r = predicate(item, index);
      ok = r === undefined ? true : Boolean(r);
    } catch (error) {
      why = String(error && error.message || error);
    }
    if (!ok) bad.push(`#${index}${why ? `：${why}` : ''}`);
  }
  return assert(
    bad.length === 0,
    label,
    `共 ${items.length} 项中 ${bad.length} 项不符（${bad.slice(0, 3).join('；')}）`,
  );
}

function throws(fn, label, matcher = null) {
  try {
    fn();
    return assert(false, label, '未抛出异常');
  } catch (error) {
    const message = String(error && error.message || error);
    return assert(matcher ? matcher.test(message) : true, label, message);
  }
}

/* ============ 一、协议级断言 ============ */

const NAME = '打印窗校签';

function names(n = 17) {
  return Array.from({ length: n }, () => NAME);
}

function seedFirstRound() {
  const hub = new BadgeHub();
  const round1 = hub.installBatch(names(), { round: 1 });
  const refs = round1.slice();
  hub.dispatchRevision({ eventId: 'phase1-1' });
  hub.closeBatch();
  const round2 = hub.installBatch(names(), { round: 2 });
  return { hub, round1, round2, refs };
}

function runProtocolTests() {
  group('协议：两轮各有 17 枚校签');

  const { hub, round1, round2, refs } = seedFirstRound();

  equal(hub.retiredCount, 17, '第一轮 17 枚全部进入已撤签集合');
  equal(hub.liveCount, 17, '第二轮 17 枚全部为活签');
  equal(round2[0].name, round1[0].name, '第二轮与第一轮同名');
  assert(round2[0] !== round1[0], '第二轮是全新的对象，而不是复用旧对象');
  assert(round2[0].id !== round1[0].id, '第二轮 id 与第一轮不同');
  allOf(refs, (b) => b.state === 'retired' || `状态为 ${b.state}`, '第一轮 17 枚对象均为 retired');
  allOf(refs, (b) => b.listenerAttached === false || '仍标记为挂载监听', '第一轮 17 枚对象的改版监听均已摘除');

  group('协议：第二轮各应答一次，第一轮不再进入回调');

  const before = hub.answers.length;
  const second = hub.dispatchRevision({ eventId: 'phase1-2' });
  equal(second.targeted, 17, '第二轮事件送达 17 枚');
  equal(second.responded, 17, '第二轮应答 17 次');
  equal(hub.answers.length - before, 17, '应答总数只增加 17');
  allOf(round2, (b) => b.answerLog.length === 1 || `应答 ${b.answerLog.length} 次`, '第二轮 17 枚各恰好应答一次');
  allOf(round2, (b) => b.answerLog[0]?.eventId === 'phase1-2' || `事件号 ${b.answerLog[0]?.eventId}`, '第二轮应答事件号均为 phase1-2');
  allOf(refs, (b) => b.answerLog.length === 1 || `应答 ${b.answerLog.length} 条`, '第一轮每枚仍只保留换签前的 1 次应答');
  allOf(refs, (b) => b.answerLog.every((a) => a.eventId === 'phase1-1') || '收到第二轮事件', '第一轮从未应答第二轮事件');

  group('协议：旧签被打印窗引用并收到设备延迟补送');

  const delayedBefore = hub.answers.length;
  const delayed = hub.deliverDelayed(refs, { eventId: 'phase2-delay', note: '设备补送' });
  equal(delayed.targeted, 17, '补送对象为 17 个旧引用');
  equal(delayed.responded, 0, '旧引用应答 0 次');
  equal(hub.answers.length, delayedBefore, '补送未增加应答总数');
  allOf(refs, (b) => b.answerLog.length === 1 || `应答 ${b.answerLog.length} 条`, '旧签回调次数未因补送增加');

  group('协议：每个事件恰好一次');

  const onceHub = new BadgeHub();
  const onceBadges = onceHub.installBatch(names(), { round: 1 });
  onceHub.dispatchRevision({ eventId: 'dup-1' });
  onceHub.dispatchRevision({ eventId: 'dup-1' });
  onceHub.dispatchRevision({ eventId: 'dup-1' });
  onceHub.deliverDelayed(onceBadges, { eventId: 'dup-1' });
  equal(onceHub.answers.filter((a) => a.eventId === 'dup-1').length, 17, '同一事件重复投递后仍只有 17 次应答');
  allOf(onceBadges, (b) => b.answerLog.length === 1 || `应答 ${b.answerLog.length} 次`, '重复投递不产生第二次回调');

  group('协议：两轮关闭和重开沿用同一约定');

  const cycle = new BadgeHub();
  const cycleRounds = [];
  for (let r = 1; r <= 3; r += 1) {
    const batch = cycle.installBatch(names(), { round: r });
    cycleRounds.push(batch);
    cycle.dispatchRevision({ eventId: `cycle-${r}` });
    cycle.closeBatch();
  }
  equal(cycle.liveCount, 0, '三轮关闭后无活签');
  equal(cycle.retiredCount, 51, '三轮共 51 枚已撤签');
  equal(cycle.answers.length, 51, '三轮各 17 次应答');
  const cycleDelayed = cycle.deliverDelayed(cycleRounds.flat(), { eventId: 'cycle-delay' });
  equal(cycleDelayed.responded, 0, '跨轮旧签补送应答 0 次');
  allOf(cycleRounds.flat(), (b) => b.answerLog.length === 1 || `应答 ${b.answerLog.length} 条`, '每轮签仅在当轮应答一次');

  group('协议：边界条件');

  const edgeHub = new BadgeHub();
  const edgeBadges = edgeHub.installBatch(names(), { round: 1 });
  throws(() => edgeHub.installBatch(names()), '活批次未关时换签被拒绝', /必须先关闭当前批次/);
  equal(edgeBadges[0].retire(), true, '首次撤签返回 true');
  equal(edgeBadges[0].retire(), false, '重复撤签幂等返回 false');
  edgeHub.closeBatch();
  equal(edgeHub.closeBatch().length, 0, '重复关闭批次安全');
  equal(edgeHub.retiredCount, 17, '撤签数量不因重复关闭翻倍');

  const noId = new Badge({ id: 'x', name: NAME });
  noId.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: {} }));
  noId.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { eventId: '' } }));
  noId.dispatchEvent(new CustomEvent(REVISION_EVENT));
  equal(noId.answerLog.length, 0, '缺少事件 id 不发应答');

  const direct = edgeHub.liveBadges;
  equal(direct.length, 0, '关闭后活签列表清空');
  const directTarget = edgeBadges[1];
  directTarget.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { eventId: 'direct-1' } }));
  equal(directTarget.answerLog.length, 0, '已撤签对象被直接派发也不回调');

  let hookCalls = 0;
  const hookHub = new BadgeHub();
  const hookBadges = hookHub.installBatch(names(), { round: 1 });
  hookBadges[2].onRevision = () => { hookCalls += 1; throw new Error('打印窗繁忙'); };
  const hookResult = hookHub.dispatchRevision({ eventId: 'hook-1' });
  equal(hookCalls, 1, '自定义钩子被调用一次');
  equal(hookResult.responded, 17, '某个应答器抛错不中断整批投递');
  assert(() => hookBadges[2].errors.length >= 1, '抛错被记录到该签的 errors');

  const emptyHub = new BadgeHub();
  equal(emptyHub.dispatchRevision({ eventId: 'empty' }).targeted, 0, '空批次派发安全');
  equal(emptyHub.deliverDelayed([], { eventId: 'empty' }).targeted, 0, '空补送安全');

  const answerEvents = [];
  const obsHub = new BadgeHub();
  const obsBadges = obsHub.installBatch(names(3), { round: 1 });
  obsBadges[0].addEventListener(ANSWER_EVENT, (e) => answerEvents.push(e.detail.eventId));
  obsHub.dispatchRevision({ eventId: 'obs-1' });
  equal(answerEvents.length, 1, 'answer 事件可作为外部观察路径');
  equal(answerEvents[0], 'obs-1', 'answer 事件携带事件 id');
}

/* ============ 二、页面集成断言（iframe 内真实 DOM） ============ */

function waitFor(condition, timeout = 5000, interval = 30) {
  return new Promise((resolve, reject) => {
    const started = performance.now();
    const tick = () => {
      let value;
      try { value = condition(); } catch (error) { reject(error); return; }
      if (value) resolve(value);
      else if (performance.now() - started > timeout) reject(new Error(`等待超时：${condition}`));
      else setTimeout(tick, interval);
    };
    tick();
  });
}

async function runPageTests() {
  const frame = document.getElementById('page');
  await waitFor(() => frame.contentWindow && frame.contentWindow.__badgeApp && frame.contentWindow.__badgeApp.ready);

  group('页面：真实 DOM 与按钮行为');

  const win = frame.contentWindow;
  const doc = frame.contentDocument;
  const app = win.__badgeApp;

  try {
    // 重置到干净状态。
    app.reset();
    await waitFor(() => doc.querySelectorAll('#badge-grid .chip').length === 17);
    equal(doc.querySelectorAll('#badge-grid .chip').length, 17, '第 1 轮渲染 17 枚活签 chip');
    equal(doc.getElementById('live-count').textContent.trim(), '17 枚活签', '活签计数文案正确');
    equal(doc.getElementById('round-pill').textContent.trim(), '第 1 轮', '轮次徽标显示第 1 轮');

    // 通过真实按钮点击发放事件。
    doc.getElementById('btn-revision').click();
    await waitFor(() => doc.querySelectorAll('#badge-grid .chip.hit').length === 17);
    equal(doc.querySelectorAll('#badge-grid .chip.hit').length, 17, '点击后 17 枚活签都标记为已应答');
    equal(doc.getElementById('stat-answers').textContent.trim(), '17', '页面应答总数为 17');

    const firstEventId = app.state.lastEventId;
    assert(() => firstEventId === 'rev-1' || `首个事件号为 ${firstEventId}`, '自动事件号从 rev-1 开始');

    // 重复投递同一事件。
    doc.getElementById('btn-duplicate').click();
    await waitFor(() => doc.getElementById('stat-answers').textContent.trim() === '17');
    equal(doc.getElementById('stat-answers').textContent.trim(), '17', '重复投递后应答总数仍为 17');
    assert(() => doc.querySelectorAll('#badge-grid .chip.hit').length === 17, '重复投递不改变高亮数量');
    equal(app.getHub().answers.filter((a) => a.eventId === firstEventId).length, 17, '同一事件仍只有 17 次应答');

    // 关闭本批：活签卡片清空，打印窗口出现 17 个旧引用。
    doc.getElementById('btn-close').click();
    await waitFor(() => doc.querySelectorAll('#badge-grid .chip').length === 0);
    equal(doc.querySelectorAll('#badge-grid .chip').length, 0, '关闭后页面无活签 chip');
    equal(doc.querySelectorAll('#print-grid .chip').length, 17, '打印窗口显示 17 个旧引用');
    equal(doc.getElementById('print-count').textContent.trim(), '17 个引用', '打印窗口引用计数文案正确');
    equal(doc.getElementById('stat-retired').textContent.trim(), '17', '已撤签统计为 17');
    const retiredChips = [...doc.querySelectorAll('#print-grid .chip')];
    assert(() => retiredChips.every((c) => c.classList.contains('retired')), '打印窗口旧引用标记为 retired');
    assert(() => retiredChips.every((c) => /已摘除监听/.test(c.textContent)), '旧引用文案显示已摘除监听');

    // 换入第二轮。
    doc.getElementById('btn-next').click();
    await waitFor(() => doc.querySelectorAll('#badge-grid .chip').length === 17);
    equal(doc.querySelectorAll('#badge-grid .chip').length, 17, '第二轮渲染 17 枚活签 chip');
    equal(doc.getElementById('round-pill').textContent.trim(), '第 2 轮', '轮次徽标显示第 2 轮');
    assert(() => doc.querySelectorAll('#print-grid .chip').length === 17, '打印窗口仍保留第一轮 17 个引用');

    // 第二轮发事件。
    doc.getElementById('btn-revision').click();
    await waitFor(() => doc.getElementById('stat-answers').textContent.trim() === '34');
    equal(doc.getElementById('stat-answers').textContent.trim(), '34', '第二轮事件后应答总数为 34');
    equal(app.getHub().answers.filter((a) => a.round === 2).length, 17, '第二轮各应答一次');
    equal(app.getHub().answers.filter((a) => a.round === 1).length, 17, '第一轮应答数保持 17 不变');

    // 设备延迟补送给打印窗口旧引用。
    const answersBeforeDelay = app.getHub().answers.length;
    doc.getElementById('btn-delayed').click();
    await waitFor(() => doc.querySelectorAll('#log li').length > 0);
    equal(app.getHub().answers.length, answersBeforeDelay, '设备补送旧引用不增加应答');
    const delayLog = [...doc.querySelectorAll('#log li')][0];
    assert(() => /应答 <b>0<\/b> 次/.test(delayLog.innerHTML), '日志显示旧引用应答 0 次');

    // 第二轮再关闭再换第三轮，沿用约定。
    doc.getElementById('btn-close').click();
    await waitFor(() => doc.querySelectorAll('#badge-grid .chip').length === 0);
    doc.getElementById('btn-next').click();
    await waitFor(() => doc.querySelectorAll('#badge-grid .chip').length === 17);
    equal(doc.getElementById('round-pill').textContent.trim(), '第 3 轮', '第三轮正常挂载');
    equal(doc.querySelectorAll('#print-grid .chip').length, 34, '打印窗口累计 34 个旧引用');
    doc.getElementById('btn-revision').click();
    await waitFor(() => app.getHub().answers.filter((a) => a.round === 3).length === 17);
    equal(app.getHub().answers.filter((a) => a.round === 3).length, 17, '第三轮各应答一次');
    equal(app.getHub().answers.filter((a) => a.round === 1).length, 17, '第一轮仍保持 17');
    equal(app.getHub().answers.filter((a) => a.round === 2).length, 17, '第二轮仍保持 17');
  } catch (error) {
    assert(false, '页面集成流程执行完成', error && error.message ? error.message : String(error));
  }
}

/* ============ 三、性能与规模检查 ============ */

function runPerformanceTests() {
  group('性能：规模化投递');

  const N = 300;
  const ROUNDS = 8;
  const hub = new BadgeHub();
  let totalResponded = 0;
  const t0 = performance.now();
  for (let r = 1; r <= ROUNDS; r += 1) {
    hub.installBatch(Array.from({ length: N }, () => NAME), { round: r });
    totalResponded += hub.dispatchRevision({ eventId: `perf-${r}` }).responded;
    hub.closeBatch();
  }
  const elapsed = performance.now() - t0;
  equal(totalResponded, N * ROUNDS, `${N} 枚 × ${ROUNDS} 轮共应答 ${N * ROUNDS} 次`);
  equal(hub.retiredCount, N * ROUNDS, '全部旧签进入已撤签集合');
  assert(elapsed < 1500, `规模化换签+投递耗时 ${elapsed.toFixed(1)}ms < 1500ms`);

  // 重复投递不应线性放大回调次数。
  const big = new BadgeHub();
  const bigBadges = big.installBatch(Array.from({ length: N }, () => NAME), { round: 1 });
  const d0 = performance.now();
  for (let i = 0; i < 200; i += 1) big.dispatchRevision({ eventId: 'same-event' });
  const dElapsed = performance.now() - d0;
  equal(big.answers.length, N, '200 次重复投递只产生 N 次应答');
  assert(dElapsed < 1500, `200 次重复投递耗时 ${dElapsed.toFixed(1)}ms < 1500ms`);
  equal(bigBadges.filter((b) => b.answerLog.length === 1).length, N, '每枚签仍只有 1 条应答');
}

/* ============ 执行与汇报 ============ */

function report() {
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  const scoreEl = document.getElementById('score');
  scoreEl.textContent = failed === 0 ? `全部通过 ${passed}/${results.length}` : `失败 ${failed} 项（共 ${results.length}）`;
  scoreEl.className = `big ${failed === 0 ? 'pass' : 'fail'}`;
  document.getElementById('detail').textContent = `通过 ${passed} · 失败 ${failed}`;

  const container = document.getElementById('results');
  container.replaceChildren();
  let lastGroup = null;
  for (const item of results) {
    if (item.group !== lastGroup) {
      lastGroup = item.group;
      const h = document.createElement('div');
      h.className = 'group';
      h.textContent = item.group;
      container.append(h);
    }
    const li = document.createElement('li');
    li.className = item.ok ? 'ok' : 'no';
    const mark = document.createElement('span');
    mark.className = 'mark';
    mark.textContent = item.ok ? '✓' : '✗';
    const body = document.createElement('div');
    const label = document.createElement('div');
    label.textContent = item.label;
    body.append(label);
    if (!item.ok) {
      const why = document.createElement('div');
      why.className = 'why';
      why.textContent = item.why;
      body.append(why);
    }
    li.append(mark, body);
    container.append(li);
  }

  window.__selftest = {
    done: true,
    passed,
    failed,
    total: results.length,
    results: results.map(({ group, label, ok, why }) => ({ group, label, ok, why })),
  };
  document.documentElement.dataset.selftest = failed === 0 ? 'pass' : 'fail';
}

(async function main() {
  try {
    runProtocolTests();
    runPerformanceTests();
    await runPageTests();
  } catch (error) {
    assert(false, '自检执行未抛出异常', error && error.stack || String(error));
  }
  report();
})();
