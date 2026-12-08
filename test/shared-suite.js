// 同构测试套件：只依赖项目自身的内存适配器与可控时钟，
// 同一批用例同时在 Node（node test/node-tests.js）与浏览器（tests.html）执行。
import { MemoryStorageAdapter, MemoryRegistryBackend } from '../src/adapters/memory.js';
import { DiagnosticService } from '../src/core/service.js';
import { DiagCache, STORE_RESOURCES, STORE_UNITS } from '../src/core/cache.js';
import { HolderRegistry, HOLDER_TTL_MS } from '../src/core/registry.js';
import {
  VERSIONS,
  RESOURCE_COUNT,
  UNIT_COUNT,
  assertSafeKey,
  compoundKey,
  containsExternalReference,
  makeLocationTable,
  locateInTable,
} from '../src/core/synthetic.js';
import {
  assertMinimalRecord,
  minimalSnapshot,
  sanitizeResource,
  sanitizeUnit,
} from '../src/core/minimize.js';
import { summarizeTimings } from '../src/core/util.js';
import {
  ExternalReferenceError,
  OversizePayloadError,
} from '../src/core/errors.js';

class AssertionError extends Error {}

export const assert = {
  ok(condition, message) {
    if (!condition) throw new AssertionError(message || '期望条件为真');
  },
  eq(actual, expected, message) {
    const a = JSON.stringify(actual);
    const b = JSON.stringify(expected);
    if (a !== b) {
      throw new AssertionError(`${message || '相等断言失败'}\n  实际: ${a}\n  期望: ${b}`);
    }
  },
  async throws(code, fn, message) {
    let caught = null;
    try {
      await fn();
    } catch (error) {
      caught = error;
    }
    if (!caught) throw new AssertionError(`${message || '期望抛错'}，但调用成功`);
    if (caught.code !== code) {
      throw new AssertionError(
        `${message || '错误码不符'}：期望 ${code}，实际 ${caught.code || caught.name}`
      );
    }
  },
  async throwsName(name, fn, message) {
    let caught = null;
    try {
      await fn();
    } catch (error) {
      caught = error;
    }
    if (!caught) throw new AssertionError(`${message || '期望抛错'}，但调用成功`);
    if (caught.name !== name) {
      throw new AssertionError(
        `${message || '错误名不符'}：期望 ${name}，实际 ${caught.name}`
      );
    }
  },
};

function createEnv(ttlMs = HOLDER_TTL_MS) {
  const storage = new MemoryStorageAdapter();
  const registryBackend = new MemoryRegistryBackend();
  const clock = { now: 1_000_000 };
  const pages = new Map();

  async function openPage(pageId, version) {
    const service = new DiagnosticService({
      pageId,
      version,
      storage,
      registryBackend,
      ttlMs,
      now: () => clock.now,
    });
    await service.boot();
    pages.set(pageId, service);
    return service;
  }

  return {
    storage,
    registryBackend,
    clock,
    pages,
    openPage,
    cache: new DiagCache(storage),
    registry: new HolderRegistry(registryBackend, ttlMs, () => clock.now),
    async counts() {
      return {
        resources: await storage.count(STORE_RESOURCES),
        units: await storage.count(STORE_UNITS),
      };
    },
  };
}

