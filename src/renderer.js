/**
 * 渲染层：
 *  - renderOffline：OfflineAudioContext 恒幅输入离线渲染（逐采样比对用）
 *  - createPreview：真实 AudioContext 的在线试听（人工试听用）
 *
 * 恒幅输入：ConstantSourceNode 输出恒为 1.0 的 DC 信号，
 * 经 GainNode（音量事件作用于 gain 这个 AudioParam）后录制，
 * 因此渲染结果逐采样点就等于该时刻的增益值本身。
 */

'use strict';

import { applyPlan } from './scheduler.js';

/**
 * 离线渲染包络。
 * @param {object} opts
 * @param {number} opts.frames 渲染帧数
 * @param {number} opts.sampleRate 44100 或 48000（模型不限制，测试覆盖这两档）
 * @param {number} opts.channels 1（单声道）或 2（双声道）
 * @param {object} opts.planLeft 左声道（或单声道）调度计划
 * @param {object} [opts.planRight] 右声道调度计划；双声道缺省时与左声道相同
 * @returns {Promise<{sampleRate:number, channels:number, channelData:Float32Array[]}>}
 */
export async function renderOffline({ frames, sampleRate, channels, planLeft, planRight }) {
  if (channels !== 1 && channels !== 2) {
    throw new Error(`channels 只支持 1 或 2，实际=${channels}`);
  }
  const ctx = new OfflineAudioContext(channels, frames, sampleRate);
  const source = ctx.createConstantSource();
  source.offset.value = 1.0; // 恒幅输入

  if (channels === 1) {
    const gain = ctx.createGain();
    gain.gain.value = planLeft.events[0].value;
    applyPlan(gain.gain, planLeft);
    source.connect(gain).connect(ctx.destination);
  } else {
    // 双声道独立调度，各自保留调度记录，可分别核对事件数
    const splitter = ctx.createChannelSplitter(2);
    const merger = ctx.createChannelMerger(2);
    const gainL = ctx.createGain();
    const gainR = ctx.createGain();
    const rightPlan = planRight || planLeft;

    gainL.gain.value = planLeft.events[0].value;
    gainR.gain.value = rightPlan.events[0].value;
    applyPlan(gainL.gain, planLeft);
    applyPlan(gainR.gain, rightPlan);

    source.connect(splitter);
    splitter.connect(gainL, 0);
    splitter.connect(gainR, 1);
    gainL.connect(merger, 0, 0);
    gainR.connect(merger, 0, 1);
    merger.connect(ctx.destination);
  }

  source.start(0);
  const rendered = await ctx.startRendering();
  const channelData = [];
  for (let ch = 0; ch < rendered.numberOfChannels; ch++) {
    channelData.push(rendered.getChannelData(ch));
  }
  return { sampleRate, channels, channelData };
}

/**
 * 在线试听：440Hz 正弦（峰值 1.0 的恒幅载波）经过同一套调度计划驱动的 GainNode。
 * 返回带 stop() 的控制器，由页面按钮管理生命周期。
 */
export function createPreview({ sampleRate, planLeft, planRight, channels = 2 }) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate });
  const osc = ctx.createOscillator();
  osc.type = 'sine';
  osc.frequency.value = 440;

  let master;
  if (channels === 2 && planRight) {
    const splitter = ctx.createChannelSplitter(2);
    const merger = ctx.createChannelMerger(2);
    const gainL = ctx.createGain();
    const gainR = ctx.createGain();
    gainL.gain.value = planLeft.events[0].value;
    gainR.gain.value = planRight.events[0].value;
    applyPlan(gainL.gain, planLeft);
    applyPlan(gainR.gain, planRight);
    osc.connect(splitter);
    splitter.connect(gainL, 0);
    splitter.connect(gainR, 1);
    gainL.connect(merger, 0, 0);
    gainR.connect(merger, 0, 1);
    master = merger;
  } else {
    const gain = ctx.createGain();
    gain.gain.value = planLeft.events[0].value;
    applyPlan(gain.gain, planLeft);
    osc.connect(gain);
    master = gain;
  }
  master.connect(ctx.destination);
  osc.start(0);
  return {
    ctx,
    stop() {
      try {
        osc.stop();
      } catch (_) {
        /* 已停止 */
      }
      return ctx.close();
    },
  };
}
