// 页面交互：配置参数、运行单模式或 transfer/copy 对照、渲染核验结果。
import { runPipeline } from './src/pipeline.js';
import { formatBytes } from './src/frames.js';
import { transferMechanism } from './src/handoff.js';

const $ = (id) => document.getElementById(id);
const runBtn = $('run-pipeline');
const compareBtn = $('run-compare');
const summaryEl = $('summary');
const checksEl = $('checks');
const resultsEl = $('results');
const handoffsEl = $('handoffs');

$('mechanism').textContent = transferMechanism();

function readConfig() {
  const frameCount = Number($('frame-count').value);
  const frameLength = Number($('frame-length').value);
  const order = $('order').value;
  const mode = $('mode').value;
  if (!Number.isInteger(frameCount) || frameCount < 0) {
    throw new Error('帧数量必须是非负整数');
  }
  if (!Number.isInteger(frameLength) || frameLength < 0) {
    throw new Error('帧长必须是非负整数');
  }
  return { frameCount, frameLength, order, mode };
}

function renderChecks(r) {
  const labels = [
    ['orderMatches', '返回次序与帧编号对应'],
    ['checksumsMatch', '第二步首尾校验值正确'],
    ['returnedBytesMatch', '返回缓存长度与首尾字节正确'],
    ['staleBytesMatch', '旧缓存可读字节数符合该模式预期'],
    ['handoffCountMatch', `移交次数正确（期望 ${r.expectedHandoffs}）`],
  ];
  checksEl.innerHTML = labels
    .map(([key, label]) => {
      const ok = r.checks[key];
      return `<li class="${ok ? 'ok' : 'bad'}">${ok ? '✓' : '✗'} ${label}</li>`;
    })
    .join('');
}

function renderSummary(r) {
  const staleText = r.totalStaleReadableBytes === 0
    ? '0 B'
    : `${formatBytes(r.totalStaleReadableBytes)}（${r.totalStaleReadableBytes} 字节）`;
  const verdict = r.passed
    ? (r.config.mode === 'transfer'
      ? '通过：每次移交后上一持有者的旧缓存均已分离，累计可读旧缓存为零。'
      : '通过（对照模式）：复制移交保留了旧缓存，用于复现不合规实现的可读残留。')
    : '未通过：存在核验失败项，请查看下方清单。';
  summaryEl.className = r.passed ? 'panel summary-ok' : 'panel summary-bad';
  summaryEl.innerHTML = `
    <h2>运行结论</h2>
    <p class="verdict">${verdict}</p>
    <dl class="metrics">
      <dt>配置</dt><dd>${r.config.frameCount} 帧 × ${formatBytes(r.config.frameLength)}，模式 <code>${r.config.mode}</code>，次序 <code>${r.config.order}</code></dd>
      <dt>移交次数</dt><dd>${r.handoffCount} / 期望 ${r.expectedHandoffs}</dd>
      <dt>往返移动总量</dt><dd>${formatBytes(r.movedBytes)}（${r.movedBytes} 字节）</dd>
      <dt>旧缓存累计可读字节</dt><dd><strong>${staleText}</strong>（该模式期望 ${formatBytes(r.expectedStaleBytes)}）</dd>
      <dt>耗时 / 吞吐</dt><dd>${r.durationMs.toFixed(2)} ms ／ ${r.throughputMiBPerSec.toFixed(2)} MiB/s</dd>
    </dl>`;
}

function renderResultsTable(r) {
  const rows = r.results.map((x) => {
    const firstOk = x.checksum.first === x.expectedFirst;
    const lastOk = x.checksum.last === x.expectedLast;
    return `<tr>
      <td>${x.position}</td>
      <td>${x.frameId}</td>
      <td class="${firstOk ? 'ok' : 'bad'}">${x.checksum.first ?? 'null'}（期望 ${x.expectedFirst ?? 'null'}）</td>
      <td class="${lastOk ? 'ok' : 'bad'}">${x.checksum.last ?? 'null'}（期望 ${x.expectedLast ?? 'null'}）</td>
      <td>${x.returnedByteLength}</td>
    </tr>`;
  }).join('');
  resultsEl.innerHTML = `
    <h2>第二步结果（按返回次序）</h2>
    <div class="table-wrap">
      <table>
        <thead><tr><th>返回位置</th><th>帧编号</th><th>首字节校验值</th><th>尾字节校验值</th><th>返回缓存长度</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="5">空流水线（0 帧）</td></tr>'}</tbody>
      </table>
    </div>`;
}

