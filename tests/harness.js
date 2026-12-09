import { Experiment } from '../js/app.js';
import { planWaves, kindOfItem } from '../js/wave-runner.js';
import { KIND_IDS } from '../js/config.js';

/* ---------------- 轻量断言框架（无外部依赖、纯本地） ---------------- */
const cases = [];
function test(name, fn) {
  cases.push({ name, fn });
}
function assert(cond, detail) {
  if (!cond) throw new Error(detail || '断言失败');
}
function assertEq(actual, expected, label) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  assert(a === e, `${label || '值不相等'}：期望 ${e}，实际 ${a}`);
}

function expectedKindCounts(n) {
  const c = Object.fromEntries(KIND_IDS.map((id) => [id, 0]));
  for (let i = 0; i < n; i += 1) c[kindOfItem(i)] += 1;
  return c;
}

async function fetchByteSize(kindFile) {
  const url = new URL(`../${kindFile}`, import.meta.url).href;
  const res = await fetch(`${url}?size-probe=${Math.random()}`, { cache: 'no-store' });
  assert(res.ok, `探测 ${kindFile} 失败：${res.status}`);
  const buf = await res.arrayBuffer();
  return { size: buf.byteLength, url };
}

const FILE = {
  basemap: 'assets/basemap.svg',
  legend: 'assets/legend.svg',
  ruler: 'assets/ruler.svg',
};

/* ---------------- T1：波次规划纯函数 ---------------- */
test('T1 planWaves：24 项 / 每波 4 → 6 个整波，37 项 / 每波 5 → 7 整波 + 1 半波', () => {
  const p24 = planWaves(24, 4);
  assertEq(p24.length, 6, '24/K4 波数');
  assert(p24.every((w) => w.itemCount === 4 && !w.isHalfWave), '24/K4 全部为整波');
  assertEq(p24.map((w) => w.startIndex), [0, 4, 8, 12, 16, 20], '24/K4 起始下标');

  const p37 = planWaves(37, 5);
  assertEq(p37.length, 8, '37/K5 波数');
  assertEq(p37[7].itemCount, 2, '末波项目数');
  assert(p37[7].isHalfWave, '末波必须标记为半波');
  assertEq(p37[7].startIndex, 35, '末波起始下标');
  assertEq(p37.slice(0, 7).every((w) => w.itemCount === 5), true, '前 7 波为整波');
  assertEq(planWaves(0, 4).length, 0, 'N=0 时没有波次');
  assertEq(planWaves(2, 5).length, 1, 'K>N 时只有一个半波');
  assert(planWaves(2, 5)[0].isHalfWave, 'K>N 的单波是半波');
  let threw = false;
  try { planWaves(-1, 4); } catch { threw = true; }
  assert(threw, '负 N 必须抛错');
  threw = false;
  try { planWaves(24, 0); } catch { threw = true; }
  assert(threw, 'K=0 必须抛错');
});

test('T1b kindOfItem：项目在底图/图例/标尺间稳定轮转', () => {
  assertEq(kindOfItem(0), 'basemap');
  assertEq(kindOfItem(1), 'legend');
  assertEq(kindOfItem(2), 'ruler');
  assertEq(kindOfItem(3), 'basemap');
  assertEq(kindOfItem(36), 'basemap', '第 37 项（下标 36）');
});

/* ---------------- T2：24 项 / K=4 全量 ---------------- */
test('T2 24 项/K4：两环境真实响应全部计入，原始条目恒为 8 条', async () => {
  const exp = new Experiment(4);
  const waveRecords = [];
  await exp.run(24, 4, { onWave: (r) => waveRecords.push(r) });
  const { store } = exp;

  assertEq(waveRecords.length, 6, '波次记录数');
  const perKind = expectedKindCounts(24);

  // 分类总次数：每个项目在两个环境各一次真实响应
  for (const id of KIND_IDS) {
    assertEq(store.totals[id].count, perKind[id] * 2, `${id} 总次数`);
  }
  assertEq(store.grandTotal.count, 48, '分类总次数合计');

  // 每波：每环境 4 个请求 → 两环境合计 8 条
  for (const rec of waveRecords) {
    assertEq(rec.mainEntries.length, 4, `第${rec.wave}波主文档条目`);
    assertEq(rec.workerEntries.length, 4, `第${rec.wave}波工作线程条目`);
  }
  assertEq(store.rawEntries.length, 8, '原始条目滚动保留数');
  assertEq(store.rawCap, 8, '原始条目上限 = K*2');

  // 条目按波次 FIFO 滚动：保留的全是最后一波
  assert(store.rawEntries.every((e) => e.wave === 6), '保留条目全部来自第 6 波');
  const ctx = { main: 0, worker: 0 };
  for (const e of store.rawEntries) ctx[e.context] += 1;
  assertEq(ctx, { main: 4, worker: 4 }, '保留条目环境分布');

  // 每波结束主文档 buffer 已清空，但数据已入账不丢
  for (const rec of waveRecords) {
    assertEq(rec.mainBufferAfterClear, 0, `第${rec.wave}波清空后主文档条目`);
    assert(rec.mainBufferCleared >= 4, `第${rec.wave}波清空前主文档至少有本波 4 条`);
  }

  // 累计快照：第 w 波后次数 = 截至该波项目数 * 2
  for (const rec of waveRecords) {
    const itemsSoFar = rec.wave * 4;
    let snapTotal = 0;
    for (const id of KIND_IDS) snapTotal += rec.snapshot.cumulative[id].count;
    assertEq(snapTotal, itemsSoFar * 2, `第${rec.wave}波快照累计次数`);
    assertEq(rec.snapshot.rawRetained, Math.min(8, itemsSoFar * 2), `第${rec.wave}波快照保留条目`);
  }
});

