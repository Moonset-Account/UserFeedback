// 两个处理者之间的两步往返流水线。
// 第一步（处理者 A）：改动首字节，随后把缓存移交给 B。
// 第二步（处理者 B）：读取首尾校验值，随后把缓存移回 A。
// 每帧往返共 2 次移交；每次移交后记录上一持有者“旧缓存仍可读”的字节数。

import {
  createFrames,
  expectedLastByte,
  expectedMutatedFirstByte,
  mutateFirstByte,
  readChecksum,
} from './frames.js';
import { handoffBuffer, isDetachedBuffer } from './handoff.js';

function now() {
  if (typeof performance !== 'undefined' && typeof performance.now === 'function') {
    return performance.now();
  }
  return Date.now();
}

/**
 * 执行一次完整往返流水线。
 *
 * @param {object} options
 * @param {number} options.frameCount 帧数量
 * @param {number} options.frameLength 每帧字节数
 * @param {'transfer'|'copy'} options.mode 移交模式
 * @param {'sequence'|'reverse'} options.order 返回/处理次序
 */
export async function runPipeline({ frameCount, frameLength, mode, order }) {
  if (!Number.isInteger(frameCount) || frameCount < 0) {
    throw new Error(`帧数量必须是非负整数，收到: ${String(frameCount)}`);
  }
  if (!Number.isInteger(frameLength) || frameLength < 0) {
    throw new Error(`帧长必须是非负整数，收到: ${String(frameLength)}`);
  }

  const startedAt = now();
  const frames = createFrames(frameCount, frameLength);

  /** @type {Array<object>} 按返回次序记录的结果 */
  const results = [];
  /** @type {Array<object>} 全部移交记录（含旧缓存可读字节数） */
  const handoffs = [];
  let totalStaleReadableBytes = 0;

  const processOrder = order === 'reverse'
    ? Array.from({ length: frameCount }, (_, i) => frameCount - 1 - i)
    : Array.from({ length: frameCount }, (_, i) => i);

  for (const frameId of processOrder) {
    const frame = frames[frameId];

    // —— 第一步：处理者 A 改动首字节 ——
    let viewA = new Uint8Array(frame.buffer);
    if (viewA.length > 0) {
      viewA[0] = mutateFirstByte(viewA[0]);
    }
    viewA = null; // 显式放弃视图引用，只保留 buffer 用于移交。

    // A -> B 移交，记录 A 的旧缓存移交后可读性。
    const bufferAtB = await handoffBuffer(frame.buffer, mode);
    totalStaleReadableBytes += recordHandoff(
      handoffs,
      frameId,
      1,
      'A',
      'B',
      frame.buffer,
      frameLength,
      mode,
    );

    // —— 第二步：处理者 B 读取首尾校验值 ——
    const checksum = readChecksum(bufferAtB);

    // B -> A 回交，记录 B 的旧缓存移交后可读性。
    const bufferBackAtA = await handoffBuffer(bufferAtB, mode);
    totalStaleReadableBytes += recordHandoff(
      handoffs,
      frameId,
      2,
      'B',
      'A',
      bufferAtB,
      frameLength,
      mode,
    );

    const returnedView = new Uint8Array(bufferBackAtA);
    const returnedFirst = returnedView.length > 0 ? returnedView[0] : null;
    const returnedLast = returnedView.length > 0 ? returnedView[returnedView.length - 1] : null;

    results.push({
      position: results.length,
      frameId,
      checksum,
      expectedFirst: expectedMutatedFirstByte(frameId, frameLength),
      expectedLast: expectedLastByte(frameId, frameLength),
      returnedFirst,
      returnedLast,
      returnedByteLength: bufferBackAtA.byteLength,
    });
  }

  const durationMs = now() - startedAt;
  const movedBytes = frameCount * frameLength * 2; // 每帧往返 2 次移交
  const expectedHandoffs = frameCount * 2;
  const expectedStaleBytes = mode === 'copy' ? movedBytes : 0;

  const orderMatches = results.every((r, index) => {
    const expectedId = order === 'reverse'
      ? frameCount - 1 - index
      : index;
    return r.frameId === expectedId;
  });

  const checksumsMatch = results.every(
    (r) => r.checksum.first === r.expectedFirst
      && r.checksum.last === r.expectedLast,
  );

  const returnedBytesMatch = results.every(
    (r) => r.returnedFirst === r.expectedFirst
      && r.returnedLast === r.expectedLast
      && r.returnedByteLength === frameLength,
  );

  const staleBytesMatch = totalStaleReadableBytes === expectedStaleBytes;
  const handoffCountMatch = handoffs.length === expectedHandoffs;

  const passed = orderMatches
    && checksumsMatch
    && returnedBytesMatch
    && staleBytesMatch
    && handoffCountMatch;

  return {
    config: { frameCount, frameLength, mode, order },
    durationMs,
    movedBytes,
    throughputMiBPerSec: durationMs > 0 ? (movedBytes / 1024 / 1024) / (durationMs / 1000) : 0,
    results,
    handoffs,
    handoffCount: handoffs.length,
    expectedHandoffs,
    totalStaleReadableBytes,
    expectedStaleBytes,
    checks: {
      orderMatches,
      checksumsMatch,
      returnedBytesMatch,
      staleBytesMatch,
      handoffCountMatch,
    },
    passed,
  };
}

/**
 * 记录一次移交后上一持有者旧缓存的可读状态。
 * 返回该次移交“旧缓存仍可读”的字节数（分离的缓存为 0）。
 */
function recordHandoff(list, frameId, step, from, to, oldBuffer, frameLength, mode) {
  const detached = isDetachedBuffer(oldBuffer);
  const readableBytes = detached ? 0 : oldBuffer.byteLength;
  list.push({
    frameId,
    step,
    from,
    to,
    mode,
    frameLength,
    oldBufferDetached: detached,
    staleReadableBytes: readableBytes,
  });
  return readableBytes;
}
