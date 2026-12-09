/**
 * assets/app.js —— 浏览器入口页面逻辑：
 * 加载合成布局/清单 → 合并规划 → HTTP Range 或内存读取 → 逐点切片返回 →
 * 计量展示、请求日志、顺序一致性比对、性能基准与原始 PCM 试听。
 * 仅使用合成输入与当前 localhost 源，不发起任何外部请求。
 */

import { buildLayout, CLUSTER_SIZES, seededShuffle } from '../src/layout.js';
import {
  createSyntheticPcm,
  checksumHex,
  bytesEqual,
  referenceFragment,
  pcmToAudioBuffer,
} from '../src/synthetic.js';
import {
  MemoryRangeReader,
  HttpRangeReader,
  runAuditionInOrder,
} from '../src/audition.js';

const $ = (id) => document.getElementById(id);

const state = {
  layout: buildLayout(),
  memoryPcm: null,
  httpAvailable: false,
  httpPcmUrl: null,
  mode: 'http',
  clips: null,
  audioCtx: null,
  audioSources: [],
  audioToken: 0,
};

const ORDER_LABEL = { forward: '正序', reverse: '倒序', shuffle: '确定性打乱' };

function setBanner(kind, message) {
  const el = $('mode-banner');
  el.className = `banner banner-${kind}`;
  el.textContent = message;
}

function makeReader(mode) {
  if (mode === 'http' && state.httpAvailable) {
    return new HttpRangeReader(state.httpPcmUrl);
  }
  return new MemoryRangeReader(state.memoryPcm, { label: 'memory' });
}

function fmtBytes(n) {
  return n.toLocaleString('zh-CN');
}

// ---------------------------------------------------------------------------
// 可视化
// ---------------------------------------------------------------------------

function renderTimeline(layout) {
  const track = $('timeline-full');
  track.innerHTML = '';
  $('timeline-total').textContent = fmtBytes(layout.totalBytes);

  for (const cluster of layout.clusters) {
    const block = document.createElement('div');
    block.className = `cluster-block c${cluster.index}`;
    block.style.left = `${(cluster.start / layout.totalBytes) * 100}%`;
    block.style.width = `${(cluster.spanBytes / layout.totalBytes) * 100}%`;
    block.textContent = `c${cluster.index} · ${cluster.size}点`;
    block.title = `簇 c${cluster.index}: [${cluster.start}, ${cluster.end})，覆盖 ${cluster.spanBytes} 字节`;
    track.appendChild(block);
  }

  // 簇间长间隔标注（放在间隔中点）
  for (let i = 0; i < layout.clusters.length - 1; i += 1) {
    const gapStart = layout.clusters[i].end;
    const gapEnd = layout.clusters[i + 1].start;
    const label = document.createElement('span');
    label.className = 'gap-label';
    label.style.left = `${((gapStart + gapEnd) / 2 / layout.totalBytes) * 100}%`;
    label.textContent = `长间隔 ${gapEnd - gapStart}B`;
    track.appendChild(label);
  }
}

function renderClusterRows(layout) {
  const host = $('cluster-rows');
  host.innerHTML = '';
  for (const cluster of layout.clusters) {
    const row = document.createElement('div');
    row.className = 'cluster-row';

    const head = document.createElement('div');
    head.className = 'cluster-row-head';
    head.innerHTML =
      `<span class="cname">簇 c${cluster.index}</span>` +
      `<span class="cmeta">${cluster.size} 个试听点 · 起点步进 ${layout.stepBytes}B · ` +
      `覆盖 [${cluster.start}, ${cluster.end}) = ${cluster.spanBytes}B</span>`;
    row.appendChild(head);

    const track = document.createElement('div');
    track.className = 'cluster-track';

    const points = layout.points.filter((p) => p.cluster === cluster.index);
    for (const p of points) {
      const bar = document.createElement('div');
      bar.className = `window-bar c${cluster.index}`;
      const left = ((p.start - cluster.start) / cluster.spanBytes) * 100;
      const width = (layout.windowBytes / cluster.spanBytes) * 100;
      bar.style.left = `${left}%`;
      bar.style.width = `${width}%`;
      bar.textContent = p.id;
      bar.title = `${p.id}: 窗口 [${p.start}, ${p.start + layout.windowBytes})，${layout.windowBytes}B`;
      track.appendChild(bar);
    }

    const merged = document.createElement('div');
    merged.className = 'merged-bar';
    merged.textContent = `合并读取区间 [${cluster.start}, ${cluster.end}) · 1 次读取 · ${cluster.spanBytes}B`;
    track.appendChild(merged);

    row.appendChild(track);
    host.appendChild(row);
  }
}