/* ---------------- T3：37 项 / K=5，末半波必须计入 ---------------- */
test('T3 37 项/K5：保留 10 条且最后半波的 4 条响应全部在列', async () => {
  const exp = new Experiment(5);
  const waveRecords = [];
  await exp.run(37, 5, { onWave: (r) => waveRecords.push(r) });
  const { store } = exp;

  assertEq(waveRecords.length, 8, '波次数');
  const last = waveRecords[7];
  assert(last.isHalfWave, '第 8 波是半波');
  assertEq(last.itemCount, 2, '半波项目数');
  assertEq(last.mainEntries.length, 2, '半波主文档条目');
  assertEq(last.workerEntries.length, 2, '半波工作线程条目');

  const perKind = expectedKindCounts(37);
  for (const id of KIND_IDS) {
    assertEq(store.totals[id].count, perKind[id] * 2, `${id} 总次数（含半波）`);
  }
  assertEq(store.grandTotal.count, 74, '总次数 37*2');

  assertEq(store.rawEntries.length, 10, '原始条目保留 10 条');
  assertEq(store.rawCap, 10, '原始条目上限 = K*2');
  const halfWaveEntries = store.rawEntries.filter((e) => e.wave === 8);
  assertEq(halfWaveEntries.length, 4, '最后半波的 4 条响应全部保留');
  const wave7Entries = store.rawEntries.filter((e) => e.wave === 7);
  assertEq(wave7Entries.length, 6, '其余 6 条来自第 7 波（FIFO）');
  assert(
    store.rawEntries.every((e) => e.wave === 7 || e.wave === 8),
    '保留条目只可能来自最新两波',
  );

  // 半波结束后的累计快照与最终累计一致
  const finalSnap = store.waveHistory[7];
  let snapTotal = 0;
  for (const id of KIND_IDS) snapTotal += finalSnap.cumulative[id].count;
  assertEq(snapTotal, 74, '末快照累计含半波全部响应');
});

/* ---------------- T4：同地址重复响应不去重 ---------------- */
test('T4 同 URL 在两个环境各自独立计数，绝不按地址去重', async () => {
  const exp = new Experiment(4);
  const rec = await exp.runWave(1, 0, 4);
  const all = [...rec.mainEntries, ...rec.workerEntries];
  assertEq(all.length, 8, '4 项 × 2 环境 = 8 条');

  // 主文档与线程的 URL 完全相同
  const mainUrls = rec.mainEntries.map((e) => e.name).sort();
  const workerUrls = rec.workerEntries.map((e) => e.name).sort();
  assertEq(mainUrls, workerUrls, '两环境请求地址一一相同');

  // 同一 URL 在合并后出现两次（每个环境各一）
  const nameCount = new Map();
  for (const e of all) nameCount.set(e.name, (nameCount.get(e.name) || 0) + 1);
  assert([...nameCount.values()].every((v) => v === 2), '每个地址恰好保留 2 条计时记录');
  assertEq(exp.store.grandTotal.count, 8, '重复地址全部计入总次数');
});

