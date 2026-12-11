// 页面控制器：只通过同源 localhost 读取 fixtures/，不做任何外部请求。
import { ByteMeter, PublishManifest, sha256Hex } from './src/core.js';

const $ = (id) => document.getElementById(id);

const state = {
  index: null,
  meter: new ByteMeter(),
  manifest: null,
  release: null, // 本轮载入的发布批次（含多个构建目录）
  lastRound: null, // 最近一次增量轮次的观察数据
  verified: new Map(), // assetId -> 'verified' | 'mismatch'
  changed: new Set(), // 本增量轮次内容变化过的公开路径
};

state.manifest = new PublishManifest({ meter: state.meter });
// 只缓存本页复核所需的原始字节；不参与摘要计量。
const rawCache = new Map();

function setStatus(el, text, kind = '') {
  el.textContent = text;
  if (kind) el.dataset.state = kind;
  else delete el.dataset.state;
}

function setPill(text, kind) {
  const pill = $('fingerprint-state');
  pill.textContent = text;
  if (kind) pill.dataset.state = kind;
  else delete pill.dataset.state;
}

function renderFingerprint() {
  $('fingerprint').textContent = state.manifest.size > 0 ? state.manifest.fingerprint : '—';
}

function renderMeter(changedLength) {
  const round = state.meter.snapshot();
  $('meter-content').textContent = round.roundContentBytes.toLocaleString();
  $('meter-meta').textContent = round.roundMetaBytes.toLocaleString();
  $('meter-digests').textContent = String(round.roundDigests);
  $('meter-changed').textContent = changedLength == null ? '—' : changedLength.toLocaleString();

  const budget = $('budget');
  if (changedLength == null) {
    setStatus(budget, '尚未应用增量。');
  } else if (round.roundContentBytes <= changedLength) {
    setStatus(budget, `本轮内容字节 ${round.roundContentBytes} ≤ 变更文件长度 ${changedLength}，符合增量预算。`, 'ok');
  } else {
    setStatus(budget, `本轮内容字节 ${round.roundContentBytes} 超出变更文件长度 ${changedLength}，违反预算。`, 'bad');
  }
}

function renderExternal() {
  $('external-json').value = JSON.stringify({
    algorithm: 'SHA-256',
    fingerprint: state.manifest.fingerprint,
    files: state.manifest.externalView(),
  }, null, 2);
}

function renderTable() {
  const tbody = $('manifest-body');
  tbody.replaceChildren();
  const rows = state.manifest.list();
  $('manifest-empty').hidden = rows.length > 0;
  $('manifest-table').hidden = rows.length === 0;

  rows.forEach((entry, i) => {
    const tr = document.createElement('tr');
    if (state.changed.has(entry.path)) tr.dataset.state = 'changed';

    const cells = [
      ['num', String(i + 1)],
      ['', entry.displayName],
      ['', entry.path],
      ['num', entry.bytes.toLocaleString()],
      ['sha', entry.sha256],
      ['asset', entry.assetId],
      ['num', String(entry.revision)],
    ];
    for (const [cls, text] of cells) {
      const td = document.createElement('td');
      if (cls) td.className = cls;
      td.textContent = text;
      tr.append(td);
    }

    const actionCell = document.createElement('td');
    const verifyBtn = document.createElement('button');
    verifyBtn.type = 'button';
    verifyBtn.className = 'ghost mini';
    verifyBtn.textContent = '复核';
    verifyBtn.addEventListener('click', () => {
      verifyEntry(entry.assetId).catch((err) => setStatus($('load-status'), `复核失败：${err.message}`, 'bad'));
    });
    actionCell.append(verifyBtn);

    if (state.changed.has(entry.path)) {
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.dataset.state = 'revised';
      tag.textContent = '本轮修订';
      actionCell.append(tag);
    }
    const verdict = state.verified.get(entry.assetId);
    if (verdict) {
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.dataset.state = verdict;
      tag.textContent = verdict === 'verified' ? '已复核一致' : '摘要不符';
      actionCell.append(tag);
    }
    tr.append(actionCell);
    tbody.append(tr);
  });
  renderExternal();
}

async function verifyEntry(assetId) {
  const entry = state.manifest.list().find((e) => e.assetId === assetId);
  if (!entry) return;
  const bytes = rawCache.get(entry.path);
  if (!bytes) {
    setStatus($('load-status'), '缓存里没有该文件内容，请重新载入发布批次。', 'bad');
    return;
  }
  const digest = await sha256Hex(bytes);
  state.verified.set(assetId, digest === entry.sha256 ? 'verified' : 'mismatch');
  renderTable();
}

async function fetchBytes(url) {
  const res = await fetch(url, { cache: 'no-store' });
  if (!res.ok) throw new Error(`${url} → HTTP ${res.status}`);
  return new Uint8Array(await res.arrayBuffer());
}

