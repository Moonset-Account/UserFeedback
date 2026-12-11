// 试映页主逻辑：
// 1) 切版立即清空旧台词并进入“等待”，避免上一版台词残留；
// 2) 每次选择分配单调递增 token，晚到的旧轨响应若不是最近一次选择则直接丢弃；
// 3) 字幕在时间推进的同一轮同步渲染，槽位固定 48px，不触发文档回流；
// 4) 隐藏（非活跃）轨的编辑提示始终可打开、可保存。
import { TRACKS, DURATION } from './data.js';
import { loader } from './loader.js';

const $ = (sel) => document.querySelector(sel);

const slot = $('[data-testid="subtitle-slot"]');
const timecodeEl = $('[data-testid="timecode"]');
const playBtn = $('[data-testid="play-btn"]');
const seekSlider = $('[data-testid="seek-slider"]');
const editorRoot = $('[data-testid="editor-root"]');
const editorTitle = $('[data-testid="editor-title"]');
const editorCues = $('[data-testid="editor-cues"]');
const editorNote = $('[data-testid="editor-note"]');
const editorSaved = $('[data-testid="editor-saved"]');

const state = {
  currentTime: 0,
  playing: false,
  activeVersion: null,
  activeCues: null,       // null = 等待中；[] 或数组 = 就绪
  currentToken: 0,        // 最近一次“选用”的请求代次（单调递增）
  notes: { theatrical: '', director: '' },
  editingVersion: null
};

let tickTimer = null;
let latestRequestId = 0;

function findActiveCue(cues, time) {
  // 半开区间 [start, end)：边界时刻属于下一条
  return cues.find((cue) => time >= cue.start && time < cue.end) || null;
}

function renderSubtitle() {
  // 同步渲染：不依赖下一帧，杜绝“晚一帧成形”
  if (state.activeCues === null) {
    slot.classList.add('is-waiting');
    slot.textContent = '';
    return;
  }
  slot.classList.remove('is-waiting');
  const cue = findActiveCue(state.activeCues, state.currentTime);
  if (cue) {
    const p = document.createElement('p');
    p.className = 'cue';
    p.textContent = cue.text;
    slot.replaceChildren(p);
  } else {
    slot.replaceChildren(); // 就绪但当前时刻无台词：留白，不残留任何旧版文本
  }
}

function renderTimecode() {
  const fmt = (t) => {
    const m = Math.floor(t / 60);
    const s = (t % 60).toFixed(1).padStart(4, '0');
    return `${String(m).padStart(2, '0')}:${s}`;
  };
  timecodeEl.textContent = `${fmt(state.currentTime)} / ${fmt(DURATION)}`;
  seekSlider.value = String(state.currentTime);
}

function renderStatus() {
  for (const version of Object.keys(TRACKS)) {
    const row = document.querySelector(`[data-testid="track-row-${version}"]`);
    const status = document.querySelector(`[data-testid="track-status-${version}"]`);
    const selectBtn = document.querySelector(`[data-testid="select-btn-${version}"]`);
    const active = state.activeVersion === version;
    row.classList.toggle('is-active', active);
    selectBtn.textContent = active ? '当前选用' : '选用';
    if (active && state.activeCues === null) {
      status.textContent = '加载中';
    } else if (loader.isCached(version)) {
      status.textContent = '就绪';
    } else if (loader.isInflight(version)) {
      status.textContent = '加载中';
    } else {
      status.textContent = '未加载';
    }
  }
}

function renderAll() {
  renderSubtitle();
  renderTimecode();
  renderStatus();
}

async function selectVersion(version) {
  if (!TRACKS[version]) throw new Error(`未知版本: ${version}`);

  // 关键：切换瞬间先清空槽内文本，进入等待态——旧版台词不会残留
  const requestId = ++latestRequestId; // 每次选择都拿到新的单调代次
  state.activeVersion = version;
  state.activeCues = null;
  state.currentToken = requestId;
  const { promise } = loader.request(version);
  renderAll();

  const cues = await promise;
  // 旧轨后到：其代次已不是最近选择，整份响应丢弃，绝不渲染
  if (requestId !== latestRequestId || state.activeVersion !== version) {
    renderStatus(); // 仅更新缓存状态文案
    return;
  }
  state.activeCues = cues;
  renderAll();
}