/* ---------------- T5：解码字节与真实文件一致 ---------------- */
test('T5 解码字节：同源真实响应的 decodedBodySize 等于文件实际字节', async () => {
  const sizes = {};
  for (const id of KIND_IDS) {
    // eslint-disable-next-line no-await-in-loop
    sizes[id] = (await fetchByteSize(FILE[id])).size;
    assert(sizes[id] > 0, `${id} 文件非空`);
  }

  const exp = new Experiment(3);
  // 3 项正好各一类
  const rec = await exp.runWave(1, 0, 3);
  const all = [...rec.mainEntries, ...rec.workerEntries];
  assertEq(all.length, 6, '3 项 × 2 环境');

  for (const e of all) {
    assertEq(e.decodedBodySize, sizes[e.kind], `${e.context}/${e.kind} 解码字节`);
    assert(e.duration >= 0, '耗时非负');
  }
  const expectedBytes = KIND_IDS.reduce((sum, id) => sum + sizes[id] * 2, 0);
  assertEq(exp.store.grandTotal.decodedBytes, expectedBytes, '解码字节合计');
  for (const id of KIND_IDS) {
    assertEq(exp.store.totals[id].decodedBytes, sizes[id] * 2, `${id} 累计解码字节`);
  }
});

/* ---------------- T6：快照冻结，后续波次不改写历史 ---------------- */
test('T6 每波快照是冻结深拷贝：后续累计变化不影响历史快照', async () => {
  const exp = new Experiment(2);
  const r1 = await exp.runWave(1, 0, 2);
  const snap1Copy = JSON.parse(JSON.stringify(r1.snapshot));
  await exp.runWave(2, 2, 2);
  assertEq(r1.snapshot, snap1Copy, '第 1 波快照在第 2 波后保持不变');
  assertEq(exp.store.waveHistory[0], snap1Copy, '历史数组里的第 1 份快照未被改写');
  let total1 = 0;
  for (const id of KIND_IDS) total1 += r1.snapshot.cumulative[id].count;
  assertEq(total1, 4, '第 1 波快照累计 4 次（2 项×2 环境）');
  assertEq(exp.store.grandTotal.count, 8, '最终累计 8 次');
});

/* ---------------- T7：404 边界——真实响应仍计入，解码字节为 0 ---------------- */
test('T7 边界：图例请求不存在地址（404），响应仍计入次数且不影响其他类别', async () => {
  const exp = new Experiment(3);
  const rec = await exp.runWave(1, 0, 3, { missingKinds: new Set(['legend']) });
  const all = [...rec.mainEntries, ...rec.workerEntries];
  assertEq(all.length, 6, '404 不减少计时条目数');

  const legendEntries = all.filter((e) => e.kind === 'legend');
  assertEq(legendEntries.length, 2, '两个环境的图例 404 各一条');
  for (const e of legendEntries) {
    assertEq(e.responseStatus, 404, '图例条目 HTTP 状态为 404');
    assertEq(e.decodedBodySize, 0, '404 响应解码字节为 0');
  }
  const okEntries = all.filter((e) => e.kind !== 'legend');
  for (const e of okEntries) {
    assertEq(e.responseStatus, 200, `${e.kind} 正常响应 200`);
    assert(e.decodedBodySize > 0, `${e.kind} 解码字节为正`);
  }
  assertEq(exp.store.totals.legend.count, 2, '图例 404 仍计入分类次数');
  assertEq(exp.store.totals.legend.decodedBytes, 0, '图例累计解码字节为 0');

  // 主文档结果与线程结果里都能看到 404
  const legendResults = [...rec.mainResults, ...rec.workerResults].filter((r) => r.kind === 'legend');
  assert(legendResults.every((r) => r.status === 404), '两个环境的 fetch 结果均为 404');
});

/* ---------------- T8：N=0 空输入 ---------------- */
test('T8 边界：N=0 不产生波次、不产生条目，累计保持 0', async () => {
  const exp = new Experiment(4);
  const events = [];
  const store = await exp.run(0, 4, { onWave: () => events.push(1) });
  assertEq(events.length, 0, '无 onWave 回调');
  assertEq(store.waveHistory.length, 0, '无历史快照');
  assertEq(store.rawEntries.length, 0, '无原始条目');
  assertEq(store.grandTotal, { count: 0, decodedBytes: 0 }, '总计为 0');
  for (const id of KIND_IDS) {
    assertEq(store.totals[id], { count: 0, decodedBytes: 0 }, `${id} 为 0`);
  }
});

/* ---------------- T9：K>N，唯一一波就是半波 ---------------- */
test('T9 边界：N=2、K=5 → 单个半波，两环境合计 4 条且全部保留', async () => {
  const exp = new Experiment(5);
  const recs = [];
  await exp.run(2, 5, { onWave: (r) => recs.push(r) });
  assertEq(recs.length, 1, '只有一波');
  assert(recs[0].isHalfWave, '该波标记为半波');
  assertEq(exp.store.rawEntries.length, 4, '保留 4 条（2 项×2 环境）');
  assertEq(exp.store.rawCap, 10, '上限仍为 K*2=10');
  assertEq(exp.store.grandTotal.count, 4, '累计 4 次');
});

