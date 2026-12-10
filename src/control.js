// control.js —— 共享网络控制台（纯前端模拟）
// 两个窗口（iframe）同源，共享 localStorage；本模块提供：
//   1) 在线 / 离线（网络短断）切换
//   2) 请求“滞留”开关：把某端点的请求挂起，直到手动放行，用于确定性复现回执迟到
// 所有状态放在 localStorage，跨窗口通过 storage 事件感知。

const KEY_MODE = 'stamp:control:mode';
const KEY_LATENCY = 'stamp:control:latency';
const HOLD_PREFIX = 'stamp:control:hold:';

function read(key, fallback) {
  const raw = localStorage.getItem(key);
  return raw === null ? fallback : JSON.parse(raw);
}

function write(key, value) {
  localStorage.setItem(key, JSON.stringify(value));
}

const listeners = new Set();

function emit() {
  for (const cb of listeners) {
    try { cb(); } catch (_) { /* 监听器异常不影响调度 */ }
  }
}

window.addEventListener('storage', (e) => {
  if (!e.key) return;
  if (e.key === KEY_MODE || e.key === KEY_LATENCY || e.key.startsWith(HOLD_PREFIX)) {
    emit();
  }
});

export const Control = {
  // ---- 在线状态 ----
  getMode() {
    return read(KEY_MODE, 'online'); // 'online' | 'offline'
  },
  setMode(mode) {
    if (mode !== 'online' && mode !== 'offline') throw new Error('非法网络模式');
    write(KEY_MODE, mode);
    emit();
  },

  // ---- 模拟传输延迟（毫秒），性能测试时可置 0 ----
  getLatency() {
    return read(KEY_LATENCY, 30);
  },
  setLatency(ms) {
    write(KEY_LATENCY, ms);
    emit();
  },

  // ---- 请求滞留（回执迟到注入）----
  // hold 后，该端点的新请求一律挂起；release 后全部放行
  hold(endpoint) {
    write(HOLD_PREFIX + endpoint, true);
    emit();
  },
  release(endpoint) {
    if (endpoint) {
      localStorage.removeItem(HOLD_PREFIX + endpoint);
    } else {
      for (const key of Object.keys(localStorage)) {
        if (key.startsWith(HOLD_PREFIX)) localStorage.removeItem(key);
      }
    }
    emit();
  },
  isHeld(endpoint) {
    return read(HOLD_PREFIX + endpoint, false) === true;
  },

  // ---- 观测 ----
  onChange(cb) {
    listeners.add(cb);
    return () => listeners.delete(cb);
  },

  reset() {
    write(KEY_MODE, 'online');
    write(KEY_LATENCY, 30);
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(HOLD_PREFIX)) localStorage.removeItem(key);
    }
    emit();
  },
};

export class NetworkError extends Error {
  constructor(endpoint) {
    super(`网络短断：${endpoint} 请求未能到达印厂`);
    this.name = 'NetworkError';
    this.endpoint = endpoint;
  }
}
