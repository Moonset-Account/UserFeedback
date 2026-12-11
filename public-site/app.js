// 公开站页面逻辑：只依赖 buckets.js（无任何 source map / VLQ 能力）。
import {
  bucketOf,
  bucketsForInterval,
  canonicalPublicBytes,
  publicExportObject,
} from './vendor/buckets.js';

// ---------- 繁忙格可视化（格 0..3） ----------
const grid = document.getElementById('grid');
const busy = new Set(bucketsForInterval(10, 30)); // [10,30) -> 格 1、2
for (let b = 0; b <= 3; b += 1) {
  const cell = document.createElement('div');
  cell.className = `cell ${busy.has(b) ? 'busy' : 'idle'}`;
  cell.textContent = String(b);
  cell.title = `格 ${b} = [${b * 10}ms, ${(b + 1) * 10}ms)`;
  grid.appendChild(cell);
}

// ---------- 三种等价上报：整段区间 / 细拆区间 / 点采样 ----------
function bytesFromBuckets(bucketList) {
  return canonicalPublicBytes(bucketList);
}

const whole = bucketsForInterval(10, 30);
const split = [
  ...bucketsForInterval(10, 15),
  ...bucketsForInterval(15, 22),
  ...bucketsForInterval(22, 30),
];

// 浏览器本地构造的合成点采样（含重复时间戳），只用时间戳，不带任何内部计数。
const pointBuckets = [];
for (let t = 10; t < 30; t += 1) {
  pointBuckets.push(bucketOf(t));
  pointBuckets.push(bucketOf(t + 0.5)); // 同格重复，验证只影响“是否繁忙”
}

const variants = [
  ['忙区整体上报（区间 [10,30)）', whole],
  ['拆成 3 个小区间上报', split],
  ['点采样上报（含同格重复）', pointBuckets],
];

const byteTable = document.getElementById('byte-table');
const signatures = new Set();
for (const [label, bucketList] of variants) {
  const bytes = bytesFromBuckets(bucketList);
  signatures.add(Array.from(bytes).join(','));
  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td>${label}</td>
    <td><code>${JSON.stringify(publicExportObject(bucketList))}</code></td>
    <td>${bytes.length}</td>`;
  byteTable.appendChild(tr);
}

const verdict = document.getElementById('byte-verdict');
verdict.className = signatures.size === 1 ? 'ok' : 'bad';
verdict.textContent = signatures.size === 1
  ? '✔ 三种上报方式产生的公开字节完全相同（与拆分粒度、到达顺序无关）。'
  : '✘ 字节不一致，存在实现缺陷。';

// ---------- 生产入口映射探测（外网视角） ----------
const probePaths = [
  ['晚刊', '/evening/shell.js', '/evening/shell.js.map'],
  ['晨刊', '/morning/shell.js', '/morning/shell.js.map'],
];

const probeTable = document.getElementById('probe-table');
let mapCount = 0;

for (const [edition, scriptPath, mapPath] of probePaths) {
  // 先确认脚本本身可下载，再探测映射。
  const scriptRes = await fetch(scriptPath);
  const scriptText = scriptRes.ok ? await scriptRes.text() : '';
  const hasMappingComment = scriptText.includes('sourceMappingURL');

  const mapRes = await fetch(mapPath);
  if (mapRes.status === 200) mapCount += 1;

  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td>${edition}</td>
    <td><code>${scriptPath}</code> + <code>${mapPath}</code></td>
    <td>脚本 ${scriptRes.status}；映射 ${mapRes.status}；
        脚本内 sourceMappingURL：<span class="${hasMappingComment ? 'bad' : 'ok'}">
        ${hasMappingComment ? '存在' : '无'}</span></td>`;
  probeTable.appendChild(tr);
}

const mapVerdict = document.getElementById('map-verdict');
mapVerdict.className = mapCount === 0 ? 'ok' : 'bad';
mapVerdict.textContent = mapCount === 0
  ? '✔ 外网从两个生产入口取得的源码映射数均为 0。'
  : `✘ 意外取得 ${mapCount} 份映射。`;
