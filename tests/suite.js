// 共享测试套件：Node 运行器与浏览器测试页都导入本文件，保证“同一套真实测试”。
// 覆盖：
//  A. 32 栏 / 45 栏的栏数与编号规则；
//  B. 每栏语义锚点硬期望（缺口穿透到下层、交叠区归最上层、空白清空）；
//  C. 每栏每条轮廓边的 边界/内/外 三点，以及缺口壁边界内外的叠放裁决；
//  D. 全部探针点（含数千随机点）上，优化引擎与独立 oracle 结果逐一一致；
//  E. 凹单环 与 外轮廓+缺口环 两种几何描述等价；
//  F. 精确轮廓检查计数器完整性 + 整轮平均 <= 2 次/点、单点峰值 <= 2；
//  G. 12000 点加压轮的预算与吞吐；
//  H. 32 -> 45 栏时缺口位置模式确实改变；数据确定性可复现。

import { buildDataset, DATASET_KEYS } from '../src/datasets.js';
import { buildProbeRound, buildStressPoints } from '../src/probes.js';
import { HitEngine } from '../src/hitengine.js';
import { oracleHit, checkGapDecomposition, naiveFullScanCount } from '../src/oracle.js';
import { nowMs } from '../src/geometry.js';

function avg(arr) {
  if (!arr.length) return 0;
  let s = 0;
  for (const v of arr) s += v;
  return s / arr.length;
}
function maxOf(arr) {
  let m = 0;
  for (const v of arr) if (v > m) m = v;
  return m;
}

