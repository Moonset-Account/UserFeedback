/* 纯逻辑离线核验：不启动服务、不开浏览器、不访问网络。
 * 做法：把 ES Module 源码做最小改写后在当前 Node 进程内加载，
 * 只验证波次规划、类别轮转、FIFO 滚动、快照冻结等可离线判定的逻辑。
 * 涉及 fetch / Worker / Performance 的部分由 tests/harness.js 在浏览器内核验。
 */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

function loadModule(relPath, stubs = {}) {
  let src = fs.readFileSync(path.join(ROOT, relPath), 'utf8');
  const importLines = [];
  src = src.replace(/^import .*?;\s*$/gm, (line) => {
    importLines.push(line);
    return '';
  });
  const imported = {};
  for (const line of importLines) {
    const m = line.match(/import\s*\{([^}]+)\}\s*from\s*'([^']+)'/);
    if (!m) throw new Error(`无法解析导入：${line}`);
    const names = m[1].split(',').map((s) => s.trim()).filter(Boolean);
    const dep = m[2];
    for (const name of names) {
      if (!(name in stubs[dep])) throw new Error(`缺少桩：${dep}.${name}`);
      imported[name] = stubs[dep][name];
    }
  }
  const exportNames = new Set();
  src = src.replace(/export\s+class\s+(\w+)/g, (_, n) => { exportNames.add(n); return `class ${n}`; });
  src = src.replace(/export\s+function\s+(\w+)/g, (_, n) => { exportNames.add(n); return `function ${n}`; });
  src = src.replace(/export\s+const\s+(\w+)/g, (_, n) => { exportNames.add(n); return `const ${n}`; });
  src = src.replace(/export\s*\{[^}]*\}\s*;?/g, (block) => {
    const inner = block.match(/\{([^}]*)\}/)[1];
    inner.split(',').map((s) => s.trim()).filter(Boolean).forEach((n) => exportNames.add(n));
    return '';
  });
  const sandbox = { ...imported, console, Math, JSON, Date, Number, Set, Map, performance: stubs.performance };
  vm.createContext(sandbox);
  vm.runInContext(`${src}\n;`, sandbox, { filename: relPath });
  const out = {};
  for (const n of exportNames) out[n] = sandbox[n];
  return out;
}

