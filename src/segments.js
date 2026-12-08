/**
 * 段模型：把八段（题目固定为 8 段，模型本身支持任意段数）等斜率（线性）
 * 或恒定音量曲线拼成一段包络，相邻段之间允许瞬间跳变。
 *
 * 每个段以采样帧为单位描述（不使用浮点时间），避免 44.1k / 48k 下的取整歧义：
 *   { start, frames, type, value0, value1 }
 *   - start  : 该段首帧的帧号（含）
 *   - frames : 段长（采样点数），>= 1，短段允许 frames === 2
 *   - type   : 'hold'（恒定）| 'linear'（等斜率）
 *   - value0 : 首帧幅值
 *   - value1 : 尾帧幅值（hold 段忽略，内部归一为 value0）
 *
 * 跳变不在数据结构里单独声明：相邻段首帧值不同即表示允许的瞬间跳变。
 */

'use strict';

/**
 * 规范化并校验段列表。返回新数组，补全 start，hold 段补齐 value1。
 * @param {Array} rawSegments
 * @returns {Array} 规范化后的段列表
 */
export function normalizeSegments(rawSegments) {
  if (!Array.isArray(rawSegments) || rawSegments.length === 0) {
    throw new Error('segments: 至少需要一个段');
  }

  let cursor = 0;
  return rawSegments.map((seg, i) => {
    if (!seg || typeof seg !== 'object') {
      throw new Error(`segments[${i}]: 段必须是对象`);
    }
    const frames = Number(seg.frames);
    if (!Number.isFinite(frames) || frames < 1 || Math.floor(frames) !== frames) {
      throw new Error(`segments[${i}].frames: 必须是 >= 1 的整数，实际=${seg.frames}`);
    }
    const type = seg.type === 'linear' ? 'linear' : seg.type === 'hold' ? 'hold' : null;
    if (!type) {
      throw new Error(`segments[${i}].type: 只允许 'linear' 或 'hold'，实际=${seg.type}`);
    }
    const value0 = Number(seg.value0);
    const value1 = type === 'linear' ? Number(seg.value1) : value0;
    if (!Number.isFinite(value0) || !Number.isFinite(value1)) {
      throw new Error(`segments[${i}]: 幅值必须是有限数`);
    }

    const start = seg.start === undefined ? cursor : Number(seg.start);
    if (!Number.isInteger(start) || start !== cursor) {
      throw new Error(
        `segments[${i}].start: 段必须首尾相接，期望 start=${cursor}，实际=${seg.start}`
      );
    }
    cursor = start + frames;
    return { start, frames, type, value0, value1 };
  });
}

export function totalFrames(segments) {
  const segs = normalizeSegments(segments);
  const last = segs[segs.length - 1];
  return last.start + last.frames;
}

/**
 * 参考模型：逐采样点的期望增益。与渲染端在“帧号/采样率”的同一时间点上比较。
 *
 * 段尾（start+frames-1）取该段自身的尾值；下一段首帧即跳变后的新值，
 * 这样相邻段之间的瞬间跳变由段首值天然表达。
 *
 * @param {Array} segments 已规范化或原始段列表
 * @param {number} frame 帧号，范围 [0, totalFrames)
 * @returns {number}
 */
export function expectedGainAt(segments, frame) {
  const segs = normalizeSegments(segments);
  if (!Number.isInteger(frame) || frame < 0 || frame >= totalFrames(segs)) {
    throw new Error(`frame: 越界 frame=${frame}`);
  }
  for (const seg of segs) {
    const end = seg.start + seg.frames;
    if (frame < end) {
      if (seg.type === 'hold' || seg.frames === 1) {
        // frames === 1 的线性段退化为恒定点
        return seg.value0;
      }
      const t = (frame - seg.start) / (seg.frames - 1);
      return seg.value0 + (seg.value1 - seg.value0) * t;
    }
  }
  /* istanbul ignore next */
  throw new Error('unreachable');
}

/** 逐帧生成整条参考包络（测试与绘图共用）。 */
export function expectedEnvelope(segments) {
  const n = totalFrames(segments);
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) out[i] = expectedGainAt(segments, i);
  return out;
}

/** 返回每个段的边界帧号（首帧），用于边界命中断言。 */
export function boundaryFrames(segments) {
  const segs = normalizeSegments(segments);
  return segs.map((s) => s.start);
}
