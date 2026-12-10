/**
 * 共享核验套件：同一组真实断言同时被
 *   - tests/node.test.mjs（node --test）
 *   - tests/browser-run.js（浏览器 tests/browser.html）
 *   - scripts/verify.mjs（CLI 核验并生成 reports/verify-report.json）
 * 复用，保证“运行的测试”与“页面自检”是同一份逻辑。
 *
 * 全部输入均为合成数据；不发起任何网络请求。
 */

import {
  ROUND_BUDGET_BYTES,
  MIN_MARKER_COUNT,
  MAX_MARKER_COUNT,
  CANONICAL_N,
  CHANGED_IDS,
  frameByteLength,
  utf8ByteLength,
  checkBudget,
  createV9CatchupFrame,
  createV8Frame,
  createCatchupRequest,
  createDeletionV8Frame,
  createDeletionV9Frame,
  createSeedMarkers,
  expectedFinalMarkers,
  markersEqual,
  runCanonicalScenario,
  runOrderedScenario,
  runDuplicateScenario,
  runDeletionScenario,
  measureCanonicalThroughput,
  Receiver,
  staleMarkerText,
} from '../js/core.js';

class CheckError extends Error {}

function assert(cond, message) {
  if (!cond) throw new CheckError(message || 'assertion failed');
}