export const suite = [
  {
    name: '正常流程：两版页面同时打开后持久缓存为八份资料与八个私有单元',
    async run() {
      const env = createEnv();
      await env.openPage('page-old', 'old-1.0');
      await env.openPage('page-new', 'new-2.0');
      const counts = await env.counts();
      assert.eq(counts, { resources: 8, units: 8 }, '两版各四份资料、四个单元');
      const snapshot = env.registry.snapshot();
      assert.eq(snapshot.heldVersions, ['old-1.0', 'new-2.0'], '持有次序按页面实际版本登记');
      assert.eq(Object.keys(snapshot.holders).sort(), ['page-new', 'page-old']);
    },
  },
  {
    name: '正常流程：清理构建缓存只删资料，八个定位表保留且两版仍能定位',
    async run() {
      const env = createEnv();
      const oldPage = await env.openPage('page-old', 'old-1.0');
      const newPage = await env.openPage('page-new', 'new-2.0');

      const result = await oldPage.clearBuildCache();
      assert.eq(result.clearedResources, 8, '构建缓存中的八份资料被清空');
      assert.eq(result.unitsPreserved, 8, '定位表一份不少');
      assert.eq(await env.counts(), { resources: 0, units: 8 });

      const oldQuery = oldPage.sampleQueries()[0];
      const newQuery = newPage.sampleQueries()[0];
      const oldLocation = await oldPage.locateError(
        oldQuery.unitId,
        oldQuery.line,
        oldQuery.column
      );
      const newLocation = await newPage.locateError(
        newQuery.unitId,
        newQuery.line,
        newQuery.column
      );
      assert.ok(oldLocation && oldLocation.exact, '旧版清缓存后仍可精确定位');
      assert.ok(newLocation && newLocation.exact, '新版清缓存后仍可精确定位');

      await env.cache.ensureVersion('old-1.0');
      await env.cache.ensureVersion('new-2.0');
      assert.eq(await env.counts(), { resources: 8, units: 8 }, '资料补建、定位表未被重建覆盖');
    },
  },
  {
    name: '正常流程：关闭旧页后资料仍在、旧版四单元消失、新版四单元仍可定位',
    async run() {
      const env = createEnv();
      const oldPage = await env.openPage('page-old', 'old-1.0');
      const newPage = await env.openPage('page-new', 'new-2.0');

      const closeResult = await oldPage.close();
      assert.eq(closeResult.heldVersionsAfterClose, ['new-2.0']);
      assert.eq(closeResult.purged, [{ version: 'old-1.0', removedUnitCount: 4 }]);

      const counts = await env.counts();
      assert.eq(counts, { resources: 8, units: 4 }, '八份资料保留，仅新版四份定位表留下');

      const stats = await env.cache.stats(['new-2.0']);
      assert.ok(stats.units.every((unit) => unit.version === 'new-2.0'), '剩余定位表全部属于新版');
      const query = newPage.sampleQueries()[0];
      const location = await newPage.locateError(query.unitId, query.line, query.column);
      assert.ok(location && location.version === 'new-2.0', '新版页面实际执行的单元仍能定位');
    },
  },
  {
    name: '不变量：稳定后的持久缓存最多四份定位表',
    async run() {
      const env = createEnv();
      const oldPage = await env.openPage('page-old', 'old-1.0');
      await env.openPage('page-new', 'new-2.0');
      await oldPage.close();
      const counts = await env.counts();
      assert.ok(counts.units <= UNIT_COUNT, `定位表 ${counts.units} 份超过上限 ${UNIT_COUNT}`);
      const stats = await env.cache.stats(['new-2.0']);
      assert.eq(stats.units.length, UNIT_COUNT);
    },
  },
  {
    name: '版本次序：页面切换版本后按实际持有版本核对并收敛旧单元',
    async run() {
      const env = createEnv();
      const pageA = await env.openPage('page-a', 'old-1.0');
      const pageB = await env.openPage('page-b', 'new-2.0');

      await pageA.switchVersion('new-2.0');
      const reconcileA = await pageA.reconcile();
      assert.eq(reconcileA.heldVersions, ['new-2.0'], '两页实际持有版本均为新版');
      assert.eq(reconcileA.purged, [{ version: 'old-1.0', removedUnitCount: 4 }]);
      assert.eq(await env.counts(), { resources: 8, units: 4 });

      await pageA.switchVersion('old-1.0');
      assert.eq(await env.counts(), { resources: 8, units: 8 }, '切回旧版后旧单元按版重新建立');
      await pageB.switchVersion('old-1.0');
      const reconcileB = await pageB.reconcile();
      assert.eq(reconcileB.heldVersions, ['old-1.0']);
      assert.eq(reconcileB.purged, [{ version: 'new-2.0', removedUnitCount: 4 }]);
      assert.eq(await env.counts(), { resources: 8, units: 4 }, '只剩旧版四份定位表');
    },
  },
  {
    name: '防御：页面禁止读取非实际持有版本的私有诊断单元',
    async run() {
      const env = createEnv();
      const oldPage = await env.openPage('page-old', 'old-1.0');
      await env.openPage('page-new', 'new-2.0');
      await assert.throws('ACCESS_DENIED', () =>
        oldPage.probeOtherVersion('new-2.0', 'diag-unit-1')
      );
      await assert.throws('ACCESS_DENIED', () =>
        env.cache.readUnit('new-2.0', 'diag-unit-1', 'old-1.0')
      );
    },
  },
  {
    name: '防御：仍被页面实际持有的版本禁止回收定位表',
    async run() {
      const env = createEnv();
      await env.openPage('page-old', 'old-1.0');
      await assert.throws('VERSION_HELD', () =>
        env.cache.purgeVersionUnits('old-1.0', ['old-1.0'])
      );
      const result = await env.cache.purgeVersionUnits('old-1.0', []);
      assert.eq(result.removedUnitCount, 4, '无人持有时同一路径允许回收');
    },
  },
  {
    name: '边界：非法键名、未知版本与复合键注入全部拒绝',
    async run() {
      await assert.throws('INVALID_KEY', () => assertSafeKey('../etc/passwd'));
      await assert.throws('INVALID_KEY', () => assertSafeKey('old-1.0:diag-unit-1'));
      await assert.throws('INVALID_KEY', () => assertSafeKey(''));
      await assert.throws('UNKNOWN_VERSION', () => compoundKey('v9', 'diag-unit-1'));
      assert.eq(compoundKey('old-1.0', 'diag-unit-1'), 'old-1.0:diag-unit-1');
    },
  },
  {
    name: '边界：定位表精确命中、边界回退与早于全部映射三种结果',
    async run() {
      const table = makeLocationTable('old-1.0', 0);
      const first = table.mappings[0];
      const exact = locateInTable(table, first.generated.line, first.generated.column);
      assert.ok(exact.exact, '映射点坐标必须精确命中');

      const fallback = locateInTable(table, first.generated.line, first.generated.column + 1);
      assert.ok(fallback && !fallback.exact, '映射点之后一列应回退到最近的不晚于映射');
      assert.eq(fallback.symbol, first.symbol);

      const none = locateInTable(table, 1, 0);
      assert.eq(none, null, '早于首条映射的位置无结果');
    },
  },
  {
    name: '边界：ensureVersion 重复执行保持四份资料与四个单元不变（幂等）',
    async run() {
      const env = createEnv();
      await env.cache.ensureVersion('new-2.0');
      await env.cache.ensureVersion('new-2.0');
      await env.cache.ensureVersion('new-2.0');
      const stats = await env.cache.versionStats('new-2.0');
      assert.eq(stats.resourceCount, RESOURCE_COUNT);
      assert.eq(stats.unitCount, UNIT_COUNT);
    },
  },
  {
    name: '边界：关闭页面重复执行幂等，关闭后再操作被拒绝',
    async run() {
      const env = createEnv();
      const page = await env.openPage('page-old', 'old-1.0');
      const first = await page.close();
      const second = await page.close();
      assert.ok(!first.alreadyClosed, '首次关闭执行实际收敛');
      assert.eq(second.alreadyClosed, true, '再次关闭为幂等空操作');
      await assert.throwsName('Error', () => page.locateError('diag-unit-1', 2, 0));
    },
  },
  {
    name: '边界：心跳超时的失效页面被回收，其版本定位表随之收敛',
    async run() {
      const ttlMs = 4000;
      const env = createEnv(ttlMs);
      await env.openPage('page-old', 'old-1.0');
      const newPage = await env.openPage('page-new', 'new-2.0');

      env.clock.now += ttlMs + 1;
      const { removed } = env.registry.reaper(env.clock.now);
      assert.eq(
        removed.map((entry) => entry.pageId).sort(),
        ['page-new', 'page-old'],
        '超过 TTL 未心跳的页面全部失效'
      );
      // 模拟新版页面仍存活并继续心跳：重新登记新版。
      newPage.registry.register('page-new', 'new-2.0', env.clock.now);
      const reconcile = await newPage.reconcile();
      assert.eq(reconcile.heldVersions, ['new-2.0']);
      assert.eq(reconcile.purged, [{ version: 'old-1.0', removedUnitCount: 4 }]);
      assert.eq(await env.counts(), { resources: 8, units: 4 });
    },
  },
  {
    name: '数据最小化：对外快照不含资料正文与映射细节，外部引用/超体积被拒绝',
    async run() {
      const env = createEnv();
      await env.openPage('page-new', 'new-2.0');
      const stats = await env.cache.stats(['new-2.0']);
      const snapshot = minimalSnapshot(stats);
      const text = JSON.stringify(snapshot);
      assert.ok(!text.includes('body'), '快照不得包含资料正文');
      assert.ok(!text.includes('mappings'), '快照不得包含完整映射');
      assert.eq(snapshot.totals.unitCount, UNIT_COUNT);

      const resource = (await env.cache.versionStats('new-2.0')).resourceIds[0];
      const fullResource = await env.cache.readResource('new-2.0', resource);
      assert.ok('body' in fullResource, '内部读取仍可取得完整资料');
      assert.ok(!('body' in sanitizeResource(fullResource)), '脱敏视图去掉正文');
      assert.ok(!('mappings' in sanitizeUnit(makeLocationTable('new-2.0', 0))));

      assert.ok(containsExternalReference('see https://example.test/x'));
      await assert.throws('EXTERNAL_REFERENCE', () =>
        assertMinimalRecord({ note: 'https://example.test/leak' })
      );
      assert.ok(
        new ExternalReferenceError('x') instanceof Error &&
          new OversizePayloadError('x') instanceof Error
      );
      await assert.throws('OVERSIZE_PAYLOAD', () =>
        assertMinimalRecord({ big: 'x'.repeat(5000) }, 1024)
      );
    },
  },
  {
    name: '防御：合成资料与定位表内容不含任何外部引用',
    async run() {
      for (const version of VERSIONS) {
        const env = createEnv();
        await env.cache.ensureVersion(version);
        const raw = await env.storage.snapshot(STORE_RESOURCES);
        for (const record of Object.values(raw)) {
          assert.ok(!containsExternalReference(record.body), `${version} 资料无外部引用`);
        }
        const units = await env.storage.snapshot(STORE_UNITS);
        for (const record of Object.values(units)) {
          assert.ok(!containsExternalReference(JSON.stringify(record)), `${version} 单元无外部引用`);
        }
      }
    },
  },
  {
    name: '性能：连续 500 次定位与 200 次幂等建版的耗时处于有界区间',
    async run() {
      const env = createEnv();
      const page = await env.openPage('page-new', 'new-2.0');
      const query = page.sampleQueries()[0];

      const locateTimings = [];
      for (let i = 0; i < 500; i++) {
        const start = startTimer();
        await page.locateError(query.unitId, query.line, query.column);
        locateTimings.push(elapsedMs(start));
      }
      const locateSummary = summarizeTimings(locateTimings);

      const ensureTimings = [];
      for (let i = 0; i < 200; i++) {
        const start = startTimer();
        await env.cache.ensureVersion('new-2.0');
        ensureTimings.push(elapsedMs(start));
      }
      const ensureSummary = summarizeTimings(ensureTimings);

      assert.ok(locateSummary.p95 < 25, `定位 p95=${locateSummary.p95.toFixed(3)}ms 应小于 25ms`);
      assert.ok(ensureSummary.p95 < 15, `幂等建版 p95=${ensureSummary.p95.toFixed(3)}ms 应小于 15ms`);
      assert.eq(await env.counts(), { resources: 4, units: 4 }, '压力循环后缓存规模不膨胀');
      return { locateSummary, ensureSummary };
    },
  },
];

// 计时小工具：Node 16 没有稳定的 performance.now 全局，用 hrtime；浏览器走 performance.now。
const hrtime = typeof process !== 'undefined' && process.hrtime ? process.hrtime : null;

function startTimer() {
  return hrtime ? hrtime.bigint() : performance.now();
}

function elapsedMs(start) {
  if (typeof start === 'bigint') {
    return Number(hrtime.bigint() - start) / 1e6;
  }
  return performance.now() - start;
}

export { createEnv, AssertionError };
