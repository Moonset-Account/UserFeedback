// 基础播放器：只读观众冷开唯一加载的脚本（目标 ≤4 KiB 响应正文）。
// 重的校对逻辑不在本文件内，制作席点击“展开校对”后才动态 import。
const params = new URLSearchParams(location.search);
const mode = params.get('mode') === 'studio' ? 'studio' : 'viewer';

const badge = document.getElementById('roleBadge');
const btn = document.getElementById('pauseBtn');
const line = document.getElementById('subtitleLine');
const head = document.getElementById('playhead');
const clock = document.getElementById('clock');
const openBtn = document.getElementById('openProofBtn');
const slot = document.getElementById('proofSlot');

badge.textContent = mode === 'studio' ? '制作席' : '只读观众';
badge.classList.toggle('studio', mode === 'studio');

let playing = true;
let posMs = 0;
let lastTick = 0;
let cues = [];
let durationMs = 1;
let shownIdx = -1;

const fmt = (ms) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
};

function renderCue() {
  let idx = -1;
  for (let i = 0; i < cues.length; i++) {
    if (posMs >= cues[i].startMs && posMs < cues[i].endMs) { idx = i; break; }
  }
  if (idx !== shownIdx) {
    shownIdx = idx;
    line.textContent = idx >= 0 ? cues[idx].text : '（本句暂无字幕）';
  }
  head.style.width = (Math.min(1, posMs / durationMs) * 100).toFixed(2) + '%';
  clock.textContent = fmt(posMs) + ' / ' + fmt(durationMs);
}

function tick(now) {
  if (playing) {
    if (lastTick) posMs = Math.min(durationMs, posMs + (now - lastTick));
    lastTick = now;
    if (posMs >= durationMs) { playing = false; btn.textContent = '重播'; posMs = 0; }
    renderCue();
  } else {
    lastTick = 0;
  }
  requestAnimationFrame(tick);
}

function togglePause() {
  if (posMs >= durationMs) posMs = 0;
  playing = !playing;
  btn.textContent = playing ? '暂停' : '继续';
  btn.setAttribute('aria-pressed', String(!playing));
}
btn.addEventListener('click', togglePause);

if (mode === 'studio') {
  openBtn.hidden = false;
  openBtn.addEventListener('click', async () => {
    openBtn.disabled = true;
    performance.mark('proof:opened');
    const { mountProof } = await import('./proof-panel.mjs');
    mountProof(slot);
    performance.mark('proof:mounted');
    performance.measure('proof:open-to-mount', 'proof:opened', 'proof:mounted');
  });
}

const ready = fetch('track.json', { cache: 'no-store' })
  .then((r) => r.json())
  .then((track) => {
    cues = track.cues;
    durationMs = track.durationMs;
    posMs = 0;
    renderCue();                       // 冷开首屏立即渲染本轨首句
    requestAnimationFrame(tick);
    return { firstCue: cues[0]?.text ?? '' };
  })
  .catch((err) => {
    line.textContent = '字幕轨加载失败：' + err.message;
    throw err;
  });

// 测试与外部控制台使用的最小 API
window.subtitleApp = {
  mode,
  ready,
  isPaused: () => !playing,
  currentText: () => line.textContent,
  togglePause
};