function seek(time) {
  state.currentTime = Math.min(DURATION, Math.max(0, Number(time)));
  renderAll();
}

function pause() {
  state.playing = false;
  playBtn.textContent = '播放';
  playBtn.setAttribute('aria-pressed', 'false');
  if (tickTimer) {
    clearInterval(tickTimer);
    tickTimer = null;
  }
}

function play() {
  if (state.currentTime >= DURATION) state.currentTime = 0;
  state.playing = true;
  playBtn.textContent = '暂停';
  playBtn.setAttribute('aria-pressed', 'true');
  if (tickTimer) clearInterval(tickTimer);
  // 200ms 一步的合成播放时钟；每一步与字幕渲染同一轮同步完成
  tickTimer = setInterval(() => {
    state.currentTime = Math.min(DURATION, +(state.currentTime + 0.2).toFixed(2));
    if (state.currentTime >= DURATION) pause();
    renderAll();
  }, 200);
}

/* ---------- 编辑提示（隐藏轨同样可用） ---------- */

function openEditor(version) {
  const track = TRACKS[version];
  state.editingVersion = version;
  editorTitle.textContent = `${track.label} · 编辑提示`;
  editorCues.replaceChildren(
    ...track.cues.map((cue) => {
      const li = document.createElement('li');
      const time = document.createElement('span');
      time.className = 'cue-time';
      time.textContent = `${cue.start.toFixed(1)}–${cue.end.toFixed(1)}s`;
      li.append(time, document.createTextNode(cue.text));
      return li;
    })
  );
  editorNote.value = state.notes[version] || '';
  editorSaved.textContent = '';
  editorRoot.hidden = false;
  editorNote.focus();
}

function closeEditor() {
  editorRoot.hidden = true;
  state.editingVersion = null;
}

function saveNote() {
  if (!state.editingVersion) return;
  state.notes[state.editingVersion] = editorNote.value;
  editorSaved.textContent = '已保存（本地内存）';
}

/* ---------- 事件绑定 ---------- */

playBtn.addEventListener('click', () => (state.playing ? pause() : play()));
seekSlider.addEventListener('input', (e) => seek(Number(e.target.value)));

for (const btn of document.querySelectorAll('.select-btn')) {
  btn.addEventListener('click', () => selectVersion(btn.dataset.version));
}
for (const btn of document.querySelectorAll('.edit-btn')) {
  // 不判断是否活跃：隐藏轨的编辑提示必须仍可用
  btn.addEventListener('click', () => openEditor(btn.dataset.version));
}
$('[data-testid="editor-close"]').addEventListener('click', closeEditor);
$('[data-testid="editor-save"]').addEventListener('click', saveNote);
editorRoot.addEventListener('click', (e) => {
  if (e.target === editorRoot) closeEditor();
});

/* ---------- 测试/调试 API（仅本地页面使用） ---------- */

const api = {
  selectVersion,
  seek,
  play,
  pause,
  openEditor,
  closeEditor,
  saveNote,
  loader,
  getState: () => ({ ...state, notes: { ...state.notes } }),
  getNotes: (version) => state.notes[version],
  reset: () => {
    pause();
    state.currentTime = 0;
    state.activeVersion = null;
    state.activeCues = null;
    state.currentToken = 0;
    state.notes = { theatrical: '', director: '' };
    closeEditor();
    loader.resetForColdPage();
    renderAll();
  },
  coldStart: () => {
    api.reset();
    return selectVersion('theatrical');
  }
};

window.__screening = api;

// 初始冷页：默认选用院线版（manual 模式下保持等待，直到测试 flush）
selectVersion('theatrical').then(() => {
  document.dispatchEvent(new CustomEvent('screening:ready', { detail: api }));
});
document.dispatchEvent(new CustomEvent('screening:boot', { detail: api }));