function renderHandoffs(r) {
  const zeroHandoff = r.handoffs.filter((h) => h.staleReadableBytes === 0).length;
  const rows = r.handoffs.map((h) => `<tr class="${h.oldBufferDetached ? 'detached' : 'kept'}">
    <td>${h.frameId}</td>
    <td>${h.step === 1 ? '第一步 A→B' : '第二步 B→A'}</td>
    <td>${h.from} → ${h.to}</td>
    <td>${h.oldBufferDetached ? '已分离' : '仍保留'}</td>
    <td>${formatBytes(h.staleReadableBytes)}</td>
  </tr>`).join('');
  handoffsEl.innerHTML = `
    <h2>移交记录（共 ${r.handoffs.length} 次，其中 ${zeroHandoff} 次旧缓存可读为 0）</h2>
    <div class="table-wrap">
      <table>
        <thead><tr><th>帧编号</th><th>步骤</th><th>方向</th><th>上一持有者旧缓存状态</th><th>旧缓存可读字节</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="5">无移交</td></tr>'}</tbody>
      </table>
    </div>`;
}

async function runOne(modeOverride) {
  const config = readConfig();
  if (modeOverride) config.mode = modeOverride;
  const r = await runPipeline(config);
  renderSummary(r);
  renderChecks(r);
  renderResultsTable(r);
  renderHandoffs(r);
  return r;
}

runBtn.addEventListener('click', async () => {
  runBtn.disabled = true;
  compareBtn.disabled = true;
  try {
    await runOne();
  } catch (error) {
    summaryEl.className = 'panel summary-bad';
    summaryEl.innerHTML = `<h2>运行结论</h2><p class="verdict">参数错误：${error.message}</p>`;
  } finally {
    runBtn.disabled = false;
    compareBtn.disabled = false;
  }
});

compareBtn.addEventListener('click', async () => {
  runBtn.disabled = true;
  compareBtn.disabled = true;
  try {
    const config = readConfig();
    const transfer = await runPipeline({ ...config, mode: 'transfer' });
    const copy = await runPipeline({ ...config, mode: 'copy' });
    summaryEl.className = 'panel summary-ok';
    summaryEl.innerHTML = `
      <h2>对照结论（同参数两种移交实现）</h2>
      <dl class="metrics">
        <dt>配置</dt><dd>${config.frameCount} 帧 × ${formatBytes(config.frameLength)}，次序 <code>${config.order}</code></dd>
        <dt>transfer 旧缓存累计可读</dt><dd><strong>${formatBytes(transfer.totalStaleReadableBytes)}</strong>，耗时 ${transfer.durationMs.toFixed(2)} ms，综合核验 ${transfer.passed ? '通过' : '失败'}</dd>
        <dt>copy 旧缓存累计可读</dt><dd><strong>${formatBytes(copy.totalStaleReadableBytes)}</strong>（${copy.totalStaleReadableBytes} 字节），耗时 ${copy.durationMs.toFixed(2)} ms，综合核验 ${copy.passed ? '通过' : '失败'}</dd>
        <dt>题面基线核对</dt><dd>32×64KiB 时 copy 应恰好为 4 MiB（4,194,304 字节），transfer 必须为 0 字节。</dd>
      </dl>
      <p class="verdict">当前参数下：transfer=${formatBytes(transfer.totalStaleReadableBytes)}，copy=${formatBytes(copy.totalStaleReadableBytes)}。下方表格展示的是 transfer 运行。</p>`;
    renderChecks(transfer);
    renderResultsTable(transfer);
    renderHandoffs(transfer);
  } catch (error) {
    summaryEl.className = 'panel summary-bad';
    summaryEl.innerHTML = `<h2>运行结论</h2><p class="verdict">参数错误：${error.message}</p>`;
  } finally {
    runBtn.disabled = false;
    compareBtn.disabled = false;
  }
});

// 首次加载直接跑题面基线，打开页面即可看到真实结果。
runOne('transfer');
