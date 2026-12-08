/**
 * 主页面逻辑：场景选择、compact/naive 计划对比、Canvas 绘图、
 * 离线渲染逐采样核验、在线试听。
 */

'use strict';

import {
  ALL_SCENARIOS,
  MAX_AMPLITUDE_ERROR,
  MONO_EVENT_BUDGET,
} from './src/scenarios.js';
import { normalizeSegments, totalFrames, expectedEnvelope, expectedGainAt, boundaryFrames } from './src/segments.js';
import { planEnvelope, countEvents } from './src/scheduler.js';
import { renderOffline, createPreview } from './src/renderer.js';

const $ = (id) => document.getElementById(id);
const scenarioSel = $('scenario');
const rateSel = $('rate');
const channelsSel = $('channels');

ALL_SCENARIOS.forEach((factory, i) => {
  const opt = document.createElement('option');
  opt.value = String(i);
  opt.textContent = factory().name;
  scenarioSel.appendChild(opt);
});

let previewController = null;

function currentState() {
  const scenario = ALL_SCENARIOS[Number(scenarioSel.value)]();
  const segments = normalizeSegments(scenario.segments);
  const rate = Number(rateSel.value);
  const channels = Number(channelsSel.value);
  const frames = totalFrames(segments);
  const compact = planEnvelope(segments, rate, 'compact');
  const naive = planEnvelope(segments, rate, 'naive');
  return { scenario, segments, rate, channels, frames, compact, naive };
}

function describePlan(plan) {
  const set = plan.events.filter((e) => e.method === 'setValueAtTime').length;
  const ramp = plan.events.filter((e) => e.method === 'linearRampToValueAtTime').length;
  return `${set}×setValueAtTime + ${ramp}×linearRampToValueAtTime`;
}

function budgetCell(count) {
  return count <= MONO_EVENT_BUDGET
    ? `<span class="ok">达标（${count} ≤ ${MONO_EVENT_BUDGET}）</span>`
    : `<span class="bad">超预算（${count} &gt; ${MONO_EVENT_BUDGET}）</span>`;
}

function draw(state) {
  const canvas = $('plot');
  const ctx = canvas.getContext('2d');
  const W = canvas.width;
  const H = canvas.height;
  const padL = 56;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const { segments, frames, compact, rate } = state;

  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = '#0f1420';
  ctx.fillRect(0, 0, W, H);

  const x = (frame) => padL + (frame / (frames - 1)) * (W - padL - padR);
  const y = (v) => padT + (1 - (v + 1) / 2) * (H - padT - padB); // 支持 [-1,1]

  // 网格与坐标
  ctx.strokeStyle = '#233047';
  ctx.fillStyle = '#8aa0bd';
  ctx.font = '12px ui-monospace, monospace';
  ctx.lineWidth = 1;
  for (const gv of [-1, -0.5, 0, 0.5, 1]) {
    ctx.beginPath();
    ctx.moveTo(padL, y(gv));
    ctx.lineTo(W - padR, y(gv));
    ctx.stroke();
    ctx.fillText(gv.toFixed(2), 8, y(gv) + 4);
  }
  for (let f = 0; f <= frames; f += Math.max(1, Math.round(frames / 10))) {
    ctx.fillText(String(f), x(Math.min(f, frames - 1)) - 8, H - 12);
  }

  // 2 点短段底纹
  ctx.fillStyle = 'rgba(240, 196, 25, 0.14)';
  for (const seg of segments) {
    if (seg.frames === 2) {
      ctx.fillRect(x(seg.start), padT, x(seg.start + 1) - x(seg.start) + 2, H - padT - padB);
    }
  }

  // 跨段边界竖虚线
  ctx.strokeStyle = 'rgba(235, 87, 87, 0.75)';
  ctx.setLineDash([5, 5]);
  for (const b of boundaryFrames(segments).slice(1)) {
    ctx.beginPath();
    ctx.moveTo(x(b), padT);
    ctx.lineTo(x(b), H - padB);
    ctx.stroke();
  }
  ctx.setLineDash([]);

  // 参考包络（逐采样）
  const env = expectedEnvelope(segments);
  ctx.strokeStyle = '#57a8ff';
  ctx.lineWidth = 2;
  ctx.beginPath();
  for (let i = 0; i < frames; i++) {
    if (i === 0) ctx.moveTo(x(i), y(env[i]));
    else ctx.lineTo(x(i), y(env[i]));
  }
  ctx.stroke();

  // compact 事件锚点
  for (const ev of compact.events) {
    const frame = Math.round(ev.time * rate);
    const px = x(Math.min(frame, frames - 1));
    const py = y(ev.value);
    ctx.fillStyle = ev.method === 'setValueAtTime' ? '#ff9f43' : '#2ed573';
    ctx.beginPath();
    ctx.arc(px, py, ev.method === 'setValueAtTime' ? 4.5 : 3.5, 0, Math.PI * 2);
    ctx.fill();
  }

  // 图例
  ctx.font = '12px sans-serif';
  const legend = [
    ['#57a8ff', '参考包络（逐采样期望）'],
    ['#ff9f43', 'setValueAtTime 锚点'],
    ['#2ed573', 'linearRampToValueAtTime 锚点'],
  ];
  legend.forEach(([color, text], i) => {
    ctx.fillStyle = color;
    ctx.fillRect(padL + i * 240, 2, 12, 12);
    ctx.fillStyle = '#c8d6ea';
    ctx.fillText(text, padL + i * 240 + 18, 12);
  });
}

