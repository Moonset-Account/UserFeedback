import { truncateLabel, binaryBudget } from './truncate.js';
import { canvasMeasure, FONT_STACK } from './measurer-browser.js';
import { allSampleVariants } from './samples.js';
import { segmentGraphemes } from './grapheme.js';

const $ = (id) => document.getElementById(id);

const variants = allSampleVariants();
const sampleSel = $('sample');
for (const v of variants) {
  const opt = document.createElement('option');
  opt.value = v.name;
  opt.textContent = `${v.name}（${v.clusters.length} 字素）`;
  sampleSel.appendChild(opt);
}
sampleSel.value = 'sample-37';

const widthInput = $('width');
const suffixInput = $('suffix');

function currentVariant() {
  return variants.find((v) => v.name === sampleSel.value);
}
function currentMode() {
  return document.querySelector('input[name="mode"]:checked').value;
}

// 记录每次候选串测量，供轨迹面板展示。
function tracingMeasure(activeSuffix) {
  const trace = [];
  const fn = (text) => {
    const width = canvasMeasure(text);
    const clusters = segmentGraphemes(text);
    trace.push({
      text,
      width,
      graphemes: clusters.length,
      kind: text === activeSuffix ? 'suffix' : 'prefix',
    });
    return width;
  };
  fn.trace = trace;
  return fn;
}

function render() {
  const variant = currentVariant();
  const columnWidth = Number(widthInput.value);
  const suffix = suffixInput.value || '…/07';
  const mode = currentMode();
  $('width-label').textContent = `${columnWidth}px`;

  const measure = tracingMeasure(suffix);
  const r = truncateLabel({
    text: variant.clusters.join(''),
    columnWidth,
    suffix,
    measureWidth: measure,
    mode,
  });

  // 窄栏渲染：前缀 + 高亮尾标
  const narrow = $('narrow');
  narrow.style.width = `${columnWidth}px`;
  narrow.textContent = '';
  const prefixSpan = document.createElement('span');
  prefixSpan.textContent = r.prefix;
  const suffixSpan = document.createElement('span');
  suffixSpan.className = 'suffix';
  suffixSpan.textContent = r.suffix;
  narrow.append(prefixSpan, suffixSpan);

  $('narrow-meta').textContent =
    `可见 ${r.graphemeCount}/${r.totalGraphemes} 个完整字素 ｜ 前缀宽 ${r.prefixWidth.toFixed(2)}px + ` +
    `尾标宽 ${r.suffixWidth.toFixed(2)}px ｜ 可用前缀宽 ${Math.max(0, r.availableForPrefix).toFixed(2)}px` +
    (r.overflow ? ' ｜ ⚠ 栏宽小于尾标，尾标本身也会溢出' : '');

  // 标尺
  const ruler = $('ruler');
  ruler.style.width = `${columnWidth + 16}px`;
  let rulerText = '';
  for (let x = 0; x < columnWidth; x += 10) rulerText += String(x % 100).padStart(2, ' ');
  ruler.textContent = rulerText;

  // 统计表
  const limit = binaryBudget(r.totalGraphemes) + 1;
  const within = r.measurements <= limit;
  $('stats').innerHTML = [
    ['模式', mode === 'binary' ? '二分查找' : '逐字素穷举'],
    ['总测量次数（含尾标）', `${r.measurements}`],
    ['其中前缀候选测量', `${r.prefixMeasurements}`],
    ['尾标测量', `${r.suffixMeasurements}`],
    ['预算上界', `≤ ${limit}（前缀 ≤ ${limit - 1}）`],
    ['是否满足预算', `<span class="pill ${within ? 'ok' : 'warn'}">${within ? '满足' : '超出'}</span>`],
    ['可见文本', `<span class="mono">${escapeHtml(r.visible)}</span>`],
  ].map(([k, v]) => `<tr><th>${k}</th><td>${v}</td></tr>`).join('');

  // 探测轨迹
  const avail = Math.max(0, r.availableForPrefix);
  $('trace').innerHTML = measure.trace.map((t) => {
    const verdict = t.kind === 'suffix'
      ? `尾标宽 ${t.width.toFixed(2)}px`
      : `${t.width.toFixed(2)}px ${t.width <= avail ? '≤ 可用 ✓ 可行' : '> 可用 ✗ 过宽'}（${t.graphemes} 字素）`;
    return `<li><span class="pill ${t.kind === 'suffix' ? 'warn' : 'ok'}">${t.kind === 'suffix' ? '尾标' : `k=${t.graphemes}`}</span> ` +
      `${escapeHtml(t.text === '' ? '（空前缀）' : t.text)} — ${verdict}</li>`;
  }).join('');

  // 字素簇去向
  const host = $('clusters');
  host.textContent = '';
  variant.clusters.forEach((c, i) => {
    const el = document.createElement('span');
    el.className = `cluster ${i < r.graphemeCount ? 'kept' : 'dropped'}`;
    el.innerHTML = `${escapeHtml(c)}<small>${i + 1}</small>`;
    host.appendChild(el);
  });
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

// 全宽度扫描对比
function runSweep() {
  const tbody = $('sweep');
  tbody.textContent = '';
  for (const v of variants) {
    const full = canvasMeasure(v.clusters.join('')) + canvasMeasure(suffixInput.value || '…/07') + 2;
    let mismatch = 0;
    let maxBin = 0;
    let maxExh = 0;
    for (let w = 0; w <= Math.ceil(full); w += 1) {
      const common = {
        text: v.clusters.join(''), columnWidth: w,
        suffix: suffixInput.value || '…/07', measureWidth: canvasMeasure,
      };
      const bin = truncateLabel({ ...common, mode: 'binary' });
      const exh = truncateLabel({ ...common, mode: 'exhaustive' });
      if (bin.visible !== exh.visible) mismatch += 1;
      maxBin = Math.max(maxBin, bin.measurements);
      maxExh = Math.max(maxExh, exh.measurements);
    }
    const budget = binaryBudget(v.clusters.length) + 1;
    const tr = document.createElement('tr');
    tr.innerHTML =
      `<td>${v.name}</td>` +
      `<td class="num">${Math.ceil(full) + 1}</td>` +
      `<td class="num">${mismatch === 0 ? '<span class="pill ok">0</span>' : `<span class="pill warn">${mismatch}</span>`}</td>` +
      `<td class="num">${maxBin}</td>` +
      `<td class="num">${maxExh}</td>` +
      `<td>≤ ${budget}</td>`;
    tbody.appendChild(tr);
  }
}

function renderAll() {
  render();
  runSweep();
}

sampleSel.addEventListener('change', renderAll);
widthInput.addEventListener('input', render);
suffixInput.addEventListener('input', renderAll);
document.querySelectorAll('input[name="mode"]').forEach((el) => el.addEventListener('change', render));

// 字体加载完成后再测一次，避免首帧字体未就绪
renderAll();
if (document.fonts && document.fonts.ready) {
  document.fonts.ready.then(renderAll);
}
console.log('demo font stack:', FONT_STACK);
