// 共享测试套件：Node（tests/run-node.mjs）与浏览器（tests/browser.html）运行同一份用例。
// 全部输入为本地合成数据，仅访问 localhost / 文件内模块。

import { SubtitleByteStream, StreamClosedError, ByteConflictError } from '../src/receiver.js';
import { OracleStream } from '../src/oracle.js';
import {
  SAMPLE_TEXT,
  buildText,
  splitIntoSegments,
  planDeliveries,
  planInOrder,
  handcraftedScenarios,
  mulberry32,
} from '../src/scenarios.js';

const enc = new TextEncoder();

export function createHarness() {
  const results = [];
  let current = null;

  function test(name, fn) {
    current = { name, passes: 0, failures: [] };
    try {
      fn();
    } catch (err) {
      current.failures.push(err && err.stack ? err.stack : String(err));
    }
    results.push(current);
  }

  function check(cond, message) {
    if (cond) current.passes++;
    else throw new Error(message || 'check failed');
  }
  function eq(actual, expected, message) {
    const ok = actual === expected;
    if (ok) current.passes++;
    else throw new Error(`${message || 'eq'}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
  function ok(fn, errorType, message) {
    let threw = null;
    try { fn(); } catch (e) { threw = e; }
    if (threw && (!errorType || threw instanceof errorType)) current.passes++;
    else throw new Error(message || `expected ${errorType ? errorType.name : 'an error'}, got ${threw}`);
  }

  return { test, check, eq, ok, results };
}

export async function runAll(report) {
  const { test, check, eq, ok, results } = createHarness();

  // ---------- 1. 手工边界场景 ----------
  for (const sc of handcraftedScenarios()) {
    test(sc.id, () => {
      const recv = new SubtitleByteStream();
      const oracle = new OracleStream();
      const fullBytes = enc.encode(sc.full);
      const deliverBytes = sc.truncateBytes ? fullBytes.subarray(0, fullBytes.length - sc.truncateBytes) : fullBytes;

      for (const step of sc.steps) {
        if (step.conflict) {
          ok(() => recv.ingest(step.offset, step.bytes), ByteConflictError, '冲突重传必须抛 ByteConflictError');
          ok(() => oracle.ingest(step.offset, step.bytes), Error, 'oracle 也应拒绝冲突字节');
          continue;
        }
        recv.ingest(step.offset, step.bytes);
        oracle.ingest(step.offset, step.bytes);

        // 连接未关：已发布文本必须是“原文从起点开始的连续完整码点前缀”
        const ref = new TextDecoder();
        const cut = completePrefixOf(deliverBytes, recv.frontier);
        const expectedText = ref.decode(deliverBytes.subarray(0, cut));
        eq(recv.text, expectedText, `${sc.id} @${step.label}: 屏幕文字偏离连续原文`);
        eq(recv.text, oracle.text, `${sc.id} @${step.label}: 与参考实现不一致`);
        // 不完整尾在连接未关时绝不能出现替换符
        check(!recv.text.includes('�'), `${sc.id} @${step.label}: 连接未关不应出现 U+FFFD`);
        check(recv.maxGapBytes <= 6, `${sc.id}: 缺口超过 6 字节 (${recv.maxGapBytes})`);
      }

      if (sc.closeBeforeExtra) {
        recv.close();
        ok(() => recv.ingest(sc.extra.offset, sc.extra.bytes), StreamClosedError, '关闭后 ingest 必须报错');
      } else {
        const finalText = recv.close();
        oracle.close();
        const want = sc.expectAfterClose ?? sc.full;
        eq(finalText, want, `${sc.id}: 关闭后文本不符`);
        eq(oracle.text, finalText, `${sc.id}: 关闭后与 oracle 不符`);
      }

      if (sc.expectDuplicateBytes !== undefined) {
        eq(recv.duplicateBytes, sc.expectDuplicateBytes, `${sc.id}: 重复字节统计错误`);
      }
      if (sc.expectGap !== undefined) {
        eq(recv.maxGapBytes, sc.expectGap, `${sc.id}: 最大缺口统计错误`);
      }
      if (sc.expectPendingPeak !== undefined) {
        eq(recv.maxPendingUniqueBytes, sc.expectPendingPeak, `${sc.id}: 待发布唯一字节峰值错误`);
      }
    });
  }

  // ---------- 2. 32 段 / 45 段回放（题面指定规模） ----------
  for (const count of [32, 45]) {
    test(`replay-${count}-segments`, () => {
      const rng = mulberry32(1000 + count);
      const data = enc.encode(SAMPLE_TEXT);
      const segments = splitIntoSegments(data, count, rng);
      eq(segments.length, count, '片段数');

      const { steps, sawReorder, sawDup, sawPrefix } = planDeliveries(segments, { seed: 2000 + count });
      check(sawReorder, '回放必须包含后半段先到');
      check(sawDup, '回放必须包含重传');
      check(sawPrefix, '回放必须包含前缀重传');

      const recv = new SubtitleByteStream();
      const oracle = new OracleStream();
      for (const step of steps) {
        recv.ingest(step.offset, step.bytes);
        oracle.ingest(step.offset, step.bytes);
        check(recv.maxGapBytes <= 6, `缺口超 6：${recv.maxGapBytes}`);
        const cut = completePrefixOf(data, recv.frontier);
        eq(recv.text, new TextDecoder().decode(data.subarray(0, cut)), '中途文本必须连续完整');
        eq(recv.text, oracle.text, '与 oracle 不一致');
        check(recv.pendingUniqueBytes <= 12, '待发布唯一字节超过 12');
      }
      eq(recv.close(), SAMPLE_TEXT, '最终文本与原文不一致');
      eq(oracle.close(), SAMPLE_TEXT, 'oracle 最终文本不一致');
      check(recv.maxPendingUniqueBytes <= 12,
        `待发布唯一字节峰值 ${recv.maxPendingUniqueBytes} > 12`);
      check(recv.duplicateBytes > 0, '重传字节应被计为重复且未再次发布');
    });
  }

  // ---------- 3. 顺序交付正常路径 ----------
  test('in-order-with-retransmits', () => {
    const rng = mulberry32(42);
    const data = enc.encode(SAMPLE_TEXT);
    const segments = splitIntoSegments(data, 20, rng);
    const { steps, sawDup } = planInOrder(segments);
    check(sawDup, '应包含整段重传');
    const recv = new SubtitleByteStream();
    const oracle = new OracleStream();
    for (const step of steps) {
      recv.ingest(step.offset, step.bytes);
      oracle.ingest(step.offset, step.bytes);
      eq(recv.text, oracle.text, '顺序路径与 oracle 不一致');
    }
    eq(recv.close(), SAMPLE_TEXT);
    eq(oracle.close(), SAMPLE_TEXT);
  });

  // ---------- 4. 随机模糊测试：混合字符 + 乱序 + 重传 ----------
  test('fuzz-60-plans', () => {
    for (let seed = 1; seed <= 60; seed++) {
      const rng = mulberry32(seed * 97);
      const text = buildText(120 + (seed % 50), rng);
      const data = enc.encode(text);
      const count = Math.min(40, 8 + (seed % 25));
      const segments = splitIntoSegments(data, count, rng);
      const { steps } = planDeliveries(segments, { seed: seed * 31, reorderRate: 0.5, dupRate: 0.4 });

      const recv = new SubtitleByteStream();
      const oracle = new OracleStream();
      for (const step of steps) {
        recv.ingest(step.offset, step.bytes);
        oracle.ingest(step.offset, step.bytes);
        check(recv.maxGapBytes <= 6, `seed ${seed}: 缺口超 6`);
        const cut = completePrefixOf(data, recv.frontier);
        eq(recv.text, new TextDecoder().decode(data.subarray(0, cut)), `seed ${seed}: 前缀不变量破坏`);
        eq(recv.text, oracle.text, `seed ${seed}: oracle 分歧`);
        check(!recv.text.includes('�'), `seed ${seed}: 连接未关出现替换符`);
        check(recv.pendingUniqueBytes <= 12, `seed ${seed}: 待发布唯一字节超 12`);
      }
      eq(recv.close(), text, `seed ${seed}: 最终文本不符`);
      eq(oracle.close(), text, `seed ${seed}: oracle 最终不符`);
    }
  });

  // ---------- 5. 性能：200KB、2000 片段的重组吞吐与峰值 ----------
  test('performance-200kb', () => {
    const rng = mulberry32(9);
    const data = enc.encode(buildText(60000, rng));
    const segments = splitIntoSegments(data, 2000, rng);
    const { steps } = planDeliveries(segments, { seed: 11, reorderRate: 0.3, dupRate: 0.2 });
    const recv = new SubtitleByteStream();
    const t0 = performanceNow();
    for (const step of steps) recv.ingest(step.offset, step.bytes);
    const elapsedMs = performanceNow() - t0;
    eq(recv.close(), new TextDecoder().decode(data), '性能用例最终文本不符');
    check(recv.maxGapBytes <= 6, '性能用例缺口超 6');
    check(recv.maxPendingUniqueBytes <= 12, `性能用例峰值 ${recv.maxPendingUniqueBytes}`);
    const mbPerSec = (data.length / 1048576) / (elapsedMs / 1000);
    check(elapsedMs < 3000, `重组耗时过长：${elapsedMs.toFixed(1)}ms`);
    check(mbPerSec > 1, `吞吐过低：${mbPerSec.toFixed(2)} MiB/s`);
    reportPerformance({ bytes: data.length, steps: steps.length, elapsedMs, mbPerSec, peak: recv.maxPendingUniqueBytes });
  });

  // ---------- 6. 回调不重复发布 ----------
  test('callback-publishes-each-char-once', () => {
    const rng = mulberry32(3);
    const data = enc.encode(SAMPLE_TEXT);
    const segments = splitIntoSegments(data, 15, rng);
    const { steps } = planDeliveries(segments, { seed: 55 });
    let collected = '';
    const recv = new SubtitleByteStream((piece) => { collected += piece; });
    for (const step of steps) recv.ingest(step.offset, step.bytes);
    recv.close();
    eq(collected, SAMPLE_TEXT, '回调拼接结果必须恰好等于原文，重复区未被再次发布');
  });

  report(results);
  return results;
}

// 复用 src/utf8.js 的边界判定，避免测试与实现循环依赖这里做本地等价实现
function completePrefixOf(bytes, frontier) {
  let i = 0;
  const len = Math.min(frontier, bytes.length);
  while (i < len) {
    const b0 = bytes[i];
    let n;
    if (b0 < 0x80) n = 1;
    else if ((b0 & 0xe0) === 0xc0) n = 2;
    else if ((b0 & 0xf0) === 0xe0) n = 3;
    else if ((b0 & 0xf8) === 0xf0) n = 4;
    else return i;
    if (i + n > len) return i;
    let good = true;
    for (let k = 1; k < n; k++) if ((bytes[i + k] & 0xc0) !== 0x80) good = false;
    if (!good) return i;
    i += n;
  }
  return i;
}

let perfReport = null;
function reportPerformance(p) { perfReport = p; }
export function getPerformanceReport() { return perfReport; }
function performanceNow() {
  if (typeof performance !== 'undefined' && performance.now) return performance.now();
  const [s, ns] = process.hrtime();
  return s * 1000 + ns / 1e6;
}