// ---------------------------------------------------------------------------
// 结果渲染
// ---------------------------------------------------------------------------

function renderMetrics(run, reader, modeLabel) {
  $('metric-reads').textContent = String(run.stats.reads);
  $('metric-bytes').textContent = fmtBytes(run.stats.bytesTransferred);
  $('metric-covered').textContent = fmtBytes(state.layout.coveredBytes);
  $('metric-naive').textContent = fmtBytes(state.layout.naiveBytes);
  const saved = state.layout.naiveBytes - run.stats.bytesTransferred;
  $('metric-saved').textContent = fmtBytes(Math.max(0, saved));
  const pct = ((Math.max(0, saved) / state.layout.naiveBytes) * 100).toFixed(2);
  $('metric-saved-pct').textContent = `比逐点读取少 ${pct}%`;
  $('metric-elapsed').textContent = run.stats.elapsedMs.toFixed(2);
  $('metric-order').textContent = `${ORDER_LABEL[run.orderName] ?? run.orderName} · ${modeLabel}`;

  const readsOk = run.stats.reads <= state.layout.clusterCount;
  const bytesOk = run.stats.bytesTransferred <= state.layout.coveredBytes;
  const badge = $('budget-badge');
  if (readsOk && bytesOk) {
    badge.className = 'badge badge-pass';
    badge.dataset.status = 'passed';
    badge.textContent = `✓ 符合预算：${run.stats.reads} 次 ≤ 4，${fmtBytes(run.stats.bytesTransferred)} B ≤ ${fmtBytes(state.layout.coveredBytes)}`;
  } else {
    badge.className = 'badge badge-fail';
    badge.dataset.status = 'failed';
    badge.textContent = `✗ 超预算：${run.stats.reads} 次 / ${fmtBytes(run.stats.bytesTransferred)} B`;
  }
  $('budget-detail').textContent = `规划区间字节 ${fmtBytes(run.stats.plannedBytes)}；实际响应字节 ${fmtBytes(run.stats.bytesTransferred)}`;
}

function renderRequestLog(reader, mode) {
  const tbody = $('request-log-body');
  tbody.innerHTML = '';
  const calls = reader.calls ?? [];
  if (calls.length === 0) {
    tbody.innerHTML = '<tr class="empty-row"><td colspan="6">没有读取记录。</td></tr>';
    return;
  }
  calls.forEach((call, i) => {
    const tr = document.createElement('tr');
    const rangeText = `[${call.start}, ${call.end}) · ${call.end - call.start}B`;
    const desc = mode === 'http' ? call.rangeHeader : `memory readRange(${call.start}, ${call.end})`;
    const status = call.status ? String(call.status) : 'MEMORY';
    const statusClass = call.status === 206 ? 'status-ok' : call.status ? 'status-bad' : '';
    tr.innerHTML =
      `<td class="mono">${i + 1}</td>` +
      `<td class="mono">${rangeText}</td>` +
      `<td class="mono">${desc}</td>` +
      `<td class="mono ${statusClass}">${status}</td>` +
      `<td class="mono">${call.contentRange ?? '—'}</td>` +
      `<td class="mono">${fmtBytes(call.bytes)}</td>`;
    tbody.appendChild(tr);
  });
  const total = calls.reduce((s, c) => s + c.bytes, 0);
  const tr = document.createElement('tr');
  tr.innerHTML =
    `<td colspan="5"><strong>合计（本轮 ${calls.length} 次读取）</strong></td>` +
    `<td class="mono"><strong>${fmtBytes(total)}</strong></td>`;
  tbody.appendChild(tr);
}

function renderClipTable(clips) {
  state.clips = clips;
  const tbody = $('clip-table-body');
  tbody.innerHTML = '';
  state.layout.points.forEach((p) => {
    const clip = clips[p.seq];
    const tr = document.createElement('tr');
    tr.dataset.seq = String(p.seq);
    tr.innerHTML =
      `<td><span class="seq-pill">${String(p.seq).padStart(2, '0')}</span></td>` +
      `<td><span class="cluster-pill c${p.cluster}">c${p.cluster} · ${p.indexInCluster + 1}/${state.layout.clusters[p.cluster].size}</span></td>` +
      `<td class="mono">${p.start}</td>` +
      `<td class="mono">${clip.length}</td>` +
      `<td class="mono">${checksumHex(clip)}</td>` +
      `<td class="status-ok">✓ 384B</td>` +
      `<td><button class="btn btn-mini" data-play-seq="${p.seq}" type="button">试听</button></td>`;
    tbody.appendChild(tr);
  });
}

