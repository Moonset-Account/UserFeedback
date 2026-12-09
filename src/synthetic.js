/**
 * synthetic.js —— 仅使用合成输入：确定性生成 16-bit 小端单声道 PCM，
 * 以及逐字节校验/校验和/WebAudio 解码工具。不访问任何网络或外部素材。
 */

import { SAMPLE_RATE } from './layout.js';

/**
 * 由字节偏移确定性地求一个 Int16 采样值（合成的双音叠加 + 慢幅度包络）。
 * 同一份输入在 Node 与浏览器中生成的字节完全一致，可逐字节比对。
 */
export function pcmSampleAtByte(byteOffset) {
  const sampleIndex = Math.floor(byteOffset / 2);
  const t = sampleIndex / SAMPLE_RATE;
  const envelope = 0.55 + 0.45 * Math.sin(2 * Math.PI * 0.7 * t);
  const wave =
    0.62 * Math.sin(2 * Math.PI * 440 * t) +
    0.38 * Math.sin(2 * Math.PI * 660 * t + 0.6);
  const value = Math.round(26000 * envelope * wave);
  return Math.max(-32768, Math.min(32767, value));
}

/** 生成 totalBytes 字节的确定性合成 PCM（长度按偶数对齐；奇数尾字节填 0）。 */
export function createSyntheticPcm(totalBytes) {
  if (!Number.isInteger(totalBytes) || totalBytes < 0) {
    throw new RangeError('totalBytes must be a non-negative integer');
  }
  const bytes = new Uint8Array(totalBytes);
  const view = new DataView(bytes.buffer);
  const evenBytes = totalBytes - (totalBytes % 2);
  for (let offset = 0; offset < evenBytes; offset += 2) {
    view.setInt16(offset, pcmSampleAtByte(offset), true);
  }
  if (totalBytes % 2 === 1) bytes[totalBytes - 1] = 0;
  return bytes;
}

/** FNV-1a 32 位校验和，用于界面上快速展示每个片段的内容指纹。 */
export function fnv1a(bytes) {
  let hash = 0x811c9dc5;
  for (let i = 0; i < bytes.length; i += 1) {
    hash ^= bytes[i];
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0;
}

export function checksumHex(bytes) {
  return fnv1a(bytes).toString(16).padStart(8, '0');
}

/** 逐字节相等比较。 */
export function bytesEqual(a, b) {
  if (a === b) return true;
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

/** 直接从完整缓冲区按起点切出某个试听点的“参考片段”（题面要求的原始 384 字节）。 */
export function referenceFragment(pcm, point, windowBytes) {
  return pcm.subarray(point.start, point.start + windowBytes).slice();
}

/** 把一段 S16LE PCM 解码为 WebAudio AudioBuffer（仅在浏览器播放时使用）。 */
export function pcmToAudioBuffer(audioContext, pcmBytes, sampleRate = SAMPLE_RATE) {
  const frameCount = Math.floor(pcmBytes.length / 2);
  const audioBuffer = audioContext.createBuffer(1, frameCount, sampleRate);
  const channel = audioBuffer.getChannelData(0);
  const view = new DataView(pcmBytes.buffer, pcmBytes.byteOffset, pcmBytes.byteLength);
  for (let i = 0; i < frameCount; i += 1) {
    channel[i] = view.getInt16(i * 2, true) / 32768;
  }
  return audioBuffer;
}
