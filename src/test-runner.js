// test-runner.js —— 真实双窗口自动化核验
// 两个独立 iframe 各自完整加载 index.html（独立 JS 上下文 + 独立 localStorage 视图），
// 共享同一模拟印厂。所有输入均为本地合成，不访问任何外部目标。

import { Control } from './control.js';
import { MockFactory } from './mock-factory.js';
import { BodyStore, BODY_BYTES } from './body.js';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function frame(id) {
  return document.getElementById(id);
}
function app(id) {
  return frame(id).contentWindow.app;
}

async function waitFor(fn, { timeout = 4000, interval = 25, label = '条件' } = {}) {
  const start = Date.now();
  let lastErr;
  while (Date.now() - start < timeout) {
    try {
      const v = await fn();
      if (v) return v;
    } catch (e) { lastErr = e; }
    await sleep(interval);
  }
  throw new Error(`等待超时：${label}${lastErr ? `（${lastErr.message}）` : ''}`);
}

// ---- 极简断言 ----
function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}
function assertEq(actual, expected, msg) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(`${msg}｜期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

async function resetAll() {
  // 清空整个模拟命名空间，保证用例彼此隔离
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith('stamp:')) localStorage.removeItem(key);
  }
  Control.reset();          // 在线、释放全部滞留、延迟恢复默认
  Control.setLatency(0);    // 测试内零传输延迟，时序只由显式等待决定
  await app('win-a').switchRun('RUN-001');
  await app('win-b').switchRun('RUN-001');
  // 等待两个窗口的回执视图都归零（清空后 refreshReceipts 返回空数组）
  await waitFor(() => app('win-a').getRun() === null && app('win-b').getRun() === null,
    { timeout: 3000, label: '两窗回执视图归零' });
}

const cases = [];
function case_(name, fn) { cases.push({ name, fn }); }

// 公开输入样例（题面随附）：
// 两窗持独立印次标记，其中一窗重复预约同一份正式印；正文均为 16 KiB。
// 可观察结果：各自能查回原单，重复印次最多发送 16 KiB 正文。
case_('公开样例：两窗独立印次，一窗重复正式印；各自查回原单且重复印次最多 16 KiB 正文', async () => {
  await resetAll();
  const a = app('win-a'), b = app('win-b');

  // 两窗切换到各自独立的印次标记
  await a.switchRun('RUN-SAMPLE-A');
  await b.switchRun('RUN-SAMPLE-B');
  await waitFor(() => a.getRun() === null && b.getRun() === null, { label: '两窗独立印次就绪' });
  assertEq(a.getBodyBytes(), BODY_BYTES, 'A 窗正文为 16 KiB');
  assertEq(b.getBodyBytes(), BODY_BYTES, 'B 窗正文为 16 KiB');

  // 各自预约正式印
  await a.submit('formal');
  await b.submit('formal');
  await waitFor(() => a.getHead()?.kind === 'formal', { label: 'A 窗正式印成功' });
  await waitFor(() => b.getHead()?.kind === 'formal', { label: 'B 窗正式印成功' });
  const aId = a.getHead().id;
  const bId = b.getHead().id;

  // A 窗对同一印次重复预约同一份正式印
  await a.submit('formal');
  await sleep(60);

  const stats = await MockFactory.stats();
  // 各自能查回原单（独立印次各一张正式印，且 ID 不同）
  await a.refreshReceipts();
  await b.refreshReceipts();
  await sleep(40);
  assertEq(a.getHead().id, aId, 'A 窗查回自己的原单');
  assertEq(b.getHead().id, bId, 'B 窗查回自己的原单');
  assert(aId !== bId, '两个独立印次的原单不是同一张回执');

  // 印厂侧：两个独立印次各登记一份，A 的重复请求被幂等合并
  assertEq(stats.formalRegistrations, 2, '两个独立印次各登记一份正式印');
  assert(stats.formalDuplicateRejects >= 1, '重复预约被幂等合并');

  // 重复印次（RUN-SAMPLE-A）全程最多发送一次完整 16 KiB 正文
  const budget = BodyStore.getBudget();
  assertEq(budget.byRun['RUN-SAMPLE-A'], BODY_BYTES, '重复印次合计最多 16 KiB 正文');
  assert((budget.byRun['RUN-SAMPLE-B'] || 0) <= BODY_BYTES, 'B 窗印次正文不超过 16 KiB');

  // 回到公共印次，避免影响后续用例
  await a.switchRun('RUN-001');
  await b.switchRun('RUN-001');
});

// 用例 1：正常路径——两窗独立印次操作，回执三要素完整可查回
case_('正常路径：两窗各自试印/正式印，回执保留版别、印章顺序、原提交窗', async () => {
  await resetAll();
  const a = app('win-a'), b = app('win-b');

  await a.submit('trial');
  await b.submit('formal');

  const runA = await waitFor(() => {
    const r = a.getRun();
    return r && r.receipts.length >= 2 ? r : null;
  }, { label: 'A 窗收到两张回执' });
  const runB = await waitFor(() => {
    const r = b.getRun();
    return r && r.receipts.length >= 2 ? r : null;
  }, { label: 'B 窗同步到两张回执' });

  const headA = runA.receipts.find((r) => r.id === runA.headId);
  assertEq(headA.kind, 'formal', '两窗当前版别都应为正式印（A 窗）');
  const headB = runB.receipts.find((r) => r.id === runB.headId);
  assertEq(headB.kind, 'formal', '两窗当前版别都应为正式印（B 窗）');

  const trial = runA.receipts.find((r) => r.kind === 'trial');
  const formal = runA.receipts.find((r) => r.kind === 'formal');
  assertEq(trial.stamps, ['试印校验章', '试印骑缝章'], '试印有效印章顺序');
  assertEq(formal.stamps, ['受理章', '正式生产章', '出厂核验章'], '正式印有效印章顺序');
  assertEq(trial.windowId, 'win-A', '试印原提交窗为 win-A');
  assertEq(formal.windowId, 'win-B', '正式印原提交窗为 win-B');
  assertEq(trial.version, 1, '试印版别 v1');
  assertEq(formal.version, 2, '正式印版别 v2');

  // 正式印成功后按钮必须为“不可再发送”
  assert(a.isFormalButtonEnabled() === false, 'A 窗正式印按钮应停留在已发送态');
  assert(b.isFormalButtonEnabled() === false, 'B 窗正式印按钮应停留在已发送态');

  // 重新取得回执（“查看”），结果可查回原单且不产生新登记
  const before = (await MockFactory.stats()).formalRegistrations;
  await a.refreshReceipts();
  await sleep(40);
  const after = (await MockFactory.stats()).formalRegistrations;
  assertEq(after, before, '查看回执不得重复登记正式印');
  assertEq(a.getRun().receipts.length, 2, 'A 窗仍可查回原单两张回执');
});

// 用例 2：同一印次重复正式印——幂等一份，且第二次不发送正文
case_('幂等：同一印次重复正式印全厂只登记一份，重复请求不发送正文', async () => {
  await resetAll();
  const a = app('win-a'), b = app('win-b');

  await a.submit('formal');
  await waitFor(() => a.getHead()?.kind === 'formal', { label: 'A 窗正式印成功' });

  // B 窗对同一印次再次正式印（按钮被禁用时通过 API 直接验证服务端幂等语义）
  await b.submit('formal');
  await sleep(80);

  const stats = await MockFactory.stats();
  assertEq(stats.formalRegistrations, 1, '印厂正式印只登记一份');
  assert(stats.formalDuplicateRejects >= 1, '重复正式印应被幂等合并');

  const budget = BodyStore.getBudget();
  assertEq(budget.byRun['RUN-001'], BODY_BYTES, '同一印次合计只传一次完整 16 KiB 正文');
  assert(budget.referenceUploads >= 1, '重复提交应只发哈希引用');

  // 两窗都仍能查回同一张正式印原单，且按钮均停留在已发送态
  await a.refreshReceipts();
  await b.refreshReceipts();
  await waitFor(() => a.getHead()?.id === b.getHead()?.id, { label: '两窗回执对齐' });
  assertEq(a.getHead().id, b.getHead().id, '两窗查回同一张正式印回执');
  assert(a.isFormalButtonEnabled() === false, 'A 窗正式印按钮保持已发送态');
  assert(b.isFormalButtonEnabled() === false, 'B 窗正式印按钮保持已发送态');
});

// 用例 3：迟到旧回执竞态——试印回执滞留，正式印先成功，放行后不得回退
case_('边界：试印回执迟到，不得把已成功的正式印按钮恢复成未发送', async () => {
  await resetAll();
  const a = app('win-a'), b = app('win-b');

  Control.hold('trial');
  const trialPromise = a.submit('trial'); // 试印请求被挂起，回执迟到
  await sleep(120);
  await b.submit('formal'); // 另一窗正式印先成功
  await waitFor(() => b.getHead()?.kind === 'formal', { label: 'B 窗正式印先成功' });
  assert(b.isFormalButtonEnabled() === false, '正式印成功后按钮为已发送态');

  Control.release('trial'); // 迟到的试印回执此时才返回
  await trialPromise;
  // 等待迟到回执在 A 窗被守卫判定为旧版留档
  await waitFor(() => (a.getRun()?.staleIgnored || 0) >= 1, { label: '迟到试印判旧' });
  // 再等跨窗广播完成，B 窗也应留档且版别不变
  await waitFor(() => (b.getRun()?.staleIgnored || 0) >= 1, { label: 'B 窗同步留档' });

  const headA = a.getHead();
  const headB = b.getHead();
  assertEq(headA.kind, 'formal', '迟到试印不得回退 A 窗当前版别');
  assertEq(headB.kind, 'formal', '迟到试印不得回退 B 窗当前版别');
  assert(a.isFormalButtonEnabled() === false, 'A 窗正式印按钮不得恢复成未发送');
  assert(b.isFormalButtonEnabled() === false, 'B 窗正式印按钮不得恢复成未发送');

  const runA = a.getRun();
  assert(runA.staleIgnored >= 1, '迟到试印回执应留档并计入 staleIgnored');
  const trialReceipt = runA.receipts.find((r) => r.kind === 'trial');
  assert(!!trialReceipt, '旧试印回执仍需留档可查，保留版别/印章/原提交窗');
  assertEq(trialReceipt.windowId, 'win-A', '旧回执原提交窗保留');
});

// 用例 4：网络短断——离线请求失败不登记，恢复后重新取得同一回执
case_('边界：网络短断后重新取得同一回执，状态不回退、不产生第二份登记', async () => {
  await resetAll();
  const a = app('win-a');

  await a.submit('formal');
  await waitFor(() => a.getHead()?.kind === 'formal', { label: '正式印成功' });
  const firstId = a.getHead().id;
  const statsBefore = await MockFactory.stats();

  Control.setMode('offline');
  await a.submit('trial'); // 离线期间请求无法到达
  await sleep(120);
  const statsOffline = await MockFactory.stats();
  assertEq(statsOffline.trialRegistrations, statsBefore.trialRegistrations,
    '离线请求不得在印厂产生登记');

  Control.setMode('online'); // 短断恢复，app 自动重取回执
  await sleep(200);
  const receipts = await waitFor(async () => {
    const r = await MockFactory.receipts('RUN-001');
    return r.length ? r : null;
  }, { label: '恢复后重新取得回执' });

  assert(receipts.some((r) => r.id === firstId), '重新取得的回执包含原正式印原单');
  assertEq(a.getHead().id, firstId, '当前版别仍指向原正式印，未回退');
  const statsAfter = await MockFactory.stats();
  assertEq(statsAfter.formalRegistrations, 1, '重连没有产生第二份正式印登记');
});

// 用例 5：正文预算——同印次多次查看 + 重连合计一次完整正文；不同印次同正文也去重
case_('性能/预算：16 KiB 正文同印次仅传一次；不同印次相同正文只传哈希引用', async () => {
  await resetAll();
  const a = app('win-a'), b = app('win-b');

  await a.submit('formal');
  await waitFor(() => a.getHead()?.kind === 'formal', { label: '首次正式印成功' });

  // 同印次：另一窗重复正式印 + 两次查看（重连语义）
  await b.submit('formal');
  await a.refreshReceipts();
  await b.refreshReceipts();
  await sleep(60);

  const budget1 = BodyStore.getBudget();
  assertEq(budget1.byRun['RUN-001'], BODY_BYTES,
    '同一印次两次查看与重复提交合计只传一次完整正文（16 KiB）');
  assertEq(budget1.fullBodyUploads, 1, '全局完整正文上传恰好 1 次');

  // 不同印次标记使用相同正文：取 RUN-001 已登记正文的哈希，
  // 以“哈希引用、零正文字节”方式向新印次 RUN-003 提交
  const run1Receipts = await MockFactory.receipts('RUN-001');
  const hash1 = run1Receipts[0].bodyHash;
  const cached = BodyStore.load(hash1);
  assert(!!cached, '相同正文已在本地缓存可复用');

  const refReceipt = await MockFactory.formal({
    runId: 'RUN-003', windowId: 'win-A', bodyHash: hash1, bodyRef: true,
  });
  assert(!!refReceipt.id && refReceipt.duplicate === false, '同正文不同印次以引用方式登记成功');
  const stats2 = await MockFactory.stats();
  assertEq(stats2.bodyBytesByRun['RUN-003'], 0, '引用提交服务端收到正文 0 字节');
  assertEq(stats2.formalRegistrations, 2, 'RUN-001 与 RUN-003 各登记一份正式印');
});

// 用例 6：边界——空印次查询、精确 16 KiB、同回执重复入库幂等
case_('边界：空印次查询安全返回、正文精确 16 KiB、同回执重复入库不回退', async () => {
  await resetAll();
  const a = app('win-a');

  const empty = await MockFactory.receipts('RUN-NOPE');
  assertEq(empty, [], '未登记印次查询返回空数组而非异常');
  assertEq(a.getBodyBytes(), BODY_BYTES, '正文恰好 16 KiB');

  await a.submit('formal');
  const head = await waitFor(() => a.getHead(), { label: '正式印回执入库' });

  // 同一张回执重复 ingest（模拟重连反复重取）
  const runStore = a.getState().runs['RUN-001'];
  const countBefore = runStore.receipts.length;
  const headBefore = runStore.headId;
  // 借助 refresh 反复重取同一回执
  await a.refreshReceipts();
  await a.refreshReceipts();
  await sleep(60);
  const after = a.getState().runs['RUN-001'];
  assertEq(after.receipts.length, countBefore, '重复回执不会产生重复条目');
  assertEq(after.headId, headBefore, '重复回执不改变当前版别');
  assertEq(a.getHead().id, head.id, '当前版别仍为原正式印');
});

// 用例 7：性能——单调守卫在大量迟到旧回执下保持线性且不回退
case_('性能：1000 张迟到旧回执冲击下守卫耗时可控且版别零回退', async () => {
  await resetAll();
  const a = app('win-a');
  await a.submit('formal');
  const head = await waitFor(() => a.getHead(), { label: '正式印先成功' });

  // 构造 1000 张版别更低的“旧试印回执”，按到达顺序灌入
  const stale = Array.from({ length: 1000 }, (_, i) => ({
    id: `stale-${i}`,
    runId: 'RUN-001',
    kind: 'trial',
    version: 1,
    seq: 900000 + i, // 序号大但版别低，必须全部判旧
    windowId: 'win-B',
    bodyHash: head.bodyHash,
    stamps: ['试印校验章', '试印骑缝章'],
    duplicate: false,
    createdAt: Date.now() + i,
  }));

  const start = performance.now();
  // 通过 app 暴露的同源测试钩子访问帧内 ReceiptStore 实例
  const store = app('win-a').__store;
  assert(!!store, '测试钩子 __store 应存在');
  for (const r of stale) store.ingest(r);
  const elapsed = performance.now() - start;

  assertEq(a.getHead().id, head.id, '1000 张旧回执冲击后版别零回退');
  assertEq(a.getHead().kind, 'formal', '当前版别仍为正式印');
  assert(a.getRun().staleIgnored >= 1000, '全部旧回执判旧留档');
  assert(elapsed < 1000, `守卫处理 1000 张回执应 < 1s，实际 ${elapsed.toFixed(1)}ms`);
  return `耗时 ${elapsed.toFixed(1)}ms`;
});

// ---- 运行器 ----
function renderCase(c, ok, detail) {
  const box = document.createElement('div');
  box.className = `case ${ok ? 'pass' : 'fail'}`;
  box.innerHTML = `<h3>${c.name}</h3><div class="detail"></div>`;
  box.querySelector('.detail').textContent = detail;
  document.getElementById('results').appendChild(box);
}

async function runAll() {
  document.getElementById('results').innerHTML = '';
  const status = document.getElementById('status');
  const summary = document.getElementById('summary');
  let pass = 0;
  let fail = 0;

  for (const c of cases) {
    status.textContent = `运行中：${c.name}`;
    try {
      const extra = await c.fn();
      pass += 1;
      renderCase(c, true, `通过${extra ? `｜${extra}` : ''}`);
    } catch (err) {
      fail += 1;
      renderCase(c, false, `失败：${err.message}`);
    }
  }

  status.textContent = '完成';
  summary.className = `summary ${fail ? 'fail' : 'pass'}`;
  summary.textContent = `合计 ${cases.length} 项：通过 ${pass}，失败 ${fail}`;
  return { pass, fail };
}

document.getElementById('run-btn').addEventListener('click', runAll);

// ---- 手动网络控制台（人工边界验证）----
document.getElementById('btn-offline').addEventListener('click', () => Control.setMode('offline'));
document.getElementById('btn-online').addEventListener('click', () => Control.setMode('online'));
document.getElementById('btn-hold-trial').addEventListener('click', () => Control.hold('trial'));
document.getElementById('btn-release').addEventListener('click', () => Control.release());

// 等两个 iframe 应用就绪
waitFor(() => app('win-a') && app('win-b') && app('win-a').getHead !== undefined,
  { timeout: 8000, label: '双窗口应用就绪' })
  .then(() => {
    document.getElementById('status').textContent = '双窗口就绪，可运行测试';
  })
  .catch((e) => {
    document.getElementById('status').textContent = `就绪失败：${e.message}`;
  });