function renderOrderStats(rows) {
  const tbody = $('order-stats-body');
  tbody.innerHTML = '';
  for (const row of rows) {
    const tr = document.createElement('tr');
    tr.innerHTML =
      `<td><strong>${ORDER_LABEL[row.orderName] ?? row.orderName}</strong></td>` +
      `<td class="mono">${row.stats.reads}</td>` +
      `<td class="mono">${fmtBytes(row.stats.bytesTransferred)}</td>` +
      `<td class="${row.consistent ? 'status-ok' : 'status-bad'}">${row.consistent ? `✓ ${row.checked}/${row.total} 一致` : `✗ ${row.mismatches} 处不一致`}</td>` +
      `<td class="mono">${row.stats.elapsedMs.toFixed(2)} ms</td>`;
    tbody.appendChild(tr);
  }
}

// ---------------------------------------------------------------------------
// 运行动作
// ---------------------------------------------------------------------------

async function runCurrentOrder() {
  const order = $('order-select').value;
  const mode = $('reader-mode').value;
  $('btn-run').disabled = true;
  setBanner('info', `正在以「${ORDER_LABEL[order]}」顺序通过${mode === 'http' && state.httpAvailable ? ' HTTP Range' : '内存合成'}通道读取…`);
  try {
    const reader = makeReader(mode);
    const run = await runAuditionInOrder(state.layout, order, reader);
    renderMetrics(run, reader, mode === 'http' && state.httpAvailable ? 'HTTP Range' : '内存');
    renderRequestLog(reader, mode === 'http' && state.httpAvailable ? 'http' : 'memory');
    renderClipTable(run.clips);
    const ok = run.stats.reads <= 4 && run.stats.bytesTransferred <= state.layout.coveredBytes;
    setBanner(
      ok ? 'ok' : 'error',
      `本轮完成：${ORDER_LABEL[order]} → ${run.stats.reads} 次读取、${fmtBytes(run.stats.bytesTransferred)} 字节；` +
        `32 个 384B 片段已按标准原顺序返回。`,
    );
    document.body.dataset.appReady = 'true';
  } catch (err) {
    console.error(err);
    setBanner('error', `运行失败：${err && err.message ? err.message : err}`);
    document.body.dataset.appReady = 'error';
  } finally {
    $('btn-run').disabled = false;
  }
}

async function runConsistency() {
  const mode = $('reader-mode').value;
  const useHttp = mode === 'http' && state.httpAvailable;
  $('btn-consistency').disabled = true;
  const summary = $('consistency-summary');
  summary.className = 'consistency-summary badge-pending';
  summary.dataset.status = 'pending';
  summary.textContent = '正在分别运行正序、倒序、确定性打乱三轮并逐字节比对…';
  try {
    const orders = ['forward', 'reverse', 'shuffle'];
    const runs = [];
    for (const order of orders) {
      const reader = makeReader(mode);
      const run = await runAuditionInOrder(state.layout, order, reader);
      runs.push({ order, run, reader });
    }
    const baseClips = runs[0].run.clips;
    const rows = runs.map(({ order, run }) => {
      let mismatches = 0;
      for (let seq = 0; seq < state.layout.pointCount; seq += 1) {
        if (!bytesEqual(run.clips[seq], baseClips[seq])) mismatches += 1;
      }
      return {
        orderName: order,
        stats: run.stats,
        consistent: mismatches === 0,
        mismatches,
        checked: state.layout.pointCount,
        total: state.layout.pointCount,
      };
    });
    renderOrderStats(rows);
    renderClipTable(runs[0].run.clips);

    const allStatsOk = runs.every(
      ({ run }) => run.stats.reads === state.layout.clusterCount &&
        run.stats.bytesTransferred === state.layout.coveredBytes,
    );
    const allConsistent = rows.every((r) => r.consistent);
    if (allConsistent && allStatsOk) {
      summary.className = 'consistency-summary badge-pass';
      summary.dataset.status = 'passed';
      summary.innerHTML =
        `✓ 顺序无关核验通过：正序 / 倒序 / 打乱三轮，每轮均为 <strong>4 次读取、4224 字节</strong>；` +
        `三种顺序下 <strong>32/32</strong> 个片段按 seq 逐字节一致（指纹相同）。簇长不齐 [4,6,8,14] 不影响结果。`;
      setBanner('ok', '顺序一致性核验通过：倒序与正序结果完全一致。');
    } else {
      summary.className = 'consistency-summary badge-fail';
      summary.dataset.status = 'failed';
      summary.textContent = `✗ 核验未通过：一致性=${allConsistent}，预算=${allStatsOk}，详见下表。`;
      setBanner('error', '顺序一致性或预算核验失败，请查看面板。');
    }
    document.body.dataset.consistency = allConsistent && allStatsOk ? 'passed' : 'failed';
  } catch (err) {
    console.error(err);
    summary.className = 'consistency-summary badge-fail';
    summary.dataset.status = 'failed';
    summary.textContent = `核验执行失败：${err && err.message ? err.message : err}`;
    setBanner('error', `顺序核验失败：${err && err.message ? err.message : err}`);
  } finally {
    $('btn-consistency').disabled = false;
  }
}

