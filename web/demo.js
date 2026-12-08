// 真实浏览器演示：使用真实 requestAnimationFrame + performance.now 驱动
// 同一个 OffscreenPreview。手动“暂停/恢复”模拟离屏预览被隐藏；
// 浏览器标签页切到后台时 document.visibilitychange 同样生效。

import { OffscreenPreview } from '../src/offscreen-preview.js';
import { makeLinearKeyframes } from '../src/keyframes.js';

const canvas = document.getElementById('stage');
const keyframes = makeLinearKeyframes({
  rangeMs: 2000,
  stepMs: 200,
  x0: 20,
  x1: 200,
  y: 48,
});

const preview = new OffscreenPreview({
  target: canvas,
  keyframes,
  now: () => performance.now(),
  initialVisible: true,
});

let rafId = 0;
let burstSeq = 0;

// rAF 循环始终保活：是否计时/提交由引擎内部的可见性决定，
// 这样标签页切走再切回、手动暂停再恢复都不会丢失循环。
function loop() {
  preview.handleFrame();
  paintStats();
  rafId = requestAnimationFrame(loop);
}

const statCells = {};
function paintStats() {
  statCells.visible.textContent = preview.visible ? '可见（计时中）' : '隐藏/暂停（冻结）';
  statCells.time.textContent = `${preview.visibleTime.toFixed(1)} ms`;
  statCells.commits.textContent = String(preview.stats.commits);
  statCells.received.textContent = String(preview.stats.updatesReceived);
  statCells.coalesced.textContent = String(preview.stats.updatesCoalesced);
  statCells.hiddenFrames.textContent = String(preview.stats.framesWhileHidden);
  statCells.skipped.textContent = String(preview.stats.framesSkippedClean);
}

function buildStatsTable() {
  const rows = [
    ['visible', '可见性'],
    ['time', '累计可见时间'],
    ['commits', '可见画布提交次数（每区间 ≤ 1）'],
    ['received', '收到状态更新数'],
    ['coalesced', '被合并丢弃的更新数'],
    ['hiddenFrames', '隐藏期到达的显示帧数'],
    ['skipped', '跳过的干净帧数'],
  ];
  const table = document.createElement('table');
  table.className = 'stats';
  for (const [key, label] of rows) {
    const tr = document.createElement('tr');
    const th = document.createElement('th');
    th.textContent = label;
    const td = document.createElement('td');
    td.id = `stat-${key}`;
    tr.append(th, td);
    table.appendChild(tr);
    statCells[key] = td;
  }
  document.getElementById('stats').appendChild(table);
}

function hslColor(i) {
  return `hsl(${(i * 47) % 360} 85% 55%)`;
}

document.getElementById('toggle-visible').addEventListener('click', (e) => {
  const next = !preview.visible;
  preview.setVisible(next);
  e.target.textContent = next ? '暂停（模拟隐藏）' : '恢复（模拟显示）';
  paintStats();
});

document.getElementById('burst').addEventListener('click', () => {
  // 同一显示帧之前排队 30 个更新：只有最后一个会上屏
  const n = 30;
  for (let i = 1; i <= n; i++) {
    burstSeq++;
    preview.pushState({ color: hslColor(burstSeq) });
  }
  paintStats();
});

document.getElementById('reset').addEventListener('click', () => {
  location.reload();
});

document.addEventListener('visibilitychange', () => {
  preview.setVisible(document.visibilityState === 'visible');
  const btn = document.getElementById('toggle-visible');
  btn.textContent = preview.visible ? '暂停（模拟隐藏）' : '恢复（模拟显示）';
  paintStats();
});

buildStatsTable();
paintStats();
rafId = requestAnimationFrame(loop);
window.addEventListener('beforeunload', () => cancelAnimationFrame(rafId));
