/*
 * 环境无关的测试用例集：Node 运行器（tests/run-node.mjs）与根目录浏览器测试页
 * （tests.html → tests/browser.js）执行的是同一份真实用例，覆盖正常路径与边界条件。
 * 全部输入均为合成数据，不访问网络。
 */
import {
  APP_TITLE,
  TX_BUDGET_THREE_PHASE,
  LEGACY_RECORDED_TXNS_N32,
  BatchValidationError,
  makeSeedCards,
  makeInteractiveSeedCards,
  normalizeBizCode,
  normalizeAlias,
  planBatch,
  buildSwapIntents,
  buildRotationIntents,
  CardStore,
  checkDualEntries,
  checkFinalOwners,
  cardsEqual,
  legacyRoundTripTxnCount,
  runLegacyRoundTrip,
  runConsistencyDrill,
  runThreePhaseDrill,
  benchmarkThreePhase,
  benchmarkSearch,
  runBuiltinSelfCheck,
} from '../src/core.js';
import { ok, equal, deepEqual, throws, approx } from './assert.js';

export const cases = [
  /* ---------------- A. 合成数据与两个检索入口 ---------------- */
  {
    name: 'A1 32 张合成卡：业务编号与别名各自唯一、字段完整',
    fn() {
      const cards = makeSeedCards(32);
      equal(cards.length, 32);
      equal(new Set(cards.map((c) => c.bizCode)).size, 32);
      equal(new Set(cards.map((c) => c.alias)).size, 32);
      ok(cards.every((c) => /^YW-\d{4}$/.test(c.bizCode)), '业务编号格式应为 YW-####');
      ok(cards.every((c) => typeof c.owner === 'string' && c.owner.length > 0), '所有者非空');
      equal(cards[0].bizCode, 'YW-0001');
      equal(cards[31].alias, '别名-0032');
    },
  },
  {
    name: 'A2 扩为 45 张：编号/别名唯一且首尾编号正确',
    fn() {
      const cards = makeSeedCards(45);
      equal(cards.length, 45);
      equal(new Set(cards.map((c) => c.bizCode)).size, 45);
      equal(new Set(cards.map((c) => c.alias)).size, 45);
      equal(cards[44].bizCode, 'YW-0045');
      equal(cards[44].alias, '别名-0045');
    },
  },
  {
    name: 'A3 合成数据确定性：两次生成完全一致',
    fn() {
      deepEqual(makeSeedCards(32), makeSeedCards(32));
      deepEqual(makeInteractiveSeedCards(), makeInteractiveSeedCards());
    },
  },
  {
    name: 'A4 零张合法、负数与非整数拒绝',
    fn() {
      equal(makeSeedCards(0).length, 0);
      throws(() => makeSeedCards(-1), '非负整数');
      throws(() => makeSeedCards(1.5), '非负整数');
    },
  },
  {
    name: 'A5 交互种子 8 张且内置一对可交换的已占用别名',
    fn() {
      const cards = makeInteractiveSeedCards();
      equal(cards.length, 8);
      equal(new Set(cards.map((c) => c.alias)).size, 8);
      const byBiz = new Map(cards.map((c) => [c.bizCode, c]));
      equal(byBiz.get('YW-0001').alias, '主视觉-春');
      equal(byBiz.get('YW-0002').alias, '主视觉-夏');
    },
  },
  {
    name: 'A6 入口一按业务编号检索：命中/未命中/大小写与空白规范化',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      equal(store.searchByBizCode('yw-0001')?.bizCode, 'YW-0001');
      equal(store.searchByBizCode('  YW-0002 ')?.alias, '主视觉-夏');
      equal(store.searchByBizCode('YW-9999'), null);
      equal(store.searchByBizCode('   '), null);
    },
  },
  {
    name: 'A7 入口二按别名检索：命中/未命中/空白规范化',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      equal(store.searchByAlias('主视觉-春')?.bizCode, 'YW-0001');
      equal(store.searchByAlias('  横幅-B ')?.bizCode, 'YW-0004');
      equal(store.searchByAlias('不存在的别名'), null);
      equal(store.searchByAlias('   '), null);
    },
  },
  {
    name: 'A8 两个入口对初始台账交叉一致',
    fn() {
      const cards = makeSeedCards(32);
      const store = new CardStore(cards);
      const report = checkDualEntries(store.cards());
      equal(report.ok, true, JSON.stringify(report.problems));
      equal(report.checked, 32);
      for (const c of cards) {
        equal(store.searchByBizCode(c.bizCode)?.alias, c.alias);
        equal(store.searchByAlias(c.alias)?.bizCode, c.bizCode);
      }
    },
  },

  /* ---------------- B. 批次计划：普通改名 / 交换 / 轮换（正常） ---------------- */
  {
    name: 'B1 普通改名计划正确且为纯函数（不改动原快照）',
    fn() {
      const cards = makeInteractiveSeedCards();
      const plan = planBatch(cards, [{ bizCode: 'YW-0005', newAlias: '图标包-新名' }]);
      equal(plan.kind, 'rename');
      equal(plan.operations.length, 1);
      equal(plan.operations[0].fromAlias, '图标包-01');
      equal(plan.operations[0].toAlias, '图标包-新名');
      equal(plan.finalCards.find((c) => c.bizCode === 'YW-0005').alias, '图标包-新名');
      equal(cards.find((c) => c.bizCode === 'YW-0005').alias, '图标包-01');
    },
  },
  {
    name: 'B2 同批交换两个已占用名称（2 环）被整批校验允许',
    fn() {
      const cards = makeInteractiveSeedCards();
      const intents = buildSwapIntents(cards, 'YW-0001', 'YW-0002');
      const plan = planBatch(cards, intents);
      equal(plan.ok, true);
      equal(plan.kind, 'swap');
      equal(plan.operations.length, 2);
      equal(plan.cycles.length, 1);
      equal(plan.cycles[0].length, 2);
      const finalByBiz = new Map(plan.finalCards.map((c) => [c.bizCode, c]));
      equal(finalByBiz.get('YW-0001').alias, '主视觉-夏');
      equal(finalByBiz.get('YW-0002').alias, '主视觉-春');
    },
  },
  {
    name: 'B3 buildSwapIntents 拒绝同卡交换与未知编号',
    fn() {
      const cards = makeInteractiveSeedCards();
      throws(() => buildSwapIntents(cards, 'YW-0001', 'YW-0001'), 'SAME_CARD_SWAP');
      throws(() => buildSwapIntents(cards, 'YW-0001', 'YW-404'), 'UNKNOWN_BIZ_CODE');
    },
  },
  {
    name: 'B4 三卡轮换构成单一 3 环',
    fn() {
      const cards = makeSeedCards(3).map((c, i) => ({ ...c, alias: [`A名`, `B名`, `C名`][i] }));
      const plan = planBatch(cards, buildRotationIntents(cards, 1));
      equal(plan.kind, 'rotation');
      equal(plan.cycles.length, 1);
      equal(plan.cycles[0].length, 3);
      // 方向约定（shift=1）：卡 i 取得卡 i+1 的现别名，环末卡取得首卡别名
      const finalByAlias = new Map(plan.finalCards.map((c) => [c.alias, c.bizCode]));
      equal(finalByAlias.get('A名'), 'YW-0003'); // A名 由环末卡 YW-0003 取得
      const finalByBiz = new Map(plan.finalCards.map((c) => [c.bizCode, c]));
      equal(finalByBiz.get('YW-0001').alias, 'B名');
      equal(finalByBiz.get('YW-0002').alias, 'C名');
      equal(finalByBiz.get('YW-0003').alias, 'A名');
      equal(finalByAlias.get('B名'), 'YW-0001');
    },
  },
  {
    name: 'B5 32 张卡整批轮换：32 条改名、最终别名全唯一、方向正确',
    fn() {
      const cards = makeSeedCards(32);
      const plan = planBatch(cards, buildRotationIntents(cards, 1));
      equal(plan.kind, 'rotation');
      equal(plan.movedCount, 32);
      equal(plan.cycles[0].length, 32);
      equal(new Set(plan.finalCards.map((c) => c.alias)).size, 32);
      const byBiz = new Map(plan.finalCards.map((c) => [c.bizCode, c]));
      equal(byBiz.get('YW-0001').alias, '别名-0002');
      equal(byBiz.get('YW-0031').alias, '别名-0032');
      equal(byBiz.get('YW-0032').alias, '别名-0001');
    },
  },
  {
    name: 'B6 45 张卡整批轮换同样成立',
    fn() {
      const cards = makeSeedCards(45);
      const plan = planBatch(cards, buildRotationIntents(cards, 1));
      equal(plan.movedCount, 45);
      equal(plan.cycles[0].length, 45);
      equal(new Set(plan.finalCards.map((c) => c.alias)).size, 45);
      const byBiz = new Map(plan.finalCards.map((c) => [c.bizCode, c]));
      equal(byBiz.get('YW-0045').alias, '别名-0001');
    },
  },
  {
    name: 'B7 混合批次：两个独立交换环 + 一个普通改名',
    fn() {
      const cards = makeInteractiveSeedCards();
      const intents = [
        ...buildSwapIntents(cards, 'YW-0001', 'YW-0002'),
        ...buildSwapIntents(cards, 'YW-0003', 'YW-0004'),
        { bizCode: 'YW-0005', newAlias: '图标包-新名' },
      ];
      const plan = planBatch(cards, intents);
      equal(plan.ok, true);
      equal(plan.cycles.length, 2);
      equal(plan.movedCount, 5);
      const byBiz = new Map(plan.finalCards.map((c) => [c.bizCode, c]));
      equal(byBiz.get('YW-0001').alias, '主视觉-夏');
      equal(byBiz.get('YW-0003').alias, '横幅-B');
      equal(byBiz.get('YW-0005').alias, '图标包-新名');
    },
  },
  {
    name: 'B8 目标别名等于现别名：识别为 noop，不产生改名操作',
    fn() {
      const cards = makeInteractiveSeedCards();
      const plan = planBatch(cards, [{ bizCode: 'YW-0001', newAlias: '主视觉-春' }]);
      equal(plan.kind, 'noop');
      equal(plan.movedCount, 0);
      equal(plan.noopCount, 1);
      deepEqual(plan.finalCards, cards);
    },
  },
  {
    name: 'B9 别名首尾空白在计划阶段被规范化后参与校验',
    fn() {
      const cards = makeInteractiveSeedCards();
      const plan = planBatch(cards, [{ bizCode: 'YW-0005', newAlias: '  图标包-新名  ' }]);
      equal(plan.operations[0].toAlias, '图标包-新名');
      equal(normalizeAlias('\t横幅-A\n'), '横幅-A');
    },
  },
  {
    name: 'B10 shift=0 轮换等价于全员 noop；shift 取模正确',
    fn() {
      const cards = makeSeedCards(5);
      const plan0 = planBatch(cards, buildRotationIntents(cards, 0));
      equal(plan0.kind, 'noop');
      equal(plan0.movedCount, 0);
      const plan2 = planBatch(cards, buildRotationIntents(cards, 2));
      const byBiz = new Map(plan2.finalCards.map((c) => [c.bizCode, c]));
      equal(byBiz.get('YW-0001').alias, '别名-0003');
      equal(byBiz.get('YW-0004').alias, '别名-0001');
    },
  },

  /* ---------------- C. 边界与冲突（必须在写入前拒绝） ---------------- */
  {
    name: 'C1 空意图数组拒绝（EMPTY_BATCH）',
    fn() {
      throws(() => planBatch(makeSeedCards(4), []), 'EMPTY_BATCH');
    },
  },
  {
    name: 'C2 意图列表或单行非法时拒绝',
    fn() {
      throws(() => planBatch(makeSeedCards(4), null), 'BAD_INTENTS');
      throws(() => planBatch(makeSeedCards(4), [null]), 'BAD_INTENT');
      throws(() => planBatch(makeSeedCards(4), ['x']), 'BAD_INTENT');
    },
  },
  {
    name: 'C3 未知业务编号拒绝（UNKNOWN_BIZ_CODE）',
    fn() {
      const err = throws(() => planBatch(makeSeedCards(4), [{ bizCode: 'YW-9999', newAlias: 'x' }]), 'UNKNOWN_BIZ_CODE');
      equal(err.code, 'UNKNOWN_BIZ_CODE');
    },
  },
  {
    name: 'C4 同一业务编号在批次内出现两次拒绝（DUP_BIZ_IN_BATCH）',
    fn() {
      throws(
        () => planBatch(makeSeedCards(4), [
          { bizCode: 'YW-0001', newAlias: '新名A' },
          { bizCode: 'yw-0001', newAlias: '新名B' },
        ]),
        'DUP_BIZ_IN_BATCH',
      );
    },
  },
  {
    name: 'C5 批次内两张卡申请同一目标别名拒绝（DUP_TARGET_ALIAS）',
    fn() {
      throws(
        () => planBatch(makeSeedCards(4), [
          { bizCode: 'YW-0001', newAlias: '共用名' },
          { bizCode: 'YW-0002', newAlias: '共用名' },
        ]),
        'DUP_TARGET_ALIAS',
      );
    },
  },
  {
    name: 'C6 目标别名被批次外卡片占用拒绝（ALIAS_CONFLICT）并给出双方编号',
    fn() {
      const cards = makeInteractiveSeedCards(); // YW-0003 持有 横幅-A，且不在批次中
      const err = throws(
        () => planBatch(cards, [{ bizCode: 'YW-0001', newAlias: '横幅-A' }]),
        'ALIAS_CONFLICT',
      );
      deepEqual(err.details.holders.sort(), ['YW-0001', 'YW-0003']);
    },
  },
  {
    name: 'C7 链式冲突：C1 取 C2 的名、C2 取 C3 的名而 C3 不动 → 拒绝',
    fn() {
      const cards = makeSeedCards(3); // 别名-0001/2/3
      throws(
        () => planBatch(cards, [
          { bizCode: 'YW-0001', newAlias: '别名-0002' },
          { bizCode: 'YW-0002', newAlias: '别名-0003' }, // 别名-0003 仍被 YW-0003 持有
        ]),
        'ALIAS_CONFLICT',
      );
    },
  },
  {
    name: 'C8 空别名/纯空白别名拒绝（EMPTY_ALIAS）',
    fn() {
      throws(() => normalizeAlias(''), 'EMPTY_ALIAS');
      throws(() => normalizeAlias('   '), 'EMPTY_ALIAS');
      throws(() => planBatch(makeSeedCards(2), [{ bizCode: 'YW-0001', newAlias: '   ' }]), 'EMPTY_ALIAS');
    },
  },
  {
    name: 'C9 超长别名拒绝（ALIAS_TOO_LONG，边界 32 合法 / 33 拒绝）',
    fn() {
      equal(normalizeAlias('中'.repeat(32)).length, 32);
      throws(() => normalizeAlias('中'.repeat(33)), 'ALIAS_TOO_LONG');
      throws(() => planBatch(makeSeedCards(2), [{ bizCode: 'YW-0001', newAlias: 'a'.repeat(33) }]), 'ALIAS_TOO_LONG');
    },
  },
  {
    name: 'C10 含控制字符的别名拒绝（ALIAS_INVALID_CHAR）',
    fn() {
      throws(() => normalizeAlias('坏\n名'), 'ALIAS_INVALID_CHAR');
    },
  },
  {
    name: 'C11 非法批次提交：不开启写事务、台账与状态均不变',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      const before = store.cards();
      throws(() => store.commitBatch([{ bizCode: 'YW-0001', newAlias: '横幅-A' }]), 'ALIAS_CONFLICT');
      equal(store.ledger.committedCount, 0);
      equal(store.ledger.txns.length, 0);
      deepEqual(store.cards(), before);
      equal(store.version, 0);
    },
  },
  {
    name: 'C12 先成功后失败：失败批次不增加事务，已提交状态保持',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      store.commitBatch(buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002'));
      equal(store.ledger.committedCount, 1);
      throws(() => store.commitBatch([{ bizCode: 'YW-0003', newAlias: '主视觉-春' }]), 'ALIAS_CONFLICT');
      equal(store.ledger.committedCount, 1);
      equal(store.searchByAlias('主视觉-春')?.bizCode, 'YW-0002');
    },
  },
  {
    name: 'C13 preview 只校验不落库、不计数',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      const plan = store.preview(buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002'));
      equal(plan.kind, 'swap');
      equal(store.ledger.txns.length, 0);
      equal(store.searchByAlias('主视觉-春')?.bizCode, 'YW-0001');
    },
  },

  /* ---------------- D. 事务提交 / 撤回 / 双入口最终所有者 ---------------- */
  {
    name: 'D1 提交成功：恰好 1 个写事务，事务内含 4*改名数+1 条写语句',
    fn() {
      const store = new CardStore(makeSeedCards(32));
      const result = store.commitBatch(buildRotationIntents(store.cards(), 1), { label: '测试' });
      equal(store.ledger.committedCount, 1);
      equal(result.txnCount, 1);
      equal(result.txnStatements, 4 * 32 + 1);
      equal(store.ledger.txns[0].kind, 'batch_commit');
      equal(store.ledger.txns[0].status, 'committed');
      equal(store.version, 1);
      equal(store.getBatch(result.batchId).status, 'committed');
    },
  },
  {
    name: 'D2 交换提交后两个入口都读到最终所有者',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      const intents = buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002');
      store.commitBatch(intents);
      // 别名入口：名称「主视觉-春」的最终所有者变成 YW-0002（素材组·乙）
      const spring = store.searchByAlias('主视觉-春');
      equal(spring.bizCode, 'YW-0002');
      equal(spring.owner, '素材组·乙');
      const summer = store.searchByAlias('主视觉-夏');
      equal(summer.bizCode, 'YW-0001');
      equal(summer.owner, '素材组·甲');
      // 业务编号入口：两张卡读到的别名已交换
      equal(store.searchByBizCode('YW-0001').alias, '主视觉-夏');
      equal(store.searchByBizCode('YW-0002').alias, '主视觉-春');
      // 全局交叉核验 + 逐意图最终所有者核验
      equal(checkDualEntries(store.cards()).ok, true);
      const ownerChecks = checkFinalOwners(store, intents);
      equal(ownerChecks.every((c) => c.ok), true, JSON.stringify(ownerChecks));
    },
  },
  {
    name: 'D3 撤回最近批次：1 个恢复事务，双入口与初始快照完全一致',
    fn() {
      const cards = makeInteractiveSeedCards();
      const original = cards.map((c) => ({ ...c }));
      const store = new CardStore(cards);
      const committed = store.commitBatch(buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002'));
      const withdrawal = store.withdrawLatest();
      equal(withdrawal.txnId, store.ledger.txns[1].id);
      equal(store.ledger.committedCount, 2);
      equal(store.ledger.txns[1].kind, 'batch_withdraw');
      deepEqual(store.cards(), original);
      equal(checkDualEntries(store.cards()).ok, true);
      equal(store.searchByAlias('主视觉-春')?.bizCode, 'YW-0001');
      equal(store.searchByAlias('主视觉-夏')?.bizCode, 'YW-0002');
      equal(store.getBatch(committed.batchId).status, 'withdrawn');
    },
  },
  {
    name: 'D4 没有可撤回批次时拒绝',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      throws(() => store.withdrawLatest(), 'NO_COMMITTED_BATCH');
    },
  },
  {
    name: 'D5 只能逐级撤回：先撤回后一批不影响前一批结果，再撤回才复原',
    fn() {
      const cards = makeInteractiveSeedCards();
      const original = cards.map((c) => ({ ...c }));
      const store = new CardStore(cards);
      const b1 = store.commitBatch(buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002'));
      const b2 = store.commitBatch([{ bizCode: 'YW-0003', newAlias: '横幅-A-改' }]);
      // 直接撤回 B1 被拒绝（后面还有 B2）
      throws(() => store.withdrawBatch(b1.batchId), 'BATCH_NOT_LATEST');
      // 撤回 B2：回到 B1 提交后的交换态
      store.withdrawBatch(b2.batchId);
      equal(store.searchByAlias('主视觉-春')?.bizCode, 'YW-0002');
      equal(store.searchByBizCode('YW-0003').alias, '横幅-A');
      // 重复撤回 B2 被拒绝
      throws(() => store.withdrawBatch(b2.batchId), 'BATCH_NOT_WITHDRAWABLE');
      // 再撤回 B1：完全复原
      store.withdrawBatch(b1.batchId);
      deepEqual(store.cards(), original);
      equal(store.ledger.committedCount, 4); // 2 提交 + 2 撤回
    },
  },
  {
    name: 'D6 未知批次撤回拒绝',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      throws(() => store.withdrawBatch('BATCH-9999'), 'UNKNOWN_BATCH');
    },
  },
  {
    name: 'D7 订阅者在提交与撤回后各收到一次通知',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      let notifications = 0;
      const unsubscribe = store.subscribe(() => { notifications += 1; });
      store.commitBatch(buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002'));
      equal(notifications, 1);
      store.withdrawLatest();
      equal(notifications, 2);
      unsubscribe();
      store.commitBatch([{ bizCode: 'YW-0005', newAlias: '图标包-新名' }]);
      equal(notifications, 2);
    },
  },
  {
    name: 'D8 存储返回的卡片快照与内部状态隔离',
    fn() {
      const store = new CardStore(makeInteractiveSeedCards());
      const snapshot = store.cards();
      snapshot[0].alias = '被外部篡改';
      equal(store.searchByBizCode('YW-0001').alias, '主视觉-春');
    },
  },

  /* ---------------- E. 题面原始验收数字与场景 ---------------- */
  {
    name: 'E1 旧实现对照仿真：32 卡改名+回退真实执行并记录 129 个写事务',
    fn() {
      const legacy = runLegacyRoundTrip(32);
      equal(legacy.totalTxns, LEGACY_RECORDED_TXNS_N32);
      equal(legacy.totalTxns, 129);
      equal(legacy.writeLog.length, 129);
      deepEqual(legacy.breakdown, { renameTxns: 64, rollbackTxns: 64, batchTxns: 1, total: 129 });
      ok(legacy.writeLog.every((t) => t.status === 'committed'), '旧日志每条都是自动提交的写事务');
      equal(legacy.restored, true);
      equal(legacy.finalAliasIndexSize, 32);
      equal(legacyRoundTripTxnCount(32), 129);
    },
  },
  {
    name: 'E2 旧模型规模公式：45 卡整轮为 45*4+1=181（随卡数线性增长）',
    fn() {
      equal(legacyRoundTripTxnCount(45), 181);
      equal(runLegacyRoundTrip(45).totalTxns, 181);
    },
  },
  {
    name: 'E3 验收一演练（32 卡改名+回退）：新引擎仅 2 事务，双入口全程一致',
    fn() {
      const drill = runConsistencyDrill(32);
      equal(drill.n, 32);
      equal(drill.legacy.totalTxns, 129);
      equal(drill.commitTxns, 1);
      equal(drill.withdrawTxns, 1);
      equal(drill.newTotalTxns, 2);
      equal(drill.ledger.committed, 2);
      equal(drill.afterCommit.ok, true, '提交后双入口必须一致');
      equal(drill.afterCommit.checked, 32);
      equal(drill.allFinalOwnersCorrect, true, '每个改名意图的最终所有者都要对');
      equal(drill.afterWithdraw.ok, true, '撤回后双入口必须一致');
      equal(drill.restored, true, '撤回后必须与初始快照逐卡相等');
    },
  },
  {
    name: 'E4 验收一方向核对：轮换环首尾名称的最终所有者',
    fn() {
      const drill = runConsistencyDrill(32);
      const byBiz = new Map(drill.finalOwners.map((c) => [c.bizCode, c]));
      equal(byBiz.get('YW-0001').name, '别名-0002');
      equal(byBiz.get('YW-0001').ok, true);
      equal(byBiz.get('YW-0032').name, '别名-0001'); // 环闭合：首张卡的名归最后一张卡
      equal(byBiz.get('YW-0032').expectedOwner, '素材组·辛'); // 32 % 8 == 0 → 池末位
      equal(byBiz.get('YW-0032').aliasEntryOwner, '素材组·辛');
    },
  },
  {
    name: 'E5 验收二：32 卡三阶段合计恰好 3 个写事务，满足 ≤4 预算',
    fn() {
      const drill = runThreePhaseDrill(32);
      equal(drill.totalTxns, 3);
      equal(drill.budget, TX_BUDGET_THREE_PHASE);
      equal(drill.budget, 4);
      equal(drill.withinBudget, true);
      equal(drill.exactExpected, true);
      deepEqual(drill.phases.map((p) => p.txnsAdded), [1, 1, 1]);
      deepEqual(drill.ledgerTxnKinds.map((t) => t.kind), ['batch_commit', 'batch_withdraw', 'batch_commit']);
      equal(drill.phases[0].dualEntriesOk, true);
      equal(drill.restoredAfterPhase2, true);
      equal(drill.phases[1].restoredToOriginal, true);
      equal(drill.finalCorrect, true);
      equal(drill.dualEntriesAllOk, true);
    },
  },
  {
    name: 'E6 验收二扩为 45 张：三阶段同样验收（合计 3 ≤ 4，结果正确）',
    fn() {
      const drill = runThreePhaseDrill(45);
      equal(drill.totalTxns, 3);
      equal(drill.withinBudget, true);
      equal(drill.restoredAfterPhase2, true);
      equal(drill.finalCorrect, true);
      equal(drill.dualEntriesAllOk, true);
      equal(drill.phases[0].movedCount, 45);
      equal(drill.phases[2].movedCount, 45);
    },
  },
  {
    name: 'E7 事务预算与卡数无关：32/45/1000 三阶段均为 3 个事务',
    fn() {
      const report = benchmarkThreePhase([32, 45, 1000]);
      for (const row of report) {
        equal(row.totalTxns, 3, `n=${row.n} 事务数应为 3`);
        equal(row.withinBudget, true, `n=${row.n} 应在 4 预算内`);
      }
      equal(report[0].n, 32);
      equal(report[1].n, 45);
    },
  },
  {
    name: 'E8 内置自检全部通过（页面自检与本套测试同一核心）',
    fn() {
      const selfCheck = runBuiltinSelfCheck();
      equal(selfCheck.ok, true, `自检失败项：${selfCheck.checks.filter((c) => !c.ok).map((c) => c.name).join('；')}`);
      ok(selfCheck.checks.length >= 8, '自检项数量应足够');
    },
  },
  {
    name: 'E9 应用标题常量存在且为中文入口名',
    fn() {
      ok(APP_TITLE.includes('素材卡'));
    },
  },

  /* ---------------- F. 前端性能（真实测量 + 宽松阈值） ---------------- */
  {
    name: 'F1 45 张三阶段演练耗时在宽松阈值内（<500ms）',
    fn() {
      const drill = runThreePhaseDrill(45);
      ok(Number.isFinite(drill.elapsedMs) && drill.elapsedMs >= 0, '计时字段应为非负数字');
      ok(drill.elapsedMs < 500, `45 卡演练耗时 ${drill.elapsedMs}ms 超出宽松阈值 500ms`);
    },
  },
  {
    name: 'F2 1000 张三阶段演练仍为 3 事务且 <2000ms',
    fn() {
      const drill = runThreePhaseDrill(1000);
      equal(drill.totalTxns, 3);
      equal(drill.finalCorrect, true);
      ok(drill.elapsedMs < 2000, `1000 卡演练耗时 ${drill.elapsedMs}ms`);
    },
  },
  {
    name: 'F3 5000 张卡别名入口全量检索 5000 次：全部命中且 <200ms',
    fn() {
      const bench = benchmarkSearch(5000, 'alias');
      equal(bench.searches, 5000);
      equal(bench.hits, 5000);
      ok(bench.elapsedMs < 200, `检索基准耗时 ${bench.elapsedMs}ms 超出阈值`);
    },
  },
  {
    name: 'F4 5000 张卡业务编号入口全量检索同样正确且快速',
    fn() {
      const bench = benchmarkSearch(5000, 'biz');
      equal(bench.hits, 5000);
      ok(bench.elapsedMs < 200, `编号检索基准耗时 ${bench.elapsedMs}ms`);
    },
  },
  {
    name: 'F5 规模基准表返回各规模真实耗时与语句数（事务数恒定）',
    fn() {
      const report = benchmarkThreePhase([32, 45, 1000, 5000]);
      equal(report.length, 4);
      for (const row of report) {
        equal(row.totalTxns, 3);
        ok(row.statements > 0, '事务内写语句应被计数');
        ok(Number.isFinite(row.elapsedMs) && row.elapsedMs >= 0);
      }
      // 5000 卡三阶段的事务内语句量约为 3 阶段中两次轮换提交 + 一次撤回
      // （每次轮换提交 4N+1 条语句；撤回 4 条），仅校验量级随 N 增长。
      const big = report.find((r) => r.n === 5000);
      const small = report.find((r) => r.n === 32);
      ok(big.statements > small.statements, '语句工作量应随卡数增长，而事务数不增长');
    },
  },
];

export function runCases(onProgress) {
  const results = [];
  for (const testCase of cases) {
    try {
      testCase.fn();
      results.push({ name: testCase.name, ok: true });
      if (onProgress) onProgress({ name: testCase.name, ok: true });
    } catch (error) {
      results.push({ name: testCase.name, ok: false, error: error && error.message ? error.message : String(error) });
      if (onProgress) onProgress({ name: testCase.name, ok: false, error });
    }
  }
  return results;
}

export { BatchValidationError };