/** 运行整套核验，返回可序列化报告（无 DOM 依赖）。 */
export function runSuite() {
  const checks = [];
  const check = (name, ok, detail = '') => {
    checks.push({ name, ok: !!ok, detail: detail === '' ? '' : String(detail) });
  };

  const reportDatasets = {};

  for (const key of DATASET_KEYS) {
    const ds = buildDataset(key);
    const round = buildProbeRound(ds);
    const tag = ds.key;
    const perf = {};

    // ---- A. 结构与编号 ----
    check(`[${tag}] 栏数为 ${ds.columns}`, ds.columns === (key === 'sample32' ? 32 : 45), `columns=${ds.columns}`);
    check(`[${tag}] 热区总数 = 2×栏数`, ds.zones.length === ds.columns * 2, `zones=${ds.zones.length}`);
    const nos = ds.zones.map((z) => z.no).sort((a, b) => a - b);
    const expectedNos = Array.from({ length: ds.columns * 2 }, (_, i) => i + 1);
    check(`[${tag}] 悬停编号为 1..${ds.columns * 2} 且无重复`, JSON.stringify(nos) === JSON.stringify(expectedNos), nos.join(','));
    const parityOk = ds.columns.every((col) => col.lower.no === col.column * 2 - 1 && col.upper.no === col.column * 2);
    check(`[${tag}] 编号规则：下层奇数 2c-1 / 上层偶数 2c`, parityOk);

    // ---- B. 语义锚点硬期望（直接驱动优化引擎）----
    let semanticFails = 0;
    const semanticDetails = [];
    for (const pt of round.curated) {
      const isHardSemantic = pt.kind === 'semantic' || pt.kind === 'semantic-gap' || pt.kind === 'blank';
      if (!isHardSemantic || pt.expectLayer === undefined) continue;
      const engine = new HitEngine(ds);
      const r = engine.hitTest(pt.p);
      const gotLayer = r.zone ? r.zone.layer : null;
      const gotNo = r.zone ? r.zone.no : null;
      const okLayer = gotLayer === pt.expectLayer;
      const okNo = pt.expectNo === null ? r.zone === null : gotNo === pt.expectNo;
      if (!okLayer || !okNo) {
        semanticFails += 1;
        semanticDetails.push(`${pt.id}: expect ${pt.expectLayer || 'null'}#${pt.expectNo ?? '-'} got ${gotLayer || 'null'}#${gotNo ?? '-'}`);
      }
    }
    check(
      `[${tag}] 语义锚点全部符合设计意图（含缺口穿透与空白清空）`,
      semanticFails === 0,
      semanticFails === 0 ? `${round.curated.filter((p) => p.kind.startsWith('semantic') || p.kind === 'blank').length} 个硬期望点通过` : semanticDetails.slice(0, 6).join('；'),
    );

    // ---- B2. 缺口三条壁的 边界/内/外 专门裁决 ----
    let notchFails = 0;
    const notchDetails = [];
    for (const col of ds.columns) {
      const u = col.upper;
      const l = col.lower;
      for (const ei of u.gap.notchEdgeIndices) {
        for (const suffix of ['on', 'in', 'out']) {
          const id = `${u.id}-e${ei}-${suffix}`;
          const pt = round.curated.find((q) => q.id === id);
          if (!pt) { notchFails += 1; notchDetails.push(`missing ${id}`); continue; }
          const engine = new HitEngine(ds);
          const r = engine.hitTest(pt.p);
          let want;
          if (suffix === 'out') want = l; // 沿缺口外法向 = 进入透明缺口 -> 下层
          else want = u; // 边界点/内侧点归属上层轮廓
          if (!r.zone || r.zone.id !== want.id) {
            notchFails += 1;
            notchDetails.push(`${id}: want ${want.id} got ${r.zone ? r.zone.id : 'null'}`);
          }
        }
      }
    }
    check(
      `[${tag}] 每栏缺口壁 边界/内/外 共 ${ds.columns * 9} 点叠放裁决正确`,
      notchFails === 0,
      notchFails === 0 ? `3 条缺口壁 × 3 点 × ${ds.columns} 栏全部正确` : notchDetails.slice(0, 6).join('；'),
    );

    // ---- D. 全量点：引擎 vs 独立 oracle ----
    const engine = new HitEngine(ds);
    const mismatches = [];
    const t0 = nowMs();
    for (const pt of round.points) {
      const r = engine.hitTest(pt.p);
      const o = oracleHit(ds, pt.p);
      const eId = r.zone ? r.zone.id : null;
      const oId = o.zone ? o.zone.id : null;
      if (eId !== oId) {
        mismatches.push({ id: pt.id, x: Number(pt.p.x.toFixed(3)), y: Number(pt.p.y.toFixed(3)), engine: eId, oracle: oId });
      }
    }
    const roundMs = nowMs() - t0;
    check(
      `[${tag}] 全轮 ${round.points.length} 点与独立 oracle 逐点一致`,
      mismatches.length === 0,
      mismatches.length === 0 ? `curated ${round.curated.length} + 随机 ${round.points.length - round.curated.length}，0 分歧` : JSON.stringify(mismatches.slice(0, 5)),
    );

    // ---- E. 几何分解等价 ----
    const decompMismatch = checkGapDecomposition(ds, 200);
    check(`[${tag}] 凹单环 ≡ 外轮廓−缺口环（每上层 200 随机内点）`, decompMismatch.length === 0,
      decompMismatch.length === 0 ? `共 ${ds.columns * 200} 个采样点等价` : JSON.stringify(decompMismatch.slice(0, 3)));

    // ---- F. 计数器完整性与预算 ----
    const sumPerPoint = engine.perPointExact.reduce((a, b) => a + b, 0);
    check(`[${tag}] 精确检查计数器与逐点记录求和一致`, engine.exactChecks === sumPerPoint,
      `counter=${engine.exactChecks} sum=${sumPerPoint}`);

    const n = round.points.length;
    const avgExact = engine.exactChecks / n;
    const maxExact = maxOf(engine.perPointExact);
    check(`[${tag}] 整轮平均精确轮廓检查 ≤ 2 次/点（题面预算）`, avgExact <= 2,
      `E=${engine.exactChecks} / N=${n} = ${avgExact.toFixed(4)} 次/点；预算 2N=${2 * n}；余量 ${(2 * n - engine.exactChecks)} 次`);
    check(`[${tag}] 单点精确检查峰值 ≤ 2（栏路由+双区有界）`, maxExact <= 2, `max=${maxExact}`);

    // 预算是否同时满足“平均最多两次”的另一种表述：总次数不超过 2N
    check(`[${tag}] 总精确检查次数不超过预算 2N`, engine.exactChecks <= 2 * n,
      `E=${engine.exactChecks} <= 2N=${2 * n}；超出预算 ${Math.max(0, engine.exactChecks - 2 * n)} 次`);

    // ---- G. 12000 点加压轮 ----
    const stress = buildStressPoints(ds, 12000);
    const engine2 = new HitEngine(ds);
    const t1 = nowMs();
    for (const p of stress) engine2.hitTest(p);
    const stressMs = nowMs() - t1;
    const stressAvg = engine2.exactChecks / stress.length;
    const stressMax = maxOf(engine2.perPointExact);
    check(`[${tag}] 加压轮 12000 点预算仍达标`, stressAvg <= 2 && stressMax <= 2,
      `E=${engine2.exactChecks} avg=${stressAvg.toFixed(4)} max=${stressMax}，耗时 ${stressMs.toFixed(1)}ms（${Math.round(stress.length / Math.max(stressMs / 1000, 1e-6))} 点/秒）`);
    check(`[${tag}] 加压轮耗时 < 3000ms（纯前端 JS）`, stressMs < 3000, `${stressMs.toFixed(1)}ms`);

    // ---- 朴素基线对照（真实计数，用于说明冗余被消除的量级）----
    const naiveChecks = naiveFullScanCount(ds, n);
    perf[key] = {
      label: ds.label,
      columns: ds.columns,
      zoneCount: ds.zones.length,
      pointCount: n,
      curatedCount: round.curated.length,
      exactChecks: engine.exactChecks,
      avgPerPoint: avgExact,
      maxPerPoint: maxExact,
      bboxChecks: engine.bboxChecks,
      bboxRejects: engine.bboxRejects,
      roundMs: Number(roundMs.toFixed(2)),
      throughput: Math.round(n / Math.max(roundMs / 1000, 1e-6)),
      stress: {
        points: stress.length,
        exactChecks: engine2.exactChecks,
        avgPerPoint: stressAvg,
        maxPerPoint: stressMax,
        ms: Number(stressMs.toFixed(2)),
        opsPerSec: Math.round(stress.length / Math.max(stressMs / 1000, 1e-6)),
      },
      naiveFullScanChecks: naiveChecks,
      naiveAvgPerPoint: ds.zones.length,
      savedVsNaive: naiveChecks - engine.exactChecks,
      mismatches: mismatches.slice(0, 5),
      decompositionMismatches: decompMismatch.length,
    };
    reportDatasets[key] = perf[key];
  }

  // ---- H. 32 -> 45 缺口位置改变 + 确定性 ----
  const d32 = buildDataset('sample32');
  const d45 = buildDataset('wide45');
  let sameOffset = 0;
  const offsetPairs = [];
  for (let i = 0; i < 32; i += 1) {
    const a = d32.columns[i].upper.gap.offsetFrac;
    const b = d45.columns[i].upper.gap.offsetFrac;
    offsetPairs.push({ i: i + 1, a: Number(a.toFixed(3)), b: Number(b.toFixed(3)) });
    if (Math.abs(a - b) < 1e-12) sameOffset += 1;
  }
  const changed = 32 - sameOffset;
  check('[cross] 45 栏变体采用不同缺口位置模式（前 32 栏归一化偏移至少 28/32 改变）', changed >= 28,
    `改变 ${changed}/32；相同 ${sameOffset}/32`);
  check('[cross] 45 栏缺口深度/形状参数与 32 样本分布不同（模式 B 含非对称）',
    d45.gapPattern === 'B' && d32.gapPattern === 'A', `patterns=${d32.gapPattern}->${d45.gapPattern}`);

  const rerun = buildDataset('sample32');
  const sig1 = JSON.stringify(d32.zones.map((z) => z.ring));
  const sig2 = JSON.stringify(rerun.zones.map((z) => z.ring));
  check('[cross] 同一配置重复构造几何完全一致（确定性合成输入）', sig1 === sig2);

  const passed = checks.filter((c) => c.ok).length;
  return {
    ok: passed === checks.length,
    total: checks.length,
    passed,
    failed: checks.length - passed,
    checks,
    datasets: reportDatasets,
    gapOffsetPairs: offsetPairs,
    gapChanged: changed,
    gapSame: sameOffset,
  };
}