/* ---------------- T10：线程终止不带走贡献 ---------------- */
test('T10 工作线程每波终止：贡献在终止后仍完整保留，且新线程独立计时', async () => {
  const exp = new Experiment(2);
  const r1 = await exp.runWave(1, 0, 2);
  assertEq(r1.workerEntries.length, 2, '第 1 波线程回传 2 条');
  const workerBytesAfterW1 = exp.store.rawEntries
    .filter((e) => e.context === 'worker')
    .reduce((s, e) => s + e.decodedBodySize, 0);
  assert(workerBytesAfterW1 > 0, '线程解码字节已入账');

  // 再开一波（内部是全新 Worker），第 1 波的线程贡献仍在累计值里
  await exp.runWave(2, 2, 2);
  assertEq(exp.store.grandTotal.count, 8, '两波累计 8 次，未被线程终止带走');
  for (const id of KIND_IDS) {
    const perKind = [0, 1, 2, 3].map(kindOfItem).filter((k) => k === id).length;
    assertEq(exp.store.totals[id].count, perKind * 2, `${id} 次数不受线程终止影响`);
  }
});

/* ---------------- T11：FIFO 滚动在多波下的稳定性 ---------------- */
test('T11 多波滚动：任意时刻原始条目数不超过 2K，且始终为最新条目', async () => {
  const exp = new Experiment(3);
  const seen = [];
  await exp.run(10, 3, {
    onWave: (r) => {
      seen.push({
        wave: r.wave,
        len: exp.store.rawEntries.length,
        cap: exp.store.rawCap,
        waves: [...new Set(exp.store.rawEntries.map((e) => e.wave))],
      });
    },
  });
  for (const s of seen) {
    assert(s.len <= s.cap, `第${s.wave}波后条目数 ${s.len} 不超过上限 ${s.cap}`);
  }
  // 10 项/K3 → 3,3,3,1：前 3 波各 6 条，末半波 1 项×2 环境 = 2 条
  assertEq(seen.map((s) => s.len), [6, 6, 6, 2], '各波后保留条目数');
  assert(seen[3].waves.includes(4), '末半波条目在保留集合中');
  assertEq(seen[3].waves, [3, 4], 'FIFO 后只保留最新两波（半波挤掉部分旧条目）');
  assertEq(exp.store.rawEntries.length, 2, '最终原始条目 2 条（末半波）');
  assert(exp.store.rawEntries.every((e) => e.wave === 4), '最终保留的就是末半波条目');
});

/* ---------------- 运行器 ---------------- */
async function main() {
  const summary = document.getElementById('summary');
  const host = document.getElementById('cases');
  const results = [];

  for (const c of cases) {
    const box = document.createElement('div');
    box.className = 'case';
    box.innerHTML = `<h3><span class="state">⏳ 运行中</span> ${c.name}</h3><pre class="detail"></pre>`;
    host.appendChild(box);
    const started = performance.now();
    try {
      // eslint-disable-next-line no-await-in-loop
      await c.fn();
      const ms = (performance.now() - started).toFixed(0);
      box.classList.add('pass');
      box.querySelector('.state').textContent = `✅ 通过（${ms} ms）`;
      results.push({ name: c.name, pass: true, ms: Number(ms) });
    } catch (err) {
      box.classList.add('fail');
      box.querySelector('.state').textContent = '❌ 失败';
      box.querySelector('.detail').textContent = err && err.stack ? err.stack : String(err);
      results.push({ name: c.name, pass: false, error: String(err && err.message || err) });
    }
  }

  const passCount = results.filter((r) => r.pass).length;
  const allPass = passCount === results.length;
  summary.className = allPass ? 'pass' : 'fail';
  summary.textContent = allPass
    ? `全部 ${results.length} 项核验通过 ✅（总耗时 ${results.reduce((s, r) => s + r.ms, 0)} ms）`
    : `${passCount}/${results.length} 项通过，${results.length - passCount} 项失败 ❌`;

  window.__harnessResults = {
    allPass,
    passCount,
    total: results.length,
    results,
    finishedAt: new Date().toISOString(),
  };
}

main().catch((err) => {
  const summary = document.getElementById('summary');
  summary.className = 'fail';
  summary.textContent = `测试运行器异常：${err.message || err}`;
  window.__harnessResults = { allPass: false, error: String(err) };
});
