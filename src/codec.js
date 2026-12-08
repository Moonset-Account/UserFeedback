// 16 字节固定长度读数帧的编解码（同构模块：浏览器与 Node 测试共用）。
//
// 帧布局（小端序，总长恰好 16 字节）：
//   偏移 0  长度 2  gen   uint16  设备代际 / 重新编号后的设备代号
//   偏移 2  长度 4  seq   uint32  该代内连续序号，从 1 开始
//   偏移 6  长度 4  tick  uint32  合成单调时刻（毫秒刻度）
//   偏移 10 长度 4  value float32 测量值
//   偏移 14 长度 2  crc   uint16  前 14 字节的 CRC-16/CCITT-FALSE
//
// 题面约定“每条读数占 16 字节”，因此 32 条新读数 = 512 字节。

export const READING_SIZE = 16;
export const CRC_SIZE = 2;
export const PAYLOAD_SIZE = READING_SIZE - CRC_SIZE; // 14

/** CRC-16/CCITT-FALSE（poly 0x1021，初值 0xffff，不反射，无异或输出）。 */
export function crc16CcittFalse(bytes) {
  let crc = 0xffff;
  for (let i = 0; i < bytes.length; i += 1) {
    crc ^= bytes[i] << 8;
    for (let j = 0; j < 8; j += 1) {
      if (crc & 0x8000) {
        crc = (crc << 1) ^ 0x1021;
      } else {
        crc = crc << 1;
      }
      crc &= 0xffff;
    }
  }
  return crc;
}

/** 把一条读数编码为全新的 16 字节 Uint8Array。 */
export function encodeReading(input) {
  const gen = Number(input.gen) >>> 0;
  const seq = Number(input.seq) >>> 0;
  const tick = Number(input.tick || 0) >>> 0;
  const value = Number(input.value || 0);

  const buf = new Uint8Array(READING_SIZE);
  const view = new DataView(buf.buffer);
  view.setUint16(0, gen & 0xffff, true);
  view.setUint32(2, seq, true);
  view.setUint32(6, tick, true);
  view.setFloat32(10, value, true);
  const crc = crc16CcittFalse(buf.subarray(0, PAYLOAD_SIZE));
  view.setUint16(14, crc, true);
  return buf;
}

/**
 * 从 bytes 的 offset 处解码一条 16 字节读数。
 * 结构过短返回 { ok:false }；结构可解时返回 crcOk 表示校验是否通过。
 */
export function decodeReading(bytes, offset = 0) {
  if (!bytes || typeof bytes.length !== 'number') {
    return { ok: false, error: 'not-bytes' };
  }
  if (offset < 0 || bytes.length - offset < READING_SIZE) {
    return { ok: false, error: 'short-frame', offset, available: bytes.length - offset };
  }
  const src = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  const view = new DataView(src.buffer, src.byteOffset + offset, READING_SIZE);

  const gen = view.getUint16(0, true);
  const seq = view.getUint32(2, true);
  const tick = view.getUint32(6, true);
  const value = view.getFloat32(10, true);
  const crcStored = view.getUint16(14, true);
  const crcCalc = crc16CcittFalse(src.subarray(offset, offset + PAYLOAD_SIZE));

  return {
    ok: true,
    gen,
    seq,
    tick,
    value,
    crcStored,
    crcCalc,
    crcOk: crcStored === crcCalc,
  };
}

/** 字节数组转小写十六进制（用于界面帧预览）。 */
export function bytesToHex(bytes, separator = ' ') {
  let out = '';
  for (let i = 0; i < bytes.length; i += 1) {
    out += (bytes[i] & 0xff).toString(16).padStart(2, '0');
    if (i < bytes.length - 1 && separator) out += separator;
  }
  return out;
}

/** 拼接多个字节片段为一个新的 Uint8Array。 */
export function concatBytes(parts) {
  const total = parts.reduce((sum, p) => sum + p.length, 0);
  const out = new Uint8Array(total);
  let pos = 0;
  for (const part of parts) {
    out.set(part instanceof Uint8Array ? part : new Uint8Array(part), pos);
    pos += part.length;
  }
  return out;
}
