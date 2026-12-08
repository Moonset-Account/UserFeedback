// 页面应用：一个 page.html 实例代表一个打开的诊断页面（旧版或新版）。
// 既可人工独立打开操作，也可被测试页以同源 iframe 承载并通过 postMessage RPC 驱动。
import { DiagnosticService } from '../core/service.js';
import { IDBStorageAdapter } from '../adapters/idb.js';
import { LocalRegistryBackend } from '../adapters/local-storage.js';
import {
  minimalSnapshot,
  sanitizeLocation,
  sanitizeResource,
  sanitizeUnit,
} from '../core/minimize.js';
import { DiagError } from '../core/errors.js';

const params = new URLSearchParams(location.search);
const pageId = params.get('page') || `page-${Math.random().toString(36).slice(2, 10)}`;
const initialVersion = params.get('version') || 'old-1.0';

const storage = new IDBStorageAdapter();
const registryBackend = new LocalRegistryBackend();
const service = new DiagnosticService({ pageId, version: initialVersion, storage, registryBackend });

const HEARTBEAT_MS = 1000;
const REAPER_MS = 1500;
let heartbeatTimer = 0;
let reaperTimer = 0;

function el(id) {
  return document.getElementById(id);
}

async function publicStats() {
  const stats = await service.stats();
  return {
    pageId: stats.pageId,
    heldVersion: stats.heldVersion,
    closed: stats.closed,
    holders: stats.holders,
    invariants: stats.invariants,
    cache: minimalSnapshot(stats.cache),
  };
}

async function render() {
  const stats = await publicStats();
  el('pageId').textContent = stats.pageId;
  el('heldVersion').textContent = stats.closed ? '(已关闭)' : stats.heldVersion;
  el('holderList').textContent = stats.holders.heldVersions.join(', ') || '(无)';
  const unitLines = stats.cache.units.map(
    (unit) => `${unit.version} / ${unit.id}（映射 ${unit.mappingCount} 条，私有）`
  );
  el('unitList').innerHTML = unitLines.length
    ? unitLines.map((line) => `<li>${line}</li>`).join('')
    : '<li>(无定位表)</li>';
  const resourceLines = stats.cache.resources.map(
    (resource) => `${resource.version} / ${resource.id}（${resource.sizeBytes} 字节）`
  );
  el('resourceList').innerHTML = resourceLines.length
    ? resourceLines.map((line) => `<li>${line}</li>`).join('')
    : '<li>(构建缓存已清空)</li>';
  el('totals').textContent =
    `资料 ${stats.cache.totals.resourceCount} 份 / 定位表 ${stats.cache.totals.unitCount} 份` +
    `（稳定上限 ${stats.cache.totals.maxLocationTables}）`;
}

function logLine(message) {
  const box = el('log');
  const time = new Date().toLocaleTimeString();
  box.textContent = `[${time}] ${message}\n` + box.textContent;
}

async function locateFromForm() {
  const unitId = el('unitId').value.trim();
  const line = Number(el('line').value);
  const column = Number(el('column').value);
  try {
    const location = await service.locateError(unitId, line, column);
    if (!location) {
      logLine(`定位无结果：${unitId} @${line}:${column}（早于全部映射）`);
      return;
    }
    const safe = sanitizeLocation(location);
    logLine(
      `定位成功（${safe.exact ? '精确' : '边界回退'}）：${safe.unitId} -> ` +
        `${safe.original.file}:${safe.original.line}:${safe.original.column} #${safe.symbol}`
    );
  } catch (error) {
    logLine(`定位失败：${error.code || error.name} ${error.message}`);
  }
}

