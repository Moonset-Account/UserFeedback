// 优化后的命中引擎：
//   1) 栏槽位 O(1) 路由：画布由 N 个等宽栏组成，栏间有空白沟槽，
//      任意点只可能属于一个栏，候选热区至多为本栏上、下两个；
//   2) 包围盒粗筛（不计入“精确轮廓检查”）；
//   3) 仅对通过粗筛的热区调用一次精确轮廓 PIP，计数器 exactChecks +1；
//   4) 严格按叠放顺序（上层在前）求值，首个命中即返回 ——
//      上层凹轮廓已把透明缺口做成轮廓的一部分，缺口处上层精确判定为不命中，
//      于是自然落到下层，实现“缺口把鼠标交给下层”。
//
// 结构性上，每个点最多触发 2 次精确轮廓检查（每栏仅 2 个热区），
// 因此整轮平均必然 <= 2 次/点；计数器由测试与界面共同核验。

import { boundsContains, pointInRing } from './geometry.js';
import { columnIndexAtX } from './datasets.js';

export class HitEngine {
  /**
   * @param {object} ds buildDataset 的结果
   */
  constructor(ds) {
    this.ds = ds;
    // 每栏候选按叠放顺序保存：[上层（最顶）, 下层]
    this.byColumn = ds.columns.map((col) => [col.upper, col.lower]);
    this.resetCounters();
  }

  resetCounters() {
    /** 精确轮廓命中检查总次数（每次 zone 级 PIP 调用计 1）。 */
    this.exactChecks = 0;
    /** 包围盒粗筛次数（每个候选一次）。 */
    this.bboxChecks = 0;
    /** 被包围盒直接拒绝的次数（避免昂贵轮廓计算）。 */
    this.bboxRejects = 0;
    /** 已处理点数。 */
    this.pointCount = 0;
    /** 每个点实际发生的精确检查次数，便于核验峰值与求和一致性。 */
    this.perPointExact = [];
  }

  /**
   * 命中查询。
   * @returns {{zone: object|null, exactChecks: number, candidates: number, bboxPassed: number}}
   */
  hitTest(p) {
    this.pointCount += 1;
    const colIdx = columnIndexAtX(this.ds, p.x);
    let candidates = 0;
    let bboxPassed = 0;
    let exactThisPoint = 0;
    let hitZone = null;

    if (colIdx >= 0) {
      const zones = this.byColumn[colIdx];
      candidates = zones.length;
      for (const zone of zones) {
        this.bboxChecks += 1;
        if (!boundsContains(zone.bounds, p)) {
          this.bboxRejects += 1;
          continue;
        }
        bboxPassed += 1;
        // —— 唯一的“精确轮廓命中检查”计数点 ——
        this.exactChecks += 1;
        exactThisPoint += 1;
        if (pointInRing(p, zone.ring)) {
          hitZone = zone;
          break; // 叠放顺序最前者命中，无需再查下层
        }
      }
    }

    this.perPointExact.push(exactThisPoint);
    return { zone: hitZone, exactChecks: exactThisPoint, candidates, bboxPassed };
  }

  /** 跑完整轮点集并汇总计数（计数器在本引擎实例上累计）。 */
  runRound(points) {
    for (const pt of points) {
      const p = pt.p ?? pt;
      this.hitTest(p);
    }
    return {
      points: points.length,
      exactChecks: this.exactChecks,
      avgPerPoint: this.exactChecks / points.length,
      maxPerPoint: this.perPointExact.length ? Math.max(...this.perPointExact) : 0,
    };
  }
}