async function loadIndex() {
  const res = await fetch('./fixtures/index.json', { cache: 'no-store' });
  if (!res.ok) throw new Error(`fixtures/index.json → HTTP ${res.status}`);
  return res.json();
}

/**
 * 载入一整个发布批次：按 index.json 依次读取每个构建目录的全部可见文件，
 * 每条都进入同一份清单。两份构建的同名 ui.js 因公开路径不同而并存。
 */
async function loadRelease() {
  const index = state.index;
  state.meter.resetRound();
  state.manifest = new PublishManifest({ meter: state.meter });
  rawCache.clear();
  state.verified.clear();
  state.changed.clear();
  state.lastRound = null;
  state.release = index;

  const loaded = [];
  for (const build of index.builds) {
    for (const rel of build.files) {
      const publicPath = `${build.id}/${rel}`;
      const bytes = await fetchBytes(`./${build.root}/${rel}`);
      rawCache.set(publicPath, bytes);
      const result = await state.manifest.upsert({
        buildId: build.id,
        relPath: rel,
        bytes,
        displayName: rel.split('/').pop(),
      });
      loaded.push({ publicPath, bytes, revision: result.entry.revision });
    }
  }

  const revision = index.revision;
  const revisionBuild = revision && index.builds.find((b) => b.id === revision.buildId);
  const target = revision && state.manifest.list().find((e) => e.path === `${revision.buildId}/${revision.path}`);
  const canRevise = Boolean(revisionBuild && target);
  $('round-panel').hidden = !canRevise;
  if (canRevise) {
    $('round-target').textContent = `${revision.buildId}/${revision.path}`;
    $('apply-revision').disabled = false;
    $('apply-revision').textContent = '应用变更并求摘要';
  }

  renderFingerprint();
  renderTable();
  renderMeter(null);
  $('manifest-panel').hidden = false;
  $('external-panel').hidden = false;
  setPill(`已载入 ${loaded.length} 个文件`, 'ok');
  setStatus($('load-status'), `发布批次：${index.builds.length} 个构建目录、${loaded.length} 个可见文件已求摘要。`, 'ok');
  return state.meter.snapshot();
}

/** 第二轮：只重新摘要变更文件；其余条目复用上一轮结果，顺序可任意调换。 */
async function applyRevision() {
  const index = state.index;
  const revision = index && index.revision;
  if (!revision) {
    setStatus($('budget'), 'index.json 未提供修订信息，无法增量。', 'bad');
    throw new Error('index.json 未提供修订信息');
  }
  const publicPath = `${revision.buildId}/${revision.path}`;
  const previous = state.manifest.list().find((e) => e.path === publicPath);
  if (!previous) {
    setStatus($('budget'), `清单中没有 ${publicPath}，无法增量；请先载入发布批次。`, 'bad');
    throw new Error('清单中没有该文件，无法增量');
  }

  const applyBtn = $('apply-revision');
  applyBtn.disabled = true;
  setStatus($('budget'), '读取修订内容并求摘要…', 'busy');

  try {
    state.meter.resetRound();
    state.changed.clear();
    state.verified.clear();

    const bytes = await fetchBytes(`./${revision.root}/${revision.path}`);
    rawCache.set(publicPath, bytes);
    const previousRevision = previous.revision;
    const result = await state.manifest.upsert({
      buildId: revision.buildId,
      relPath: revision.path,
      bytes,
      displayName: revision.path.split('/').pop(),
    });
    state.changed.add(publicPath);
    state.lastRound = {
      publicPath,
      status: result.status,
      changedLength: bytes.byteLength,
      previousLength: previous.bytes,
      sameLength: bytes.byteLength === previous.bytes,
      previousRevision,
      revision: result.entry.revision,
      assetId: result.entry.assetId,
      previousAssetId: previous.assetId,
    };

    renderFingerprint();
    renderTable();
    renderMeter(bytes.byteLength);

    if (result.status === 'revised' && result.entry.revision === previousRevision + 1) {
      const note = state.lastRound.sameLength ? '（长度与显示名都没变）' : '';
      setStatus(
        $('budget'),
        `已修订 ${publicPath}：修订号 ${previousRevision} → ${result.entry.revision}${note}；`
          + `本轮只把该文件的 ${bytes.byteLength} 字节送入摘要，其余条目未重新摘要。`,
        'ok',
      );
    } else if (result.status === 'unchanged') {
      setStatus($('budget'), '内容摘要未变，修订号保持不变，也未改动清单指纹。', 'ok');
    } else {
      setStatus($('budget'), `状态：${result.status}。`);
    }
    return state.lastRound;
  } finally {
    applyBtn.disabled = false;
  }
}

