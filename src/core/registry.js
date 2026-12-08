// 页面持有登记表：记录每个页面实例当前“实际持有”的版本与最近心跳时间。
// 清理决策只依据这里的实际持有状态，而不是页面自称或加载顺序。
import { VERSIONS, assertKnownVersion, assertSafeKey } from './synthetic.js';

export const HOLDER_TTL_MS = 4000;

export class HolderRegistry {
  constructor(backend, ttlMs = HOLDER_TTL_MS, now = () => Date.now()) {
    if (!backend || typeof backend.read !== 'function' || typeof backend.write !== 'function') {
      throw new TypeError('HolderRegistry 需要可读写的 backend');
    }
    this.backend = backend;
    this.ttlMs = ttlMs;
    this.now = now;
  }

  _load() {
    const raw = this.backend.read();
    return raw && typeof raw === 'object' ? raw : { holders: {} };
  }

  _save(state) {
    this.backend.write(state);
  }

  // 页面首次注册：pageId 与版本都校验，登记即代表该页实际持有该版本。
  register(pageId, version, now = this.now()) {
    assertSafeKey(pageId);
    assertKnownVersion(version);
    const state = this._load();
    state.holders[pageId] = { pageId, version, lastHeartbeat: now };
    this._save(state);
    return this.snapshot(now);
  }

  // 页面切换版本：以切换后的实际持有版本覆盖登记（版本次序改变时据此核对）。
  updateVersion(pageId, version, now = this.now()) {
    assertSafeKey(pageId);
    assertKnownVersion(version);
    const state = this._load();
    if (!state.holders[pageId]) {
      return this.register(pageId, version, now);
    }
    state.holders[pageId] = { ...state.holders[pageId], version, lastHeartbeat: now };
    this._save(state);
    return this.snapshot(now);
  }

  heartbeat(pageId, now = this.now()) {
    assertSafeKey(pageId);
    const state = this._load();
    const holder = state.holders[pageId];
    if (!holder) return this.snapshot(now);
    holder.lastHeartbeat = now;
    this._save(state);
    return this.snapshot(now);
  }

  // 页面正常关闭：同步移除登记，随后由缓存层按实际持有情况收敛。
  offboard(pageId, now = this.now()) {
    assertSafeKey(pageId);
    const state = this._load();
    delete state.holders[pageId];
    this._save(state);
    return this.snapshot(now);
  }

  isHolderLive(entry, now = this.now()) {
    return Boolean(entry) && now - entry.lastHeartbeat <= this.ttlMs;
  }

  reaper(now = this.now()) {
    const state = this._load();
    const removed = [];
    for (const [pageId, entry] of Object.entries(state.holders)) {
      if (!this.isHolderLive(entry, now)) {
        delete state.holders[pageId];
        removed.push({ pageId, version: entry.version });
      }
    }
    if (removed.length) this._save(state);
    return { removed, snapshot: this.snapshot(now) };
  }

  snapshot(now = this.now()) {
    const state = this._load();
    const holders = {};
    const heldVersions = new Set();
    for (const [pageId, entry] of Object.entries(state.holders)) {
      if (this.isHolderLive(entry, now)) {
        holders[pageId] = { pageId, version: entry.version, lastHeartbeat: entry.lastHeartbeat };
        heldVersions.add(entry.version);
      }
    }
    return {
      holders,
      heldVersions: VERSIONS.filter((version) => heldVersions.has(version)),
    };
  }

  isVersionHeld(version, now = this.now()) {
    assertKnownVersion(version);
    return this.snapshot(now).heldVersions.includes(version);
  }
}
