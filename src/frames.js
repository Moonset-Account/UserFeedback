// 帧的构造、确定性填充、第一步改动与第二步校验值读取。
// 全部使用合成数据：字节内容由帧编号与下标推导，可预测、可核验。

/**
 * 构造一帧并做确定性填充：view[i] = (frameId + i) & 0xff
 * @param {number} frameId 帧编号
 * @param {number} frameLength 帧长（字节）
 * @returns {{ id: number, buffer: ArrayBuffer }}
 */
export function createFrame(frameId, frameLength) {
  const buffer = new ArrayBuffer(frameLength);
  const view = new Uint8Array(buffer);
  for (let i = 0; i < view.length; i++) {
    view[i] = (frameId + i) & 0xff;
  }
  return { id: frameId, buffer };
}

/**
 * 构造 frameCount 个帧，数组下标即帧编号。
 */
export function createFrames(frameCount, frameLength) {
  const frames = new Array(frameCount);
  for (let id = 0; id < frameCount; id++) {
    frames[id] = createFrame(id, frameLength);
  }
  return frames;
}

/** 首字节初始值（第一步改动前）。 */
export function expectedInitialFirstByte(frameId) {
  return frameId & 0xff;
}

/**
 * 尾字节期望值。帧长大于 1 时尾字节不被改动；帧长为 1 时首、尾是同一个字节，
 * 该字节已被第一步改动，因此等于改动后的首字节。帧长为 0 时为 null。
 */
export function expectedLastByte(frameId, frameLength) {
  if (frameLength === 0) return null;
  if (frameLength === 1) return mutateFirstByte(expectedInitialFirstByte(frameId));
  return (frameId + frameLength - 1) & 0xff;
}

/**
 * 第一步处理：改动首字节。规则固定为异或 0xA5，保证可预测、可复算。
 */
export function mutateFirstByte(current) {
  return (current ^ 0xa5) & 0xff;
}

/** 第一步改动后首字节的期望值。帧长为 0 时为 null。 */
export function expectedMutatedFirstByte(frameId, frameLength) {
  if (frameLength === 0) return null;
  return mutateFirstByte(expectedInitialFirstByte(frameId));
}

/**
 * 第二步处理：读取首、尾校验值。
 * 0 长度帧没有可读字节，两个校验值均为 null。
 */
export function readChecksum(buffer) {
  if (buffer.byteLength === 0) {
    return { first: null, last: null };
  }
  const view = new Uint8Array(buffer);
  return { first: view[0], last: view[view.length - 1] };
}

/** 字节数格式化为人类可读单位（1024 进制）。 */
export function formatBytes(n) {
  if (n === 0) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB'];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = unit === 0 || value >= 100 ? 0 : 2;
  return `${value.toFixed(digits)} ${units[unit]}`;
}
