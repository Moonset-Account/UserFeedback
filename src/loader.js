// 本地“文件加载器”：用 Promise + 定时器模拟字幕轨文件到达，
// 支持 manual 模式（测试里用 flush 精确控制后到顺序，复现“旧轨后到”）。
import { TRACKS } from './data.js';

const MODE = (() => {
  const params = new URLSearchParams(location.search);
  return params.get('loadMode') === 'manual' ? 'manual' : 'timed';
})();

const TIMED_DELAY_MS = 320;

class TrackLoader {
  constructor() {
    this.cache = new Map();          // version -> cues
    this.inflight = new Map();       // version -> { token, resolve }
    this.manualQueue = new Map();    // version -> token（manual 模式下等待 flush）
    this.seq = 0;
    this.mode = MODE;
  }

  // 返回 { token, promise }；调用方凭 token 判断响应是否仍是“最近一次选择”。
  request(version) {
    if (this.cache.has(version)) {
      const token = ++this.seq;
      return { token, promise: Promise.resolve(this.cache.get(version)) };
    }
    if (this.inflight.has(version)) {
      return this.inflight.get(version);
    }

    const token = ++this.seq;
    const promise = new Promise((resolve) => {
      const entry = { token, resolve };
      this.inflight.set(version, entry);
      if (this.mode === 'manual') {
        this.manualQueue.set(version, entry);
      } else {
        setTimeout(() => this.#deliver(version, entry), TIMED_DELAY_MS);
      }
    });
    return { token, promise };
  }

  #deliver(version, entry) {
    // 深拷贝，避免调用方意外改到“文件”内容
    const payload = structuredClone(TRACKS[version].cues);
    this.cache.set(version, payload);
    this.inflight.delete(version);
    this.manualQueue.delete(version);
    entry.resolve(payload);
  }

  // 测试钩子：让某个版本的等待中响应立即到达；返回该次投递的 token
  flush(version) {
    const entry = this.manualQueue.get(version) || this.inflight.get(version);
    if (!entry) return null;
    this.#deliver(version, entry);
    return entry.token;
  }

  // 测试钩子：按当前队列顺序投递全部等待响应（先排队的先到）
  flushAll() {
    const versions = [...this.manualQueue.keys()];
    return versions.map((v) => ({ version: v, token: this.flush(v) }));
  }

  isCached(version) { return this.cache.has(version); }
  isInflight(version) { return this.inflight.has(version); }
  // 测试钩子：冷页复位。先让在途请求安全结算（避免悬挂 Promise），再清空缓存。
  resetForColdPage() {
    for (const version of [...this.inflight.keys()]) {
      this.#deliver(version, this.inflight.get(version));
    }
    this.cache.clear();
    this.inflight.clear();
    this.manualQueue.clear();
  }
}

export const loader = new TrackLoader();