async function handleAction(action, payload = {}) {
  switch (action) {
    case 'init':
      return service.boot();
    case 'stats':
      return publicStats();
    case 'samples':
      return service.sampleQueries();
    case 'locate':
      return service.locateError(payload.unitId, Number(payload.line), Number(payload.column));
    case 'clearBuildCache':
      return service.clearBuildCache();
    case 'switchVersion':
      return service.switchVersion(payload.version);
    case 'probe':
      // 预期抛 ACCESS_DENIED，由 RPC 层把错误码回传给调用方做断言。
      return service.probeOtherVersion(payload.version, payload.unitId);
    case 'reconcile':
      return service.reconcile();
    case 'close':
      return service.close();
    case 'ping':
      return { pageId, alive: true, heldVersion: service.heldVersion, closed: service.closed };
    default:
      throw new DiagError('UNKNOWN_ACTION', `未知动作: ${action}`);
  }
}

// 同源 RPC：只接受与本页同源的消息，回复也只发回本来源。
window.addEventListener('message', async (event) => {
  if (event.origin !== location.origin) return;
  const data = event.data;
  if (!data || data.channel !== 'diag-rpc' || !data.requestId) return;
  let result;
  let error = null;
  try {
    result = await handleAction(data.action, data.payload || {});
  } catch (caught) {
    error = { name: caught.name, code: caught.code || null, message: caught.message };
  }
  event.source.postMessage(
    { channel: 'diag-rpc', requestId: data.requestId, ok: !error, result, error },
    location.origin
  );
});

function startTimers() {
  heartbeatTimer = setInterval(() => {
    if (!service.closed) service.heartbeat();
  }, HEARTBEAT_MS);
  reaperTimer = setInterval(async () => {
    if (service.closed) return;
    const { removed } = service.registry.reaper();
    if (removed.length) logLine(`心跳回收失效页面: ${removed.map((r) => r.pageId).join(', ')}`);
    await service.reconcile();
    await render();
  }, REAPER_MS);
}

// 其它标签页变更登记时，本页立即按实际持有版本收敛。
window.addEventListener('storage', async (event) => {
  if (!event.key || !event.key.startsWith('diag.holder-registry')) return;
  await service.reconcile();
  await render();
});

// 页面终止前同步摘除持有登记（localStorage 可同步落盘）；
// 异步收敛由仍存活的其它页面经 storage 事件完成。unload 作为 pagehide 的兜底，
// offboard 对已摘除的页面是幂等的。
function offboardOnUnload() {
  try {
    service.registry.offboard(pageId);
  } catch {
    /* 页面终止路径下忽略登记异常 */
  }
}
window.addEventListener('pagehide', offboardOnUnload);
window.addEventListener('unload', offboardOnUnload);

function bindUi() {
  el('btnLocate').addEventListener('click', locateFromForm);
  el('btnClearBuild').addEventListener('click', async () => {
    const result = await service.clearBuildCache();
    logLine(`清理构建缓存：删除资料 ${result.clearedResources} 份，定位表保留 ${result.unitsPreserved} 份`);
    await render();
  });
  el('btnSwitch').addEventListener('click', async () => {
    const next = el('switchVersion').value;
    await service.switchVersion(next);
    logLine(`页面已切换实际持有版本 -> ${next}`);
    await render();
  });
  el('btnClose').addEventListener('click', async () => {
    const result = await service.close();
    clearInterval(heartbeatTimer);
    clearInterval(reaperTimer);
    logLine(`页面关闭，回收定位表: ${JSON.stringify(result.purged)}`);
    await render();
  });
  el('btnRefresh').addEventListener('click', render);
}

async function main() {
  bindUi();
  el('switchVersion').value = initialVersion === 'old-1.0' ? 'new-2.0' : 'old-1.0';
  await service.boot();
  logLine(`页面启动：${pageId} 实际持有 ${initialVersion}`);
  startTimers();
  await render();
  // 通知父页（若有）本页已完成启动。
  if (window.parent !== window) {
    window.parent.postMessage({ channel: 'diag-page-ready', pageId }, location.origin);
  }
}

main().catch((error) => {
  logLine(`启动失败：${error.code || error.name} ${error.message}`);
});

// 供同源控制台手动调用（仅调试便利，数据仍走最小化视图）。
globalThis.diagPage = {
  pageId,
  service,
  stats: publicStats,
  sanitizeResource,
  sanitizeUnit,
};
