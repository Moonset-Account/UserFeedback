/**
 * 音量事件调度器：把段模型翻译成 Web Audio AudioParam 调度记录。
 *
 * 两种模式：
 *  - compact（达标方案）：每段只在段首提交一次 setValueAtTime；
 *    线性段再追加一次 linearRampToValueAtTime（段尾）。
 *    8 段最坏情况下每声道 8 + 8 = 16 个事件，<= 24 的单声道预算。
 *  - naive（复现“182 个事件”的症状）：逐采样点提交 setValueAtTime，
 *    事件数 == 采样点数（32 点长段所在的 182 帧样本即 182 个事件/声道）。
 */

'use strict';

import { normalizeSegments, totalFrames } from './segments.js';

/**
 * 生成调度计划（纯数据，可在 Node 下直接断言）。
 * @param {Array} rawSegments
 * @param {number} sampleRate
 * @param {'compact'|'naive'} mode
 * @returns {{events: Array<{time:number, method:string, value:number}>, mode:string, sampleRate:number, frames:number}}
 */
export function planEnvelope(rawSegments, sampleRate, mode = 'compact') {
  const segments = normalizeSegments(rawSegments);
  const frames = totalFrames(segments);
  if (!Number.isFinite(sampleRate) || sampleRate <= 0) {
    throw new Error(`sampleRate 非法: ${sampleRate}`);
  }
  const t = (frame) => frame / sampleRate;
  const events = [];

  if (mode === 'naive') {
    // 症状复现：每个采样点一个事件，短段、跳变都被逐点展开
    for (let frame = 0; frame < frames; frame++) {
      // 延迟引用 expectedGainAt，避免模块循环；直接内联等价计算
      events.push({ time: t(frame), method: 'setValueAtTime', value: gainAt(segments, frame) });
    }
    return { events, mode, sampleRate, frames };
  }

  if (mode !== 'compact') {
    throw new Error(`未知调度模式: ${mode}`);
  }

  for (const seg of segments) {
    // 段首锚点：恒定段保持该值；线性段从此值开始；与上段不同即瞬间跳变
    events.push({ time: t(seg.start), method: 'setValueAtTime', value: seg.value0 });
    if (seg.type === 'linear' && seg.frames > 1) {
      // 等斜率段：只在段尾再提交一个事件，中间由 AudioParam 线性插值
      events.push({
        time: t(seg.start + seg.frames - 1),
        method: 'linearRampToValueAtTime',
        value: seg.value1,
      });
    }
  }
  return { events, mode, sampleRate, frames };
}

/** 调度记录中的事件数量（每声道）。 */
export function countEvents(plan) {
  return plan.events.length;
}

/**
 * 把计划应用到真实 AudioParam 上（仅浏览器环境调用）。
 * @param {AudioParam} param
 * @param {{events: Array}} plan
 */
export function applyPlan(param, plan) {
  for (const ev of plan.events) {
    if (ev.method === 'setValueAtTime') {
      param.setValueAtTime(ev.value, ev.time);
    } else if (ev.method === 'linearRampToValueAtTime') {
      param.linearRampToValueAtTime(ev.value, ev.time);
    } else {
      throw new Error(`不支持的事件类型: ${ev.method}`);
    }
  }
}

// 与 segments.expectedGainAt 等价的内联实现，避免此模块引入额外耦合
function gainAt(segments, frame) {
  for (const seg of segments) {
    const end = seg.start + seg.frames;
    if (frame < end) {
      if (seg.type === 'hold' || seg.frames === 1) return seg.value0;
      const k = (frame - seg.start) / (seg.frames - 1);
      return seg.value0 + (seg.value1 - seg.value0) * k;
    }
  }
  throw new Error('unreachable');
}