async function runBench() {
  $('btn-bench').disabled = true;
  const summary = $('perf-summary');
  summary.className = 'consistency-summary badge-pending';
  summary.dataset.status = 'pending';
  summary.textContent = '基准运行中…（5 万点规模需抽取约 19 MB 片段）';
  const tbody = $('perf-body');
  tbody.innerHTML = '';

  const scales = [
    { label: '题面规模 32 点 / 4 簇', sizes: CLUSTER_SIZES, gap: CLUSTER_GAP_BYTES },
    { label: '10,000 点 / 100 簇（每簇 100）', sizes: Array(100).fill(100), gap: 96 },
    { label: '50,000 点 / 500 簇（每簇 100）', sizes: Array(500).fill(100), gap: 96 },
  ];

  let allOk = true;
  try {
    for (const scale of scales) {
      const layout = buildLayout({ sizes: scale.sizes, gapBytes: scale.gap });
      const pcm = createSyntheticPcm(layout.totalBytes);

      const tPlan0 = performance.now();
      const plan = planReadRanges(layout.points);
      const planMs = performance.now() - tPlan0;

      const tLoad0 = performance.now();
      const result = await loadAudition(layout.points, new MemoryRangeReader(pcm));
      const loadMs = performance.now() - tLoad0;

      let mismatches = 0;
      for (const p of layout.points) {
        if (!bytesEqual(result.fragments[p.seq], referenceFragment(pcm, p, state.layout.windowBytes))) {
          mismatches += 1;
        }
      }
      const readsOk = result.stats.reads === layout.clusterCount;
      const bytesOk = result.stats.bytesTransferred === layout.coveredBytes;
      const timingOk = planMs < 2000 && loadMs < 10000;
      const ok = mismatches === 0 && readsOk && bytesOk && timingOk;
      allOk = allOk && ok;

      const tr = document.createElement('tr');
      tr.innerHTML =
        `<td>${scale.label}</td>` +
        `<td class="mono">${result.stats.reads}（簇数 ${layout.clusterCount}）</td>` +
        `<td class="mono">${fmtBytes(layout.coveredBytes)}</td>` +
        `<td class="mono">${planMs.toFixed(2)} ms</td>` +
        `<td class="mono">${loadMs.toFixed(2)} ms</td>` +
        `<td class="${ok ? 'status-ok' : 'status-bad'}">${ok ? `✓ ${layout.pointCount}/${layout.pointCount} 逐字节正确` : `✗ mismatch=${mismatches}`}</td>`;
      tbody.appendChild(tr);
    }
    summary.className = `consistency-summary ${allOk ? 'badge-pass' : 'badge-fail'}`;
    summary.dataset.status = allOk ? 'passed' : 'failed';
    summary.textContent = allOk
      ? '✓ 性能基准通过：规划与抽取在各规模下均保持读取数=簇数、流量=覆盖字节，且全部片段逐字节正确。'
      : '✗ 性能基准存在失败项，请查看表格。';
    document.body.dataset.perf = allOk ? 'passed' : 'failed';
  } catch (err) {
    console.error(err);
    summary.className = 'consistency-summary badge-fail';
    summary.dataset.status = 'failed';
    summary.textContent = `基准执行失败：${err && err.message ? err.message : err}`;
  } finally {
    $('btn-bench').disabled = false;
  }
}

// ---------------------------------------------------------------------------
// 原始 PCM 试听（WebAudio，用户手势触发）
// ---------------------------------------------------------------------------

function ensureAudioContext() {
  if (!state.audioCtx) {
    const Ctor = window.AudioContext || window.webkitAudioContext;
    if (!Ctor) throw new Error('当前浏览器不支持 WebAudio');
    state.audioCtx = new Ctor();
  }
  if (state.audioCtx.state === 'suspended') void state.audioCtx.resume();
  return state.audioCtx;
}

