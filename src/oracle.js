// 独立测试预言（oracle）：
// 不使用栏路由、包围盒粗筛或射线法；对全部热区按真实叠放顺序
// （栏号升序；同栏上层先于下层）逐个用绕数法做精确轮廓判定，首个命中即真值。
// 它与 HitEngine 共享同一份场景数据，但判定算法与过滤结构完全独立，
// 用于核验“悬停编号必须与实际可见形状及叠放顺序一致”。

import { windingContains } from './geometry.js';

const layerRank = { upper: 0, lower: 1 };

/** 严格按叠放顺序的全量暴力命中。返回 { zone, evaluated }。 */
export function oracleHit(ds, p) {
  // 叠放顺序只依赖数据集，缓存一次，避免每个探针点重复排序。
  if (!ds.__orderedZones) {
    ds.__orderedZones = [...ds.zones].sort((a, b) => {
      if (a.column !== b.column) return a.column - b.column;
      return layerRank[a.layer] - layerRank[b.layer];
    });
  }
  const ordered = ds.__orderedZones;
  let evaluated = 0;
  for (const zone of ordered) {
    evaluated += 1; // 每个热区一次独立精确轮廓判定
    if (windingContains(p, zone.ring)) {
      return { zone, evaluated };
    }
  }
  return { zone: null, evaluated };
}

/**
 * 几何等价性校验：对上层热区，验证“带缺口凹单环”与
 * “完整外轮廓 且 不在缺口环内”两种描述在大量随机内点上完全一致。
 * 返回不一致点列表（空数组表示等价）。
 */
export function checkGapDecomposition(ds, samplePerZone = 240, rngFactory) {
  // 局部导入避免循环依赖问题（geometry 无依赖，这里直接用 winding 即可）
  const mismatches = [];
  for (const col of ds.columns) {
    const u = col.upper;
    const b = u.bounds;
    // 简单确定性随机：用栏号与采样序号构造，避免再引入 PRNG 依赖
    for (let k = 0; k < samplePerZone; k += 1) {
      const sx = Math.sin(col.index * 127.1 + k * 311.7) * 43758.5453;
      const sy = Math.sin(col.index * 269.5 + k * 74.7) * 24634.6345;
      const fx = sx - Math.floor(sx);
      const fy = sy - Math.floor(sy);
      const p = {
        x: b.minX + fx * (b.maxX - b.minX),
        y: b.minY + fy * (b.maxY - b.minY),
      };
      const viaConcave = windingContains(p, u.ring);
      const inOuter = windingContains(p, u.shape.outer);
      const inCutout = u.shape.cutouts.some((ring) => windingContains(p, ring));
      const viaDecomposition = inOuter && !inCutout;
      if (viaConcave !== viaDecomposition) {
        mismatches.push({ zoneId: u.id, k, p, viaConcave, viaDecomposition });
      }
    }
  }
  return mismatches;
}

/**
 * 朴素全量扫描基线：每个点对全部 N*2 个热区各做一次精确轮廓比较，
 * 不做任何空间过滤、也不提前退出（刻画题面中“精确轮廓比较”冗余的旧实现量级）。
 * 返回精确检查总次数。
 */
export function naiveFullScanCount(ds, pointCount) {
  return pointCount * ds.zones.length;
}
