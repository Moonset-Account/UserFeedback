// 持久诊断缓存：
// - resources 库：构建产物（题面“八份资料”），构建缓存清理只清这里；
// - units 库：私有诊断单元/定位表，随最后一个持有页面关闭而按版本回收；
// 两个库物理隔离，清理构建缓存不得触碰定位表。
import {
  UNIT_COUNT,
  VERSIONS,
  assertKnownVersion,
  compoundKey,
  locateInTable,
  makeResources,
  makeUnits,
  splitCompoundKey,
} from './synthetic.js';
import { assertMinimalRecord } from './minimize.js';
import {
  AccessDeniedError,
  InvalidKeyError,
  StaleUnitError,
  VersionHeldError,
} from './errors.js';
import { clone } from './util.js';

export const STORE_RESOURCES = 'resources';
export const STORE_UNITS = 'units';
const MAX_RECORD_BYTES = 4096;

export class DiagCache {
  constructor(storage) {
    if (!storage || typeof storage.get !== 'function') {
      throw new TypeError('DiagCache 需要存储适配器');
    }
    this.storage = storage;
  }

  // 幂等建版：资料与定位表分别按预期 ID 补缺，因此“清构建缓存后重建”只补资料，
  // 已存在的私有定位表保持不动；并发/中断造成的残缺也会在下次调用时补齐。
  async ensureVersion(version) {
    assertKnownVersion(version);
    await this._fillMissing(STORE_RESOURCES, version, makeResources(version));
    await this._fillMissing(STORE_UNITS, version, makeUnits(version));
    return this.versionStats(version);
  }

  async _fillMissing(store, version, expectedRecords) {
    const existing = new Set(await this._versionKeys(store, version));
    for (const record of expectedRecords) {
      const key = compoundKey(version, record.id);
      if (!existing.has(key)) {
        assertMinimalRecord(record, MAX_RECORD_BYTES);
        await this.storage.put(store, key, record);
      }
    }
  }

  async _versionKeys(store, version) {
    const prefix = `${version}:`;
    const keys = await this.storage.keys(store);
    return keys.filter((key) => key.startsWith(prefix));
  }

  // 读取私有定位表：只允许页面访问其实际持有版本，跨版本一律拒绝（数据最小化/隔离）。
  async readUnit(version, unitId, heldVersion) {
    assertKnownVersion(version);
    if (heldVersion !== version) {
      throw new AccessDeniedError(
        `页面实际持有 ${String(heldVersion)}，禁止读取 ${version} 的私有诊断单元`
      );
    }
    const unit = await this.storage.get(STORE_UNITS, compoundKey(version, unitId));
    if (!unit) throw new StaleUnitError(`定位表 ${version}/${unitId} 已被回收或从未建立`);
    return clone(unit);
  }

  async readResource(version, resourceId) {
    assertKnownVersion(version);
    const resource = await this.storage.get(
      STORE_RESOURCES,
      compoundKey(version, resourceId)
    );
    if (!resource) return undefined;
    return clone(resource);
  }

  async locate(version, unitId, line, column, heldVersion) {
    const unit = await this.readUnit(version, unitId, heldVersion);
    return locateInTable(unit, line, column);
  }

  // 清理构建缓存：仅清空资料库，定位表库完全不参与，因此报错定位能力保持不变。
  async clearBuildCache() {
    const before = await this.storage.count(STORE_RESOURCES);
    await this.storage.clearStore(STORE_RESOURCES);
    return { clearedResources: before, unitsPreserved: await this.storage.count(STORE_UNITS) };
  }

  // 对外的按版本回收：仍有页面实际持有时拒绝回收，防止误删活版本的私有单元。
  async purgeVersionUnits(version, heldVersions) {
    assertKnownVersion(version);
    if (Array.from(heldVersions).includes(version)) {
      throw new VersionHeldError(`版本 ${version} 仍被页面实际持有，禁止回收其定位表`);
    }
    return this._purgeVersionUnitsUnguarded(version);
  }

  // 收敛路径内部使用：调用方（reconcile）已根据登记表判定无人持有。
  async _purgeVersionUnitsUnguarded(version) {
    const keys = await this._versionKeys(STORE_UNITS, version);
    for (const key of keys) await this.storage.delete(STORE_UNITS, key);
    return { version, removedUnitCount: keys.length };
  }

  // 收敛：对照页面实际持有版本集合，回收所有无持有者的版本定位表。
  // 题面场景：旧页关闭后旧版四单元消失；仍被新版页面持有的四单元原样保留。
  async reconcile(heldVersions) {
    const held = new Set(heldVersions);
    const results = [];
    for (const version of VERSIONS) {
      if (!held.has(version)) {
        const keys = await this._versionKeys(STORE_UNITS, version);
        if (keys.length) results.push(await this._purgeVersionUnitsUnguarded(version));
      }
    }
    return results;
  }

  async versionStats(version) {
    assertKnownVersion(version);
    const resourceKeys = await this._versionKeys(STORE_RESOURCES, version);
    const unitKeys = await this._versionKeys(STORE_UNITS, version);
    return {
      version,
      resourceCount: resourceKeys.length,
      unitCount: unitKeys.length,
      resourceIds: resourceKeys.map((key) => splitCompoundKey(key).id).sort(),
      unitIds: unitKeys.map((key) => splitCompoundKey(key).id).sort(),
    };
  }

  // 全量统计（测试与界面核对的权威视图，只含元数据）。
  async stats(heldVersions = []) {
    const resources = [];
    const units = [];
    for (const version of VERSIONS) {
      const vs = await this.versionStats(version);
      for (const id of vs.resourceIds) {
        const record = await this.readResource(version, id);
        resources.push({
          version,
          id,
          sizeBytes: record ? record.sizeBytes : 0,
        });
      }
      for (const id of vs.unitIds) {
        const record = await this.storage.get(STORE_UNITS, compoundKey(version, id));
        units.push({
          version,
          id,
          mappingCount: record ? record.mappingCount : 0,
          private: true,
        });
      }
    }
    return {
      resources,
      units,
      heldVersions: Array.from(heldVersions),
      maxLocationTables: UNIT_COUNT,
    };
  }
}

// 供测试核验“稳定后定位表最多四份”的域常量。
export function maxLocationTables() {
  return UNIT_COUNT;
}

// 键名越界探测的辅助（测试边界用）：非复合键必须被显式拒绝。
export function assertCompoundKeyShape(key) {
  splitCompoundKey(key);
  if (!/^[a-z0-9][a-z0-9.-]{0,63}:[a-z0-9][a-z0-9.-]{0,63}$/.test(key)) {
    throw new InvalidKeyError(`复合键形状非法: ${key}`);
  }
}
