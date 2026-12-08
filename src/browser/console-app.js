// 演示控制台：承载旧版/新版两个真实页面 iframe，提供重置、重载、关闭旧页与缓存视图。
import { IDBStorageAdapter } from '../adapters/idb.js';
import {
  LocalRegistryBackend,
  resetAllPersistentState,
} from '../adapters/local-storage.js';
import { DiagCache } from '../core/cache.js';
import { minimalSnapshot } from '../core/minimize.js';
import { HolderRegistry } from '../core/registry.js';

const storage = new IDBStorageAdapter();
const registryBackend = new LocalRegistryBackend();
const cache = new DiagCache(storage);
const registry = new HolderRegistry(registryBackend);

const frameOld = document.getElementById('frameOld');
const frameNew = document.getElementById('frameNew');

function loadFrames() {
  frameOld.src = '/page.html?page=console-old&version=old-1.0';
  frameNew.src = '/page.html?page=console-new&version=new-2.0';
}

async function refreshState() {
  const heldVersions = registry.snapshot().heldVersions;
  const stats = await cache.stats(heldVersions);
  const snapshot = minimalSnapshot(stats);
  const view = document.getElementById('stateView');
  const unitRows = snapshot.units
    .map((unit) => `<tr><td>${unit.version}</td><td>${unit.id}</td><td>${unit.mappingCount}</td><td>私有</td></tr>`)
    .join('');
  const resourceRows = snapshot.resources
    .map((resource) => `<tr><td>${resource.version}</td><td>${resource.id}</td><td>${resource.sizeBytes}B</td></tr>`)
    .join('');
  view.innerHTML = `
    <p class="global-summary">
      实际持有版本：<strong>${snapshot.totals.heldVersions.join(', ') || '(无)'}</strong>
      ｜资料 <strong>${snapshot.totals.resourceCount}</strong> 份
      ｜定位表 <strong>${snapshot.totals.unitCount}</strong> 份（稳定上限 ${snapshot.totals.maxLocationTables}）
    </p>
    <div class="console-grid state-grid">
      <div>
        <h2 class="hint state-heading">私有定位表（units 库）</h2>
        <table><thead><tr><th>版本</th><th>单元</th><th>映射数</th><th>可见性</th></tr></thead>
        <tbody>${unitRows || '<tr><td colspan="4">(空)</td></tr>'}</tbody></table>
      </div>
      <div>
        <h2 class="hint state-heading">构建资料（resources 库）</h2>
        <table><thead><tr><th>版本</th><th>资料</th><th>体积</th></tr></thead>
        <tbody>${resourceRows || '<tr><td colspan="3">(构建缓存已清空)</td></tr>'}</tbody></table>
      </div>
    </div>`;
}

document.getElementById('btnReset').addEventListener('click', async () => {
  await resetAllPersistentState(storage, registryBackend);
  loadFrames();
  setTimeout(refreshState, 600);
});

document.getElementById('btnReloadFrames').addEventListener('click', () => {
  loadFrames();
  setTimeout(refreshState, 600);
});

document.getElementById('btnRefreshState').addEventListener('click', refreshState);

document.getElementById('btnCloseOld').addEventListener('click', () => {
  // 真实卸载：pagehide 内同步摘除旧页登记；新版页面经 storage 事件自动收敛。
  frameOld.parentElement.removeChild(frameOld);
  // 控制台侧再做一次幂等收敛并刷新视图，保证观察到稳定状态。
  setTimeout(async () => {
    const held = registry.snapshot().heldVersions;
    await cache.reconcile(held);
    await refreshState();
  }, 400);
});

loadFrames();
setTimeout(refreshState, 700);
setInterval(refreshState, 2500);