/** 调换清单显示顺序，指纹与对外视图的排序不受影响。 */
function shuffleOrder() {
  const ids = state.manifest.order.slice();
  for (let i = ids.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [ids[i], ids[j]] = [ids[j], ids[i]];
  }
  const before = state.manifest.fingerprint;
  state.manifest.setOrder(ids);
  const after = state.manifest.fingerprint;
  renderFingerprint();
  renderTable();
  setStatus($('budget'), before === after
    ? '顺序已调换；清单指纹不变，外部按相对路径读取的条目也未变。'
    : '顺序调换后指纹发生变化——这是缺陷。',
  before === after ? 'ok' : 'bad');
  return { before, after, order: ids };
}

async function verifyAll() {
  const entries = state.manifest.list();
  if (entries.length === 0) return { total: 0, mismatches: 0 };
  setStatus($('load-status'), `正在逐条复核 ${entries.length} 个文件…`, 'busy');
  for (const entry of entries) await verifyEntry(entry.assetId);
  const mismatches = [...state.verified.values()].filter((v) => v === 'mismatch').length;
  setStatus($('load-status'), mismatches === 0 ? '全部一致。' : `${mismatches} 个文件摘要不符。`, mismatches === 0 ? 'ok' : 'bad');
  return { total: entries.length, mismatches };
}

function resetAll() {
  state.manifest = new PublishManifest({ meter: state.meter });
  state.meter.resetAll();
  rawCache.clear();
  state.verified.clear();
  state.changed.clear();
  state.release = null;
  state.lastRound = null;
  renderFingerprint();
  renderTable();
  $('manifest-panel').hidden = true;
  $('round-panel').hidden = true;
  $('external-panel').hidden = true;
  $('apply-revision').disabled = false;
  $('apply-revision').textContent = '应用变更并求摘要';
  setPill('等待载入');
  setStatus($('load-status'), '已清空。');
  setStatus($('budget'), '等待载入发布批次。');
}

function bind() {
  $('load-release').addEventListener('click', async () => {
    const btn = $('load-release');
    btn.disabled = true;
    setStatus($('load-status'), '读取并求摘要…', 'busy');
    try {
      await loadRelease();
    } catch (err) {
      setStatus($('load-status'), `失败：${err.message}`, 'bad');
      setPill('载入失败', 'bad');
    } finally {
      btn.disabled = false;
    }
  });

  $('reset-all').addEventListener('click', resetAll);

  $('apply-revision').addEventListener('click', () => {
    applyRevision().catch((err) => setStatus($('budget'), `失败：${err.message}`, 'bad'));
  });
  $('shuffle-order').addEventListener('click', () => {
    shuffleOrder();
  });
  $('verify-all').addEventListener('click', () => {
    verifyAll().catch((err) => setStatus($('load-status'), `失败：${err.message}`, 'bad'));
  });

  $('copy-external').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('external-json').value);
      setStatus($('copy-status'), '已复制。', 'ok');
    } catch {
      $('external-json').select();
      setStatus($('copy-status'), '浏览器拒绝剪贴板写入，已选中文本，请手动复制。', 'bad');
    }
  });

  $('export-external').addEventListener('click', () => {
    const blob = new Blob([$('external-json').value], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'manifest.json';
    a.click();
    URL.revokeObjectURL(url);
    setStatus($('copy-status'), '已下载 manifest.json。', 'ok');
  });

  $('audit-file').addEventListener('change', async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (!file) {
      $('audit-bytes').textContent = '—';
      $('audit-sha').textContent = '—';
      return;
    }
    const bytes = new Uint8Array(await file.arrayBuffer());
    $('audit-bytes').textContent = bytes.byteLength.toLocaleString();
    $('audit-sha').textContent = await sha256Hex(bytes);
    ev.target.value = '';
  });
}

async function boot() {
  bind();
  try {
    state.index = await loadIndex();
    if (!Array.isArray(state.index.builds) || state.index.builds.length === 0) {
      throw new Error('index.json 缺少 builds');
    }
    $('release-summary').textContent = `${state.index.builds.length} 个构建目录：${state.index.builds.map((b) => b.id).join(' / ')}`;
    $('load-release').disabled = false;
    setStatus($('load-status'), '点击“载入并求摘要”，由浏览器现场计算每份可见文件的 SHA-256。');
  } catch (err) {
    setStatus($('load-status'), `载入 fixtures/index.json 失败：${err.message}。请用 npm run serve 打开。`, 'bad');
    setPill('载入失败', 'bad');
  }

  // 供自动化测试与人工控制台复核的最小观察面。
  window.__publishDesk = {
    get fingerprint() { return state.manifest.size > 0 ? state.manifest.fingerprint : null; },
    get external() { return state.manifest.externalView(); },
    get entries() { return state.manifest.list(); },
    get order() { return state.manifest.order.slice(); },
    get meter() { return state.meter.snapshot(); },
    get lastRound() { return state.lastRound; },
    get release() { return state.index; },
    loadRelease,
    applyRevision,
    shuffleOrder,
    verifyAll,
    reset: resetAll,
  };
}

boot();