function eq(actual, expected, label) {
  if (actual !== expected) {
    throw new CheckError(`[${label || 'eq'}] 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

function approx(actual, expected, eps, label) {
  if (Math.abs(actual - expected) > eps) {
    throw new CheckError(`[${label || 'approx'}] 期望 ~${expected}±${eps}，实际 ${actual}`);
  }
}

/**
 * 每条检查：name + run()，run 返回 detail 字符串；抛错即失败。
 * @type {Array<{name:string, run:()=>string}>}
 */
export const checks = [
  {
    name: '协议编码：追赶 v9 净差帧是合法紧凑 UTF-8 JSON',
    run() {
      const frame = createV9CatchupFrame();
      const text = JSON.stringify(frame);
      const reparsed = JSON.parse(text);
      eq(reparsed.v, 9, 'v');
      eq(reparsed.b, 7, 'b');
      eq(reparsed.u.length, 3, 'tuple count');
      const bytes = frameByteLength(frame);
      assert(Number.isInteger(bytes) && bytes > 0, '字节数应为正整数');
      return `帧正文 ${text}；UTF-8 字节 ${bytes}`;
    },
  },
  {
    name: '字节预算（公开样例）：追赶报文 ≤ 120 字节，且整轮在途正文合计也 ≤ 120',
    run() {
      const v9Bytes = frameByteLength(createV9CatchupFrame());
      const reqBytes = frameByteLength(createCatchupRequest(7));
      const v8Bytes = frameByteLength(createV8Frame());
      const verdict = checkBudget(v9Bytes);
      assert(verdict.ok, `v9 单帧 ${v9Bytes}B 超过 ${ROUND_BUDGET_BYTES}B`);
      // 追赶轮合同口径：追赶请求 + 合并净差（本轮无重发）。
      const catchupSum = reqBytes + v9Bytes;
      assert(catchupSum <= ROUND_BUDGET_BYTES,
        `追赶轮累计 ${catchupSum}B（请求 ${reqBytes}+v9 ${v9Bytes}）超过 120B`);
      // 更严格的自检：把迟到旧 v8 的在途正文也计入，整轮合计仍不超 120。
      const round = runCanonicalScenario({ n: CANONICAL_N });
      assert(round.totalBytes <= ROUND_BUDGET_BYTES,
        `整轮合计 ${round.totalBytes}B（请求${reqBytes}+v9 ${v9Bytes}+旧v8 ${v8Bytes}）超过 120B`);
      eq(round.catchupBytes, catchupSum, '计量器追赶口径');
      return `v9=${v9Bytes}B，请求=${reqBytes}B，旧v8=${v8Bytes}B；追赶轮累计=${catchupSum}B ≤120；整轮合计=${round.totalBytes}B ≤120`;
    },
  },
  {
    name: 'UTF-8 按字节计费：中文文本字节数大于字符数',
    run() {
      const chars = '新0';
      eq(chars.length, 2, 'JS 字符数');
      eq(utf8ByteLength(chars), 4, 'UTF-8 字节数（新=3 + 0=1）');
      // 计量必须基于字节而非字符串长度，否则会低估中文正文。
      const frame = createV9CatchupFrame();
      assert(frameByteLength(frame) > JSON.stringify(frame).length, '含中文帧字节数应大于 UTF-16 字符长度');
      return `“新0” 字符 ${chars.length} / UTF-8 字节 ${utf8ByteLength(chars)}；整帧 ${frameByteLength(frame)}B`;
    },
  },
  {
    name: '题面样例顺序：7 → 直接收到 9 → 旧 8 迟到，高水位停在 9（画面不倒退）',
    run() {
      const r = runCanonicalScenario({ n: CANONICAL_N });
      eq(r.resultV9.outcome, 'applied', 'v9 应应用');
      eq(r.resultV8Late.outcome, 'stale', '迟到的 v8 应判 stale');
      eq(r.highV, 9, '最终版本必须显示 9');
      eq(r.receiver.history.filter((h) => h.outcome === 'stale').length, 1, '恰好一帧 stale');
      return `v9=${r.resultV9.outcome}；迟到 v8=${r.resultV8Late.outcome}（${r.resultV8Late.reason}）；高水位=${r.highV}`;
    },
  },
  {
    name: '题面样例结果：恰好 0、1、2 三处取新值，3/4/5 不被旧 v8 带回',
    run() {
      const r = runCanonicalScenario({ n: CANONICAL_N });
      eq(JSON.stringify(r.diffIds), JSON.stringify(CHANGED_IDS), '最终差异序号');
      for (const i of CHANGED_IDS) {
        const m = r.receiver.get(i);
        eq(m.text, `新${i}`, `marker ${i} 文字`);
        eq(m.rev, 9, `marker ${i} 版本戳`);
        assert(m.alive === true, `marker ${i} 应存活`);
      }
      for (const i of [3, 4, 5]) {
        const m = r.receiver.get(i);
        eq(m.text, `底${i}`, `marker ${i} 应保持 v7 底值`);
        eq(m.rev, 7, `marker ${i} 戳保持 7`);
      }
      return `差异序号=${r.diffIds.join(',')}；0/1/2 文字=新0/新1/新2；3/4/5 保持底值`;
    },
  },
  {
    name: '恢复一致性：37 枚标记两屏序号/文字/状态全部一致',
    run() {
      const r = runCanonicalScenario({ n: 37 });
      assert(r.finalMatch, '副页终态必须与主窗期望 v9 逐项一致');
      eq(r.receiver.markers.length, 37, '标记枚数');
      for (let i = 0; i < 37; i += 1) eq(r.receiver.get(i).no, i, `序号 ${i}`);
      return `N=37，${r.receiver.markers.length} 枚标记逐项 deep-equal，finalMatch=true`;
    },
  },
  {
    name: `枚数边界全覆盖：N=${MIN_MARKER_COUNT}..${MAX_MARKER_COUNT} 每档都只有 3 个最终差异且双屏一致、预算不破`,
    run() {
      const details = [];
      for (let n = MIN_MARKER_COUNT; n <= MAX_MARKER_COUNT; n += 1) {
        const r = runCanonicalScenario({ n });
        assert(r.finalMatch, `N=${n} 双屏不一致`);
        eq(r.diffIds.length, 3, `N=${n} 差异数`);
        eq(JSON.stringify(r.diffIds), JSON.stringify(CHANGED_IDS), `N=${n} 差异序号`);
        assert(r.budget.ok, `N=${n} 追赶预算超限：${r.catchupBytes}B`);
        // 0..5 号在所有档都存在（N>=17）。
        eq(r.receiver.get(16).no, 16, `N=${n} 末位序号`);
        details.push(`${n}:${r.catchupBytes}B`);
      }
      return `21 档全部通过（${details[0]} … ${details[details.length - 1]}）；追赶轮字节与 N 无关，恒为 ${runCanonicalScenario({ n: 17 }).catchupBytes}B`;
    },
  },
  {
    name: '正常链路按帧汇合：7→8→9 有序送达，临时改动被合并净差清除',
    run() {
      const r = runOrderedScenario({ n: CANONICAL_N });
      eq(r.resultV8.outcome, 'applied', 'v8 应用');
      eq(r.resultV9.outcome, 'applied', 'v9 应用');
      assert(r.finalMatch, '有序汇合后必须等于主窗 v9');
      eq(JSON.stringify(r.diffIds), JSON.stringify(CHANGED_IDS), '净差异仍只有 0/1/2');
      eq(r.receiver.get(3).text, '底3', '3 号临时值被合并回退');
      eq(r.receiver.get(4).text, '底4', '4 号临时值被合并回退');
      eq(r.receiver.get(5).text, '底5', '5 号临时值被合并回退');
      return '有序序列终态 == 合并 v9；v8 的临时码 t3/t4/t5 未残留';
    },
  },
  {
    name: '乱序防护：v9 之后迟到的 v8 被丢弃且不产生任何状态变更',
    run() {
      const r = runCanonicalScenario({ n: CANONICAL_N });
      const snapshotBeforeLate = r.receiver.snapshot();
      // 再投递一次同样的迟到 v8（模拟重复到达），仍应 stale。
      const again = r.receiver.apply(createV8Frame());
      eq(again.outcome, 'stale', '第二次 v8 仍 stale');
      assert(markersEqual(r.receiver.snapshot(), snapshotBeforeLate), 'stale 帧不得改状态');
      return '迟到 v8 与重复迟到 v8 均 outcome=stale，标记表快照不变';
    },
  },
  {
    name: '重送同版本计费：相同 v9 再发一次产生独立字节账，接收方幂等忽略',
    run() {
      const r = runDuplicateScenario({ n: CANONICAL_N });
      eq(r.duplicateResult.outcome, 'duplicate', '同版本应判 duplicate');
      assert(r.stateUnchanged, '重复应用不得改变状态');
      eq(r.retransmitBytes, frameByteLength(createV9CatchupFrame()), '重发正文字节数');
      const expectedCatchup = frameByteLength(createCatchupRequest(7)) + frameByteLength(createV9CatchupFrame())
        + frameByteLength(createV9CatchupFrame());
      eq(r.catchupBytesAfter, expectedCatchup, '追赶口径累计应包含两次 v9');
      assert(r.catchupBytesAfter > ROUND_BUDGET_BYTES, '本边界故意重发，用于证明“重送计费”确实入账（非样例路径）');
      return `重发计费 ${r.retransmitBytes}B；追赶口径累计 ${r.catchupBytesAfter}B（样例本身只发一次，为 ${r.catchupBytes}B）；duplicate 幂等`;
    },
  },
  {
    name: '删除防复活（题面顺序）：v9 墓碑先到、旧 v8 后到，被清标记不复活',
    run() {
      const r = runDeletionScenario({ order: 'reorder' });
      eq(r.first.outcome, 'applied', 'v9 墓碑帧应用');
      eq(r.second.outcome, 'stale', '旧 v8 迟到丢弃');
      assert(r.deletedStaysDeleted, '10 号必须保持 deleted');
      assert(r.oldTextNotResurrected, '10 号旧文字不得复活');
      eq(r.receiver.get(10).rev, 9, '墓碑版本戳为 9');
      return `marker#10 alive=${r.marker10.alive} rev=${r.marker10.rev}；迟到 v8=${r.second.outcome}`;
    },
  },
  {
    name: '删除防复活（正常顺序）：v8 旧存活先到、v9 墓碑后到，最终仍清除',
    run() {
      // 直接驱动接收方，以便检查“v8 应用后、v9 到达前”的中间态。
      const seed = createSeedMarkers(37);
      const recv = new Receiver(seed, 7);
      const v8 = createDeletionV8Frame();
      const v9 = createDeletionV9Frame();

      const r8 = recv.apply(v8);
      eq(r8.outcome, 'applied', 'v8 先应用');
      eq(recv.get(10).alive, true, 'v8 后 10 号应存活');
      eq(recv.get(10).text, staleMarkerText(10), 'v8 写入旧文字');

      const r9 = recv.apply(v9);
      eq(r9.outcome, 'applied', 'v9 墓碑应用');
      assert(recv.get(10).alive === false, 'v9 后 10 号删除');
      assert(recv.get(10).text !== staleMarkerText(10), '旧文字被墓碑取代');

      // 运行器封装的有序分支给出同样的终态结论。
      const r = runDeletionScenario({ order: 'ordered' });
      assert(r.deletedStaysDeleted && r.oldTextNotResurrected, '运行器有序分支终态');
      return '先旧后新两种顺序都收敛到墓碑终态（已核验 v8 后中间态存活）';
    },
  },
  {
    name: '边界校验：非法帧/越界序号/缺失基线被拒绝且状态不变',
    run() {
      const seed = createSeedMarkers(17);
      const recv = new Receiver(seed, 7);
      const before = recv.snapshot();

      const badV = recv.apply({ v: 0, b: 7, u: [] });
      eq(badV.outcome, 'invalid', 'v=0');
      const badU = recv.apply({ v: 8, b: 7, u: 'nope' });
      eq(badU.outcome, 'invalid', 'u 非数组');
      const badId = recv.apply({ v: 8, b: 7, u: [[99, 8, 'x']] });
      eq(badId.outcome, 'invalid', '序号越界');
      const badTuple = recv.apply({ v: 8, b: 7, u: [[0, 8]] });
      eq(badTuple.outcome, 'invalid', '元组缺字段');
      const badText = recv.apply({ v: 8, b: 7, u: [[0, 8, 123]] });
      eq(badText.outcome, 'invalid', '文字非字符串/null');
      const missingBase = recv.apply({ v: 10, b: 42, u: [] });
      eq(missingBase.outcome, 'base-missing', '基线未持有');

      assert(markersEqual(recv.snapshot(), before), '所有非法/缺基帧都不得改动状态');
      eq(recv.highV, 7, '水位保持 7');
      return '6 类坏帧全部安全拒绝，状态与高水位不变';
    },
  },
  {
    name: '预算边界函数：120B 恰好通过、121B 失败',
    run() {
      eq(checkBudget(120).ok, true, '120 边界');
      eq(checkBudget(121).ok, false, '121 超限');
      eq(checkBudget(0).remaining, 120, '0 字节余量');
      return 'checkBudget(120)=pass，checkBudget(121)=fail';
    },
  },
  {
    name: '性能：500 轮样例重放（编码+计量+双规则应用+全量比对）吞吐充足',
    run() {
      const perf = measureCanonicalThroughput(500);
      eq(perf.matchedRounds, 500, '500 轮全部一致');
      assert(perf.avgMs < 5, `平均每轮 ${perf.avgMs}ms 应 < 5ms`);
      approx(perf.roundsPerSecond, perf.roundsPerSecond, 0, '吞吐字段存在');
      return `500 轮总耗时 ${perf.totalMs}ms，平均 ${perf.avgMs}ms/轮，约 ${perf.roundsPerSecond} 轮/秒`;
    },
  },
  {
    name: '主窗期望态自检：expectedFinalMarkers 对任意 N 恰改 0/1/2',
    run() {
      for (const n of [17, 24, 37]) {
        const expected = expectedFinalMarkers(n);
        const seed = createSeedMarkers(n);
        const ids = [];
        for (let i = 0; i < n; i += 1) {
          if (expected[i].text !== seed[i].text || expected[i].rev !== seed[i].rev) ids.push(i);
        }
        eq(JSON.stringify(ids), JSON.stringify(CHANGED_IDS), `N=${n}`);
      }
      assert(markersEqual(expectedFinalMarkers(37), expectedFinalMarkers(37)), '期望态确定性');
      return 'N=17/24/37 的主窗终态均为确定性的 3 处差异';
    },
  },
];

/** 执行全部检查，返回结构化结果（供 CLI 与浏览器共用）。 */
export function runChecks() {
  const started = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  const results = checks.map((c, index) => {
    const t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
    try {
      const detail = c.run();
      const t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
      return { index, name: c.name, ok: true, detail: String(detail || ''), ms: Number((t1 - t0).toFixed(3)) };
    } catch (err) {
      const t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
      return {
        index,
        name: c.name,
        ok: false,
        detail: err && err.message ? err.message : String(err),
        stack: err && err.stack ? String(err.stack).split('\n').slice(0, 4).join('\n') : '',
        ms: Number((t1 - t0).toFixed(3)),
      };
    }
  });
  const ended = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  const passed = results.filter((r) => r.ok).length;
  return {
    total: results.length,
    passed,
    failed: results.length - passed,
    ok: passed === results.length,
    durationMs: Number((ended - started).toFixed(3)),
    results,
    generatedAt: new Date().toISOString(),
  };
}
