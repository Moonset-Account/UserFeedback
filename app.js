/* 主应用：两个浏览器读取者 + 32 次保存场景 + 持久化统计，全部本地运行 */

import { createStore, publish, subscribe, formatBytes, shortHash, previewHex, esc } from './src/ui-common.js';
import { runRound, runNameReplacementEdge, ROUND_SAVES, nameMapForSave, SWAPPED_NAMES } from './src/scenario.js';
import { naiveAttachmentBytes } from './src/store.js';

let store = null;
let readerA = { versionId: null, reverse: false };
let readerB = { followLatest: true, versionId: null, reverse: false };

const $ = (id) => document.getElementById(id);

function log(msg) {
  const line = `[${new Date().toLocaleTimeString()}] ${msg}\n`;
  $('log').textContent = line + $('log').textContent;
}

async function refreshAll() {
  const versions = await store.listVersions();
  const stats = await store.blobStats();
  renderStats(versions, stats);
  renderTimeline(versions);
  syncReaderSelectors(versions);
  await renderReader('a', versions);
  await renderReader('b', versions);
}

function renderStats(versions, stats) {
  const naive = versions.length ? naiveAttachmentBytes(versions) : 0;
  // 主轮 32 版约束为 ≤1024 字节；独立边界场景的期望上限为其唯一内容总大小
  const isMainRound = versions.length === ROUND_SAVES;
  const limit = isMainRound ? 1024 : stats.totalBytes;
  const limitOk = stats.totalBytes <= limit;
  $('stats').innerHTML = `
    <div class="stat">
      <div class="label">已保存版本数</div>
      <div class="value">${versions.length}</div>
      <div class="sub">目标连续保存 ${ROUND_SAVES} 次</div>
    </div>
    <div class="stat">
      <div class="label">附件区唯一内容（CAS）</div>
      <div class="value">${stats.uniqueBlobs} 份</div>
      <div class="sub">按 SHA-256 哈希去重</div>
    </div>
    <div class="stat">
      <div class="label">轮末持久化二进制总量</div>
      <div class="value ${limitOk ? 'ok' : 'bad'}">${formatBytes(stats.totalBytes)}</div>
      <div class="sub ${limitOk ? 'ok' : 'bad'}">${isMainRound ? `上限 1024 字节：${limitOk ? '满足' : '超出'}` : '独立场景口径（无重复字节）'}</div>
    </div>
    <div class="stat">
      <div class="label">朴素方案对照占用</div>
      <div class="value ${naive ? 'bad' : ''}">${formatBytes(naive)}</div>
      <div class="sub muted">每版重复落盘：版本×2×256B</div>
    </div>
    <div class="stat">
      <div class="label">去重节省</div>
      <div class="value ${naive ? 'ok' : ''}">${naive ? Math.round((1 - stats.totalBytes / naive) * 100) : 0}%</div>
      <div class="sub muted">${naive ? `${formatBytes(naive - stats.totalBytes)} 未重复写入` : '暂无数据'}</div>
    </div>`;
}

function renderTimeline(versions) {
  if (!versions.length) {
    $('timeline').innerHTML = '<p class="muted">尚无版本。点击“重置并执行 32 次保存”开始场景。</p>';
    return;
  }
  const rows = versions.map((v) => {
    const swapped = nameMapForSave(v.id) === SWAPPED_NAMES;
    const refs = v.attachments
      .map((r) => `<span class="att-line">${esc(r.name)} <code>${shortHash(r.hash)}</code> ${r.size}B</span>`)
      .join(' → ');
    return `<tr>
      <td>#${v.id}${swapped ? '<span class="badge swap">同名换内容</span>' : ''}</td>
      <td>${esc(v.body)}</td>
      <td>${refs}</td>
    </tr>`;
  }).join('');
  $('timeline').innerHTML = `
    <div class="table-wrap">
      <table>
        <thead><tr><th>版本</th><th>正文</th><th>有序附件引用（→ 表示读取顺序）</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}

function syncReaderSelectors(versions) {
  for (const key of ['a', 'b']) {
    const sel = $(`version-${key}`);
    const current = key === 'a' ? readerA.versionId : readerB.versionId;
    sel.innerHTML = versions.length
      ? versions.map((v) => `<option value="${v.id}">版本 #${v.id} ${nameMapForSave(v.id) === SWAPPED_NAMES ? '（换名期）' : ''}</option>`).join('')
      : '<option value="">（无版本）</option>';
    if (current && versions.some((v) => v.id === current)) sel.value = String(current);
    else if (versions.length) sel.value = String(versions[versions.length - 1].id);
    if (key === 'a') readerA.versionId = Number(sel.value) || null;
    else readerB.versionId = Number(sel.value) || null;
  }
}

