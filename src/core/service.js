// 单个页面对外的诊断服务门面。
// 一个服务实例绑定一个页面实例与它“当前实际持有”的版本；
// 所有私有定位表读取都携带实际持有版本做隔离判定。
import { DiagCache } from './cache.js';
import { HolderRegistry } from './registry.js';
import {
  RESOURCE_COUNT,
  UNIT_COUNT,
  assertKnownVersion,
  assertSafeKey,
  sampleQueries,
} from './synthetic.js';

export class DiagnosticService {
  constructor({ pageId, version, storage, registryBackend, now, ttlMs }) {
    assertSafeKey(pageId);
    assertKnownVersion(version);
    this.pageId = pageId;
    this.heldVersion = version;
    this.closed = false;
    this.cache = new DiagCache(storage);
    this.registry = new HolderRegistry(registryBackend, ttlMs, now);
  }

  // 页面启动：登记实际持有版本，并确保该版资料与四个私有单元就位（幂等）。
  async boot() {
    this._assertOpen();
    this.registry.register(this.pageId, this.heldVersion);
    const versionStats = await this.cache.ensureVersion(this.heldVersion);
    return {
      pageId: this.pageId,
      heldVersion: this.heldVersion,
      versionStats,
      holders: this.registry.snapshot(),
    };
  }

  heartbeat() {
    this._assertOpen();
    return this.registry.heartbeat(this.pageId);
  }

  // 页面在不关闭的情况下切到另一版本：登记表更新为实际持有版本，
  // 并确保新版本的资料/单元就位；收敛动作由 reconcile 统一处理。
  async switchVersion(nextVersion) {
    this._assertOpen();
    assertKnownVersion(nextVersion);
    this.registry.updateVersion(this.pageId, nextVersion);
    this.heldVersion = nextVersion;
    const versionStats = await this.cache.ensureVersion(nextVersion);
    return {
      pageId: this.pageId,
      heldVersion: this.heldVersion,
      versionStats,
      holders: this.registry.snapshot(),
    };
  }

  // 定位报错：只能定位本页实际持有版本的私有单元。
  async locateError(unitId, line, column) {
    this._assertOpen();
    const location = await this.cache.locate(
      this.heldVersion,
      unitId,
      line,
      column,
      this.heldVersion
    );
    return location;
  }

  sampleQueries() {
    this._assertOpen();
    return sampleQueries(this.heldVersion);
  }

  // 跨版本探测：显式尝试读取另一版本的私有单元，必须被拒绝（防御性验证）。
  async probeOtherVersion(otherVersion, unitId) {
    this._assertOpen();
    assertKnownVersion(otherVersion);
    return this.cache.readUnit(otherVersion, unitId, this.heldVersion);
  }

  // 清理构建缓存：只清资料，定位表保留；再次建版时资料自动补建。
  async clearBuildCache() {
    this._assertOpen();
    return this.cache.clearBuildCache();
  }

  // 页面关闭：同步摘除持有登记，再按“剩余实际持有版本”收敛定位表。
  // 题面：旧页关闭 -> 旧版四单元消失；资料仍留在持久缓存中。
  async close() {
    if (this.closed) {
      return { pageId: this.pageId, alreadyClosed: true, purged: [] };
    }
    this.registry.offboard(this.pageId);
    const snapshot = this.registry.snapshot();
    const purged = await this.cache.reconcile(snapshot.heldVersions);
    this.closed = true;
    return {
      pageId: this.pageId,
      heldVersionsAfterClose: snapshot.heldVersions,
      purged,
    };
  }

  // 任何存储事件/心跳轮询后都可调用的幂等收敛。
  async reconcile() {
    const snapshot = this.registry.snapshot();
    const purged = await this.cache.reconcile(snapshot.heldVersions);
    return { heldVersions: snapshot.heldVersions, purged };
  }

  async stats() {
    const snapshot = this.registry.snapshot();
    const cacheStats = await this.cache.stats(snapshot.heldVersions);
    return {
      pageId: this.pageId,
      heldVersion: this.heldVersion,
      closed: this.closed,
      holders: snapshot,
      cache: cacheStats,
      invariants: {
        resourcesPerVersion: RESOURCE_COUNT,
        unitsPerVersion: UNIT_COUNT,
        maxLocationTablesWhenStable: UNIT_COUNT,
      },
    };
  }

  _assertOpen() {
    if (this.closed) {
      throw new Error(`页面 ${this.pageId} 已关闭，不能再执行诊断操作`);
    }
  }
}