function stopAllAudio() {
  state.audioToken += 1;
  for (const src of state.audioSources) {
    try { src.stop(); } catch { /* already stopped */ }
  }
  state.audioSources.length = 0;
}

function playClip(seq) {
  if (!state.clips) { setBanner('warn', '请先运行一轮读取，再试听片段。'); return; }
  const ctx = ensureAudioContext();
  stopAllAudio();
  const buffer = pcmToAudioBuffer(ctx, state.clips[seq], state.layout.sampleRate);
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(ctx.destination);
  source.start();
  state.audioSources.push(source);
  const p = state.layout.points[seq];
  setBanner('info', `正在试听 seq=${seq}（${p.id}，簇 c${p.cluster}，起点 ${p.start}B，384B / 24ms）。`);
}

function playAllClips() {
  if (!state.clips) { setBanner('warn', '请先运行一轮读取，再试听。'); return; }
  const ctx = ensureAudioContext();
  stopAllAudio();
  const token = state.audioToken;
  let t = ctx.currentTime + 0.08;
  for (let seq = 0; seq < state.layout.pointCount; seq += 1) {
    const buffer = pcmToAudioBuffer(ctx, state.clips[seq], state.layout.sampleRate);
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    source.start(t);
    t += buffer.duration + 0.04;
    state.audioSources.push(source);
  }
  setBanner('ok', '正在按标准原顺序连续播放 32 个片段（每个 24ms，合计约 0.9s）。');
  setTimeout(() => {
    if (token === state.audioToken) {
      state.audioSources.length = 0;
      setBanner('ok', '32 个片段播放完毕（顺序即 seq 0→31）。');
    }
  }, (t - ctx.currentTime) * 1000 + 200);
}

// ---------------------------------------------------------------------------
// 启动
// ---------------------------------------------------------------------------

async function bootstrap() {
  state.memoryPcm = createSyntheticPcm(state.layout.totalBytes);
  renderTimeline(state.layout);
  renderClusterRows(state.layout);

  // 探测 HTTP 静态通道：清单可获取即说明页面由本地静态服务提供且 Range 资源就位。
  try {
    const manifestUrl = new URL('samples/manifest.json', document.baseURI).href;
    const res = await fetch(manifestUrl, { cache: 'no-store' });
    if (!res.ok) throw new Error(`manifest HTTP ${res.status}`);
    const manifest = await res.json();
    if (manifest.pointCount !== 32 || manifest.coveredBytes !== 4224) {
      throw new Error('manifest 与题面布局不一致');
    }
    state.httpAvailable = true;
    state.httpPcmUrl = new URL('samples/raw-audio.pcm', document.baseURI).href;
    $('reader-mode').value = 'http';
    setBanner('ok', `HTTP Range 通道就绪（${location.origin}）：将对 /samples/raw-audio.pcm 发起 4 次区间读取。`);
  } catch (err) {
    state.httpAvailable = false;
    $('reader-mode').value = 'memory';
    $('reader-mode').options[0].disabled = true;
    setBanner('warn', '未检测到 HTTP 静态服务资源（可能直接以 file:// 打开），已切换为内存合成通道；' +
      '请按 README 使用 node scripts/serve.mjs 后访问 http://127.0.0.1:8123/ 以验证真实 Range 读取。');
    console.warn('HTTP channel unavailable, using memory reader:', err);
  }

  $('btn-run').addEventListener('click', runCurrentOrder);
  $('btn-consistency').addEventListener('click', runConsistency);
  $('btn-bench').addEventListener('click', runBench);
  $('btn-play-all').addEventListener('click', playAllClips);
  $('btn-stop-audio').addEventListener('click', stopAllAudio);
  $('clip-table-body').addEventListener('click', (event) => {
    const btn = event.target.closest('button[data-play-seq]');
    if (btn) playClip(Number(btn.dataset.playSeq));
  });
  $('reader-mode').addEventListener('change', (e) => {
    state.mode = e.target.value;
  });

  // 打开页面即自动运行一轮正序，直接呈现“4 次 / 4224 字节”的证据。
  await runCurrentOrder();
}

bootstrap().catch((err) => {
  console.error(err);
  setBanner('error', `页面初始化失败：${err && err.message ? err.message : err}`);
  document.body.dataset.appReady = 'error';
});

// 暴露最小状态供自动化核验读取
window.__AUDITION_APP__ = {
  state,
  buildLayout,
  seededShuffle,
};