/** 供 Node CLI 使用的纯文本报告。 */
export function formatTextReport(report) {
  const lines = [];
  lines.push('============================================================');
  lines.push(' 交叠多边形热区 · 透明缺口穿透 —— 核验报告');
  lines.push('============================================================');
  for (const c of report.checks) {
    lines.push(`${c.ok ? 'PASS' : 'FAIL'}  ${c.name}${c.detail ? `\n         ${c.detail}` : ''}`);
  }
  lines.push('------------------------------------------------------------');
  for (const key of DATASET_KEYS) {
    const d = report.datasets[key];
    lines.push(`[${d.label}]`);
    lines.push(`  探针点 ${d.pointCount}（curated ${d.curatedCount}）  热区 ${d.zoneCount}`);
    lines.push(`  精确轮廓检查 E=${d.exactChecks}  平均 ${d.avgPerPoint.toFixed(4)}/点  峰值 ${d.maxPerPoint}`);
    lines.push(`  预算 2N=${2 * d.pointCount}  余量 ${2 * d.pointCount - d.exactChecks} 次`);
    lines.push(`  包围盒粗筛 ${d.bboxChecks} 次，拒绝 ${d.bboxRejects} 次`);
    lines.push(`  整轮耗时 ${d.roundMs}ms（${d.throughput} 点/秒）`);
    lines.push(`  加压 12000 点：E=${d.stress.exactChecks} avg=${d.stress.avgPerPoint.toFixed(4)} max=${d.stress.maxPerPoint} ${d.stress.ms}ms`);
    lines.push(`  朴素全量扫描对照：${d.naiveFullScanChecks} 次（${d.naiveAvgPerPoint}/点），优化后减少 ${d.savedVsNaive} 次`);
  }
  lines.push('------------------------------------------------------------');
  lines.push(`合计：${report.passed}/${report.total} 通过，${report.failed} 失败；45 轮缺口位置改变 ${report.gapChanged}/32。`);
  lines.push(report.ok ? 'RESULT: ALL TESTS PASSED' : 'RESULT: TESTS FAILED');
  lines.push('============================================================');
  return lines.join('\n');
}
