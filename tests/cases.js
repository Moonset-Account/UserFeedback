// 真实断言测试：正常条件、对照条件与边界条件。
// 同一套用例同时供浏览器页面（tests/browser-test.js）与 Node（tests/node-run.js）调用。

import { runPipeline } from '../src/pipeline.js';
import { isDetachedBuffer, handoffBuffer, transferMechanism } from '../src/handoff.js';
import { formatBytes } from '../src/frames.js';

/**
 * @param {string} name
 * @param {(assert: function) => Promise<void>|void} fn
 */
export function test(name, fn) {
  return { name, fn };
}

/**
 * @param {boolean} condition
 * @param {string} message
 */
export function assert(condition, message) {
  if (!condition) throw new Error(`断言失败: ${message}`);
}

export const suite = [
  test('题面基线：32 帧 × 64KiB，transfer 往返后旧缓存可读字节总数为 0', async (t) => {
    const r = await runPipeline({
      frameCount: 32,
      frameLength: 64 * 1024,
      mode: 'transfer',
      order: 'sequence',
    });
    t(r.passed, '流水线综合核验应全部通过');
    t(r.handoffCount === 64, `应发生 64 次移交，实际 ${r.handoffCount}`);
    t(r.totalStaleReadableBytes === 0,
      `旧缓存累计可读字节应为 0，实际 ${formatBytes(r.totalStaleReadableBytes)}`);
    t(r.handoffs.every((h) => h.oldBufferDetached === true),
      'transfer 模式下每次移交后上一持有者的旧缓存都应 detached');
    t(r.results[0].frameId === 0 && r.results[31].frameId === 31,
      '返回次序与帧编号必须对应（0..31）');
    t(r.checks.checksumsMatch, '第二步读取的首尾校验值必须与推导值一致');
  }),

  test('对照条件：copy 实现下 32 帧 × 64KiB 累计约 4MiB 旧缓存仍可读（精确 4MiB）', async (t) => {
    const r = await runPipeline({
      frameCount: 32,
      frameLength: 64 * 1024,
      mode: 'copy',
      order: 'sequence',
    });
    const expected = 32 * 64 * 1024 * 2; // 64 次移交 × 64KiB
    t(r.totalStaleReadableBytes === expected,
      `copy 模式应累计 ${formatBytes(expected)} 旧缓存可读，实际 ${formatBytes(r.totalStaleReadableBytes)}`);
    t(r.totalStaleReadableBytes === 4 * 1024 * 1024, '精确等于 4 MiB');
    t(r.handoffs.every((h) => h.oldBufferDetached === false),
      'copy 模式下旧缓存不应被分离');
    t(r.checks.checksumsMatch && r.checks.orderMatches,
      '复制路径下校验值与次序依然正确，差别仅在旧缓存可读性');
  }),

  test('返回次序反过来：reverse 下帧编号与返回位置逐一对应', async (t) => {
    const r = await runPipeline({
      frameCount: 32,
      frameLength: 64 * 1024,
      mode: 'transfer',
      order: 'reverse',
    });
    t(r.passed, '反序流水线综合核验应全部通过');
    t(r.results.map((x) => x.frameId).join(',') ===
      Array.from({ length: 32 }, (_, i) => 31 - i).join(','),
      '返回帧编号顺序必须为 31..0');
    t(r.totalStaleReadableBytes === 0, '反序下旧缓存累计可读字节仍应为 0');
  }),

  test('更换帧长：128KiB / 1KiB / 7 字节（奇数）/ 1 字节 全部核对', async (t) => {
    const lengths = [128 * 1024, 1024, 7, 1];
    for (const frameLength of lengths) {
      const r = await runPipeline({
        frameCount: 8,
        frameLength,
        mode: 'transfer',
        order: 'sequence',
      });
      t(r.passed, `帧长 ${frameLength} B 综合核验应通过`);
      t(r.totalStaleReadableBytes === 0,
        `帧长 ${frameLength} B 旧缓存可读字节应为 0`);
      t(r.results.every((x) => x.returnedByteLength === frameLength),
        `帧长 ${frameLength} B 返回缓存长度必须保持不变`);
      if (frameLength === 1) {
        // 帧长为 1 时首、尾是同一个字节，第一步改动后两个校验值必须相等且都为改动值。
        t(r.results.every((x) => x.checksum.first === x.expectedFirst
          && x.checksum.last === x.checksum.first),
          '1 字节帧的首尾校验值必须等于改动后的同一字节');
      }
    }
  }),

  test('反序 + 非默认帧长组合条件', async (t) => {
    const r = await runPipeline({
      frameCount: 16,
      frameLength: 4096,
      mode: 'transfer',
      order: 'reverse',
    });
    t(r.passed, '组合条件综合核验应通过');
    t(r.results[0].frameId === 15 && r.results[15].frameId === 0,
      '反序返回位置必须与帧编号对应');
    t(r.totalStaleReadableBytes === 0, '组合条件下旧缓存可读字节应为 0');

    const rCopy = await runPipeline({
      frameCount: 16,
      frameLength: 4096,
      mode: 'copy',
      order: 'reverse',
    });
    t(rCopy.totalStaleReadableBytes === 16 * 4096 * 2,
      '同参数 copy 对照的旧缓存字节数应等于 2 × 帧总数 × 帧长');
  }),

  test('边界：0 长度帧不产生可读字节，首/尾校验值均为 null', async (t) => {
    const r = await runPipeline({
      frameCount: 4,
      frameLength: 0,
      mode: 'transfer',
      order: 'sequence',
    });
    t(r.passed, '0 长度帧流水线应通过');
    t(r.totalStaleReadableBytes === 0, '0 长度帧旧缓存可读字节为 0');
    t(r.handoffCount === 8, '0 长度帧仍应逐次完成移交（每帧 2 次）');
    t(r.results.every((x) => x.checksum.first === null && x.checksum.last === null
      && x.expectedFirst === null && x.expectedLast === null),
      '0 长度帧首尾校验值必须为 null');
    const rCopy = await runPipeline({
      frameCount: 4,
      frameLength: 0,
      mode: 'copy',
      order: 'sequence',
    });
    t(rCopy.totalStaleReadableBytes === 0, 'copy 模式下 0 长度帧同样贡献 0 可读字节');
  }),

  test('边界：单帧往返，两次移交均分离旧缓存', async (t) => {
    const r = await runPipeline({
      frameCount: 1,
      frameLength: 3,
      mode: 'transfer',
      order: 'sequence',
    });
    t(r.passed, '单帧流水线应通过');
    t(r.handoffCount === 2, '单帧应恰好 2 次移交');
    t(r.handoffs[0].from === 'A' && r.handoffs[0].to === 'B', '第一次为 A -> B');
    t(r.handoffs[1].from === 'B' && r.handoffs[1].to === 'A', '第二次为 B -> A');
    t(r.handoffs.every((h) => h.staleReadableBytes === 0), '两次移交旧缓存可读字节均为 0');
  }),

  test('边界：0 帧空流水线', async (t) => {
    const r = await runPipeline({
      frameCount: 0,
      frameLength: 64 * 1024,
      mode: 'transfer',
      order: 'sequence',
    });
    t(r.passed, '0 帧流水线应通过');
    t(r.handoffCount === 0 && r.results.length === 0, '不应有移交与结果');
    t(r.totalStaleReadableBytes === 0, '0 帧旧缓存可读字节为 0');
  }),

  test('移交原语语义：transfer 后旧缓存 detached，copy 后仍可读', async (t) => {
    const src = new ArrayBuffer(16);
    const moved = await handoffBuffer(src, 'transfer');
    t(isDetachedBuffer(src), 'transfer 后源缓存必须 detached');
    t(src.byteLength === 0, 'detached 缓存 byteLength 为 0');
    t(moved.byteLength === 16, '接收方缓存长度保持 16');
    let threw = false;
    try {
      // eslint-disable-next-line no-new
      new Uint8Array(src);
    } catch {
      threw = true;
    }
    t(threw, '对 detached 缓存构造视图必须抛 TypeError，证明无法读取旧数据');

    const copySrc = new ArrayBuffer(16);
    const copied = await handoffBuffer(copySrc, 'copy');
    t(!isDetachedBuffer(copySrc), 'copy 后源缓存不分离');
    t(copySrc.byteLength === 16 && copied.byteLength === 16, '源与副本长度均为 16');
    t(copied !== copySrc, 'copy 产生独立缓存对象');
  }),

  test('性能冒烟：32×64KiB 两种模式可在宽松时限内完成并给出吞吐数据', async (t) => {
    const r = await runPipeline({
      frameCount: 32,
      frameLength: 64 * 1024,
      mode: 'transfer',
      order: 'sequence',
    });
    t(typeof r.durationMs === 'number' && r.durationMs >= 0, '应产出耗时数据');
    t(r.movedBytes === 2 * 1024 * 1024, '往返移动总量为 2 MiB');
    t(r.durationMs < 5000, `应在 5s 内完成，实际 ${r.durationMs.toFixed(1)} ms`);
    t(r.throughputMiBPerSec >= 0, '应产出吞吐数据');
    t(transferMechanism().length > 0, '应能报告当前转移机制');
  }),
];

export async function runSuite(logger = console) {
  let passed = 0;
  let failed = 0;
  const failures = [];
  const startedAt = Date.now();

  logger.log?.(`转移机制: ${transferMechanism()}`);
  for (const { name, fn } of suite) {
    try {
      await fn(assert);
      passed += 1;
      logger.log?.(`  ✓ ${name}`);
    } catch (error) {
      failed += 1;
      failures.push({ name, error });
      logger.log?.(`  ✗ ${name}`);
      logger.log?.(`    ${error && error.message ? error.message : String(error)}`);
    }
  }
  const elapsed = Date.now() - startedAt;
  logger.log?.(`\n合计 ${suite.length} 项：通过 ${passed}，失败 ${failed}，耗时 ${elapsed} ms`);
  return { passed, failed, failures, total: suite.length, elapsedMs: elapsed };
}