async function replan() {
  if (previewController) {
    previewController.stop();
    previewController = null;
    $('stop').disabled = true;
  }
  const state = currentState();

  $('m-compact-count').textContent = String(countEvents(state.compact));
  $('m-naive-count').textContent = String(countEvents(state.naive));
  $('m-compact-budget').innerHTML = budgetCell(countEvents(state.compact));
  $('m-naive-budget').innerHTML = budgetCell(countEvents(state.naive));
  $('m-compact-detail').textContent = describePlan(state.compact);
  $('m-naive-detail').textContent = describePlan(state.naive);

  draw(state);

  // 一次真实离线渲染核验（恒幅输入，渲染值即增益）
  const box = $('offline');
  box.textContent = '离线渲染中…';
  const t0 = performance.now();
  const rendered = await renderOffline({
    frames: state.frames,
    sampleRate: state.rate,
    channels: state.channels,
    planLeft: state.compact,
    planRight: state.compact,
  });
  const ms = (performance.now() - t0).toFixed(1);

  const rows = [];
  let globalMax = 0;
  let stereoMismatch = 0;
  rendered.channelData.forEach((data, ch) => {
    let maxErr = 0;
    let at = -1;
    for (let f = 0; f < data.length; f++) {
      const ref = expectedGainAt(state.segments, f);
      const err = Math.abs(data[f] - ref);
      if (err > maxErr) {
        maxErr = err;
        at = f;
      }
    }
    globalMax = Math.max(globalMax, maxErr);
    rows.push(
      `<tr><td>声道 ${ch}</td><td>${data.length} 帧</td><td>${maxErr.toExponential(3)}</td><td>#${at}</td><td>${
        maxErr <= MAX_AMPLITUDE_ERROR ? '<span class="ok">PASS</span>' : '<span class="bad">FAIL</span>'
      }</td></tr>`
    );
  });
  if (state.channels === 2) {
    const [l, r] = rendered.channelData;
    for (let i = 0; i < l.length; i++) if (l[i] !== r[i]) stereoMismatch++;
  }

  box.innerHTML = `
    <b>离线恒幅输入核验</b>（OfflineAudioContext，${state.rate} Hz，渲染耗时 ${ms} ms，容差 ${MAX_AMPLITUDE_ERROR}）
    <table class="metrics inner">
      <thead><tr><th>声道</th><th>帧数</th><th>最大幅值误差</th><th>位置</th><th>结论</th></tr></thead>
      <tbody>${rows.join('')}</tbody>
    </table>
    <div class="${stereoMismatch === 0 ? 'ok' : 'bad'}">
      ${state.channels === 2 ? `双声道逐采样比较：${stereoMismatch === 0 ? '完全一致 PASS' : `${stereoMismatch} 处不一致 FAIL`}` : '单声道模式，无双声道比对'}
    </div>
    <div class="${globalMax <= MAX_AMPLITUDE_ERROR ? 'ok' : 'bad'}">
      全局结论：${globalMax <= MAX_AMPLITUDE_ERROR ? '所有采样点命中原标记，达标' : '存在超差采样点，未达标'}
    </div>`;
}

$('replan').addEventListener('click', replan);
['scenario', 'rate', 'channels'].forEach((id) => $(id).addEventListener('change', replan));

$('preview').addEventListener('click', async () => {
  if (previewController) return;
  const state = currentState();
  previewController = createPreview({
    sampleRate: state.rate,
    planLeft: state.compact,
    planRight: state.compact,
    channels: state.channels,
  });
  $('stop').disabled = false;
  // 包络播完后自动收尾
  setTimeout(() => {
    if (previewController) {
      previewController.stop();
      previewController = null;
      $('stop').disabled = true;
    }
  }, (state.frames / state.rate) * 1000 + 200);
});

$('stop').addEventListener('click', () => {
  if (previewController) {
    previewController.stop();
    previewController = null;
    $('stop').disabled = true;
  }
});

replan();