async function renderReader(key, versions) {
  const state = key === 'a' ? readerA : readerB;
  const box = $(`reader-${key}`);
  if (!versions.length) {
    box.querySelector('.content').innerHTML = '<p class="muted">等待版本数据…</p>';
    return;
  }
  if (key === 'b' && readerB.followLatest) {
    state.versionId = versions[versions.length - 1].id;
    $('version-b').value = String(state.versionId);
  }
  const version = versions.find((v) => v.id === state.versionId) || versions[versions.length - 1];
  const attachments = await store.readAttachments(version.id, { reverse: state.reverse });
  const rows = attachments.map((att, i) => `
    <div class="att">
      <span class="order">${i + 1}</span><span class="name">${esc(att.name)}</span>
      <code>sha256:${esc(att.hash)}</code>
      <code>${att.size} 字节｜内容预览: ${esc(previewHex(att.data))}</code>
    </div>`).join('');
  box.querySelector('.content').innerHTML = `
    <div class="body-box">
      <div class="meta">读取版本 #${version.id}｜读取方向：${state.reverse ? '倒序' : '正序'}｜引用 ${version.attachments.length} 份附件</div>
      <div>${esc(version.body)}</div>
    </div>
    ${rows}`;
}

async function runMainScenario() {
  await store.reset();
  readerA = { versionId: null, reverse: false };
  readerB = { followLatest: true, versionId: null, reverse: false };
  $('reverse-a').checked = false;
  $('reverse-b').checked = false;
  $('follow-b').checked = true;
  log(`开始连续保存 ${ROUND_SAVES} 次（每版引用两份 256 字节附件，第 17 版起同名换内容）…`);
  const t0 = performance.now();
  const { stats } = await runRound(store);
  const elapsed = (performance.now() - t0).toFixed(1);
  log(`完成：32 次保存耗时 ${elapsed}ms，附件区仅 ${stats.totalBytes} 字节 / ${stats.uniqueBlobs} 个唯一内容（朴素方案为 16384 字节）`);
  publish({ type: 'versions-changed' });
  await refreshAll();
}

async function runEdgeScenario() {
  // 边界场景独立成轮：在干净附件区上运行，轮末口径为 3 份 × 256 = 768 字节
  await store.reset();
  readerA = { versionId: null, reverse: false };
  readerB = { followLatest: true, versionId: null, reverse: false };
  $('reverse-a').checked = false;
  $('reverse-b').checked = false;
  $('follow-b').checked = true;
  log('开始独立边界场景：同名 note.bin 换成不同内容，并倒序读取旧版本…');
  const edge = await runNameReplacementEdge(store);
  const after = await store.blobStats();
  log(`边界场景完成：4 个版本，附件区 ${after.totalBytes} 字节 / ${after.uniqueBlobs} 个唯一内容，最后一版复用旧字节新增 ${edge.v4.addedBlobs} 份`);
  publish({ type: 'versions-changed' });
  await refreshAll();
}

async function clearAll() {
  await store.reset();
  log('已清空本地 IndexedDB 中的附件与版本数据');
  publish({ type: 'versions-changed' });
  await refreshAll();
}

function bindEvents() {
  $('run-round').addEventListener('click', () => runMainScenario().catch((e) => log(`错误：${e.message}`)));
  $('run-edge').addEventListener('click', () => runEdgeScenario().catch((e) => log(`错误：${e.message}`)));
  $('clear').addEventListener('click', () => clearAll().catch((e) => log(`错误：${e.message}`)));
  $('refresh').addEventListener('click', () => refreshAll());

  $('version-a').addEventListener('change', (e) => {
    readerA.versionId = Number(e.target.value);
    refreshAll();
  });
  $('version-b').addEventListener('change', (e) => {
    readerB.followLatest = false;
    $('follow-b').checked = false;
    readerB.versionId = Number(e.target.value);
    refreshAll();
  });
  $('follow-b').addEventListener('change', (e) => {
    readerB.followLatest = e.target.checked;
    refreshAll();
  });
  $('reverse-a').addEventListener('change', (e) => { readerA.reverse = e.target.checked; refreshAll(); });
  $('reverse-b').addEventListener('change', (e) => { readerB.reverse = e.target.checked; refreshAll(); });

  subscribe((msg) => {
    if (msg && msg.type === 'versions-changed') {
      log('收到另一个标签页/窗口的保存通知，重新读取持久化数据');
      refreshAll();
    }
  });
}

async function init() {
  store = await createStore();
  bindEvents();
  await refreshAll();
  log('本地存储已就绪（IndexedDB，内容寻址，无任何网络请求）');
}

init().catch((e) => {
  $('log').textContent = `初始化失败：${e.message}`;
});