let failures = 0;
function check(name, cond, detail) {
  if (cond) {
    console.log(`PASS  ${name}`);
  } else {
    failures += 1;
    console.log(`FAIL  ${name} — ${detail || ''}`);
  }
}
function eq(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

/* ---------- config 桩 ---------- */
const KIND_IDS = ['basemap', 'legend', 'ruler'];
const RESOURCE_KINDS = KIND_IDS.map((id) => ({ id, label: id, file: `assets/${id}.svg` }));

/* ---------- wave-runner ---------- */
const runner = loadModule('js/wave-runner.js', {
  './config.js': { RESOURCE_KINDS, KIND_IDS },
});

check('planWaves 24/4 = 6 整波',
  eq(runner.planWaves(24, 4).map((w) => w.itemCount), [4, 4, 4, 4, 4, 4]));
check('planWaves 37/5 = 7 整波 + 半波(2)',
  eq(runner.planWaves(37, 5).map((w) => w.itemCount), [5, 5, 5, 5, 5, 5, 5, 2]));
check('planWaves 半波标记', runner.planWaves(37, 5)[7].isHalfWave === true);
check('planWaves startIndex 37/5',
  eq(runner.planWaves(37, 5).map((w) => w.startIndex), [0, 5, 10, 15, 20, 25, 30, 35]));
check('planWaves N=0 空', eq(runner.planWaves(0, 4), []));
check('planWaves K>N 单半波', (() => {
  const p = runner.planWaves(2, 5);
  return p.length === 1 && p[0].isHalfWave && p[0].itemCount === 2;
})());
let threw = false;
try { runner.planWaves(-1, 4); } catch { threw = true; }
check('planWaves 负 N 抛错', threw);
threw = false;
try { runner.planWaves(24, 0); } catch { threw = true; }
check('planWaves K=0 抛错', threw);
check('kindOfItem 轮转', runner.kindOfItem(0) === 'basemap'
  && runner.kindOfItem(1) === 'legend' && runner.kindOfItem(2) === 'ruler'
  && runner.kindOfItem(3) === 'basemap' && runner.kindOfItem(36) === 'basemap');

/* ---------- resource-store ---------- */
const storeMod = loadModule('js/resource-store.js', {
  './config.js': { KIND_IDS },
});
{
  const store = new storeMod.ResourceStore(4);
  check('rawCap = K*2 = 8', store.rawCap === 8);
  // 模拟 24 项、每波 4 项、两个环境 → 每波 8 条，共 6 波
  for (let wave = 1; wave <= 6; wave += 1) {
    for (let env = 0; env < 2; env += 1) {
      for (let i = 0; i < 4; i += 1) {
        const idx = (wave - 1) * 4 + i;
        store.addEntry({
          context: env ? 'worker' : 'main',
          wave,
          kind: runner.kindOfItem(idx),
          decodedBodySize: 100,
        });
      }
    }
    store.snapshotWave(wave, 4);
  }
  check('24/4 后原始条目恒为 8', store.rawEntries.length === 8);
  check('保留条目全来自第 6 波', store.rawEntries.every((e) => e.wave === 6));
  const perKind24 = { basemap: 8, legend: 8, ruler: 8 };
  const countOk = KIND_IDS.every((id) => store.totals[id].count === perKind24[id] * 2);
  check('24 项分类次数 = 每类 16（两环境）', countOk, JSON.stringify(store.totals));
  check('总次数 48', store.grandTotal.count === 48);
  check('总解码字节 4800', store.grandTotal.decodedBytes === 4800);
  check('快照 6 份', store.waveHistory.length === 6);
  const snap1 = JSON.parse(JSON.stringify(store.waveHistory[0]));
  check('第 1 波快照累计 8 次',
    KIND_IDS.reduce((s, id) => s + store.waveHistory[0].cumulative[id].count, 0) === 8);
  check('快照深拷贝冻结', eq(store.waveHistory[0], snap1));
}
{
  const store = new storeMod.ResourceStore(5);
  for (let wave = 1; wave <= 8; wave += 1) {
    const items = wave === 8 ? 2 : 5;
    for (let env = 0; env < 2; env += 1) {
      for (let i = 0; i < items; i += 1) {
        const idx = (wave - 1) * 5 + i;
        store.addEntry({
          context: env ? 'worker' : 'main',
          wave,
          kind: runner.kindOfItem(idx),
          decodedBodySize: 50,
        });
      }
    }
    store.snapshotWave(wave, items);
  }
  check('37/5 后保留 10 条', store.rawEntries.length === 10);
  check('末半波 4 条全部在列', store.rawEntries.filter((e) => e.wave === 8).length === 4);
  check('第 7 波保留 6 条', store.rawEntries.filter((e) => e.wave === 7).length === 6);
  check('总次数 74', store.grandTotal.count === 74);
  check('末快照累计 74',
    KIND_IDS.reduce((s, id) => s + store.waveHistory[7].cumulative[id].count, 0) === 74);
}
{
  // 同地址不去重：同一 URL 连续两条都保留
  const store = new storeMod.ResourceStore(2);
  store.addEntry({ context: 'main', wave: 1, kind: 'basemap', name: 'u1', decodedBodySize: 10 });
  store.addEntry({ context: 'worker', wave: 1, kind: 'basemap', name: 'u1', decodedBodySize: 10 });
  check('同 URL 两条均保留', store.rawEntries.length === 2 && store.totals.basemap.count === 2);
  // FIFO：超过 2K 后最旧的被挤出
  store.addEntry({ context: 'main', wave: 2, kind: 'legend', name: 'u2', decodedBodySize: 20 });
  store.addEntry({ context: 'worker', wave: 2, kind: 'ruler', name: 'u3', decodedBodySize: 30 });
  check('FIFO 滚动到 4 条上限', store.rawEntries.length === 4);
  store.addEntry({ context: 'main', wave: 3, kind: 'ruler', name: 'u4', decodedBodySize: 40 });
  check('超限后挤掉最旧一条', store.rawEntries.length === 4 && store.rawEntries[0].name === 'u1'
    && store.rawEntries[3].name === 'u4');
  check('累计不受滚动影响', store.grandTotal.count === 5
    && store.grandTotal.decodedBytes === 10 + 10 + 20 + 30 + 40);
}

console.log('');
if (failures) {
  console.log(`离线逻辑核验：${failures} 项失败`);
  process.exit(1);
} else {
  console.log('离线逻辑核验全部通过（浏览器相关断言见 tests/harness.js）');
}
