// 测试探针点构造（全部为合成输入，坐标由真实生成的几何导出，不硬编码形状结论）。
//
// 每栏包含：
//  - 语义锚点：上层深部、下层深部、交叠实心区、缺口中心/天花板/开口等，
//    其中“缺口中心”必须由下层接走（题面核心语义）；
//  - 每条轮廓边的“边界中点 / 沿内法向 2.5px 的内点 / 沿外法向 2.5px 的外点”，
//    即题面要求的“边界内外的点”；缺口壁的外点恰好落入缺口，应穿透到下层；
// 全局：栏间沟槽、画布四角、栏顶/栏底空白 —— 悬停必须清空。
// 另有确定性随机点云用于与独立 oracle 大规模交叉核对，以及加压轮用于性能观测。

import { mulberry32, edgeInwardNormal, midpoint } from './geometry.js';
import { DESIGN, EDGE_PROBE_OFFSET as EDGE_OFFSET } from './datasets.js';

export function buildProbeRound(ds, options = {}) {
  const randomCount = options.randomCount ?? 2600; // 全画布均匀随机
  const bandCount = options.bandCount ?? 1600; // 栏带内随机（更可能命中形状）
  const curated = [];
  const points = [];

  const push = (pt) => {
    points.push(pt);
    return pt;
  };
  const addCurated = (pt) => {
    curated.push(pt);
    points.push(pt);
    return pt;
  };

  for (const col of ds.columns) {
    const c = col.column;
    const cid = String(c).padStart(2, '0');
    const u = col.upper;
    const l = col.lower;
    const g = u.gap;

    // ---- 语义锚点（带设计意图的硬期望，独立于 oracle）----
    addCurated({
      id: `c${cid}-anchor-upper-deep`,
      kind: 'semantic',
      column: c,
      expectLayer: 'upper',
      expectNo: u.no,
      p: { ...u.anchor },
      note: '上层多边形深部',
    });
    addCurated({
      id: `c${cid}-anchor-lower-deep`,
      kind: 'semantic',
      column: c,
      expectLayer: 'lower',
      expectNo: l.no,
      p: { ...l.anchor },
      note: '下层多边形深部',
    });

    // 交叠实心区：取由真实底唇段导出的锚点（缺口之外、上下交叠带内）
    addCurated({
      id: `c${cid}-anchor-overlap-solid`,
      kind: 'semantic',
      column: c,
      expectLayer: 'upper',
      expectNo: u.no,
      p: { ...u.overlapAnchor },
      note: '上下交叠但位于缺口之外的底唇实心区，叠放最上层命中',
    });

    // 缺口中心（梯形内部）：上层凹轮廓不包含此处 -> 必须交给下层
    addCurated({
      id: `c${cid}-anchor-gap-center`,
      kind: 'semantic-gap',
      column: c,
      expectLayer: 'lower',
      expectNo: l.no,
      p: { ...g.center },
      note: '顶层透明缺口内部，鼠标穿透到下层',
    });
    // 缺口开口正下方 2px（口外）：同样应命中下层
    addCurated({
      id: `c${cid}-anchor-gap-mouth-out`,
      kind: 'semantic-gap',
      column: c,
      expectLayer: 'lower',
      expectNo: l.no,
      p: { x: g.mouth.x, y: g.mouth.y + 2 },
      note: '缺口开口外侧',
    });
    // 缺口天花板上方 6px：仍属上层实体
    addCurated({
      id: `c${cid}-anchor-gap-ceiling-above`,
      kind: 'semantic',
      column: c,
      expectLayer: 'upper',
      expectNo: u.no,
      p: { x: g.ceiling.x, y: g.ceiling.y - 6 },
      note: '缺口天花板之上的上层实体',
    });
    // 缺口天花板边界点（恰好落在轮廓边上，按边界归属约定属于上层）
    addCurated({
      id: `c${cid}-anchor-gap-ceiling-edge`,
      kind: 'semantic',
      column: c,
      expectLayer: 'upper',
      expectNo: u.no,
      p: { x: g.ceiling.x, y: g.ceiling.y },
      note: '缺口顶边边界点（边界归最上层轮廓）',
    });

    // ---- 每条轮廓边：边界 / 内 / 外 三点 ----
    for (const zone of [u, l]) {
      zone.ring.forEach((a, ei) => {
        const b = zone.ring[(ei + 1) % zone.ring.length];
        const m = midpoint(a, b);
        const n = edgeInwardNormal(zone.ring, ei);
        const tag = `${zone.id}-e${ei}`;
        addCurated({
          id: `${tag}-on`,
          kind: 'edge-boundary',
          column: c,
          zoneId: zone.id,
          edgeIndex: ei,
          expectLayer: zone.layer, // 边界约定：本轮廓边归属该热区；若被更上层覆盖，以 oracle/叠放裁决
          p: m,
          note: `${zone.layerLabel} 第${ei}条边中点（在轮廓上）`,
        });
        addCurated({
          id: `${tag}-in`,
          kind: 'edge-inside',
          column: c,
          zoneId: zone.id,
          edgeIndex: ei,
          p: { x: m.x + n.nx * EDGE_OFFSET, y: m.y + n.ny * EDGE_OFFSET },
          note: `${zone.layerLabel} 第${ei}条边内侧 ${EDGE_OFFSET}px`,
        });
        addCurated({
          id: `${tag}-out`,
          kind: 'edge-outside',
          column: c,
          zoneId: zone.id,
          edgeIndex: ei,
          p: { x: m.x - n.nx * EDGE_OFFSET, y: m.y - n.ny * EDGE_OFFSET },
          note: `${zone.layerLabel} 第${ei}条边外侧 ${EDGE_OFFSET}px`,
        });
      });
    }

    // ---- 栏顶 / 栏底空白（纵向远离所有多边形）----
    addCurated({
      id: `c${cid}-blank-top`,
      kind: 'blank',
      column: c,
      expectLayer: null,
      expectNo: null,
      p: { x: col.cc, y: 40 },
      note: '栏顶部空白',
    });
    addCurated({
      id: `c${cid}-blank-bottom`,
      kind: 'blank',
      column: c,
      expectLayer: null,
      expectNo: null,
      p: { x: col.cc, y: DESIGN.H - 40 },
      note: '栏底部空白',
    });
  }

  // ---- 栏间沟槽空白（相邻栏槽位分界线上、两个高度各取一点）----
  for (let i = 0; i < ds.columns - 1; i += 1) {
    const boundaryX = DESIGN.marginX + (i + 1) * ds.layout.pitch;
    addCurated({
      id: `gutter-${i + 1}-upper-band`,
      kind: 'blank',
      column: i + 1,
      expectLayer: null,
      expectNo: null,
      p: { x: boundaryX, y: 220 },
      note: '相邻栏沟槽（上层高度带）',
    });
    addCurated({
      id: `gutter-${i + 1}-lower-band`,
      kind: 'blank',
      column: i + 1,
      expectLayer: null,
      expectNo: null,
      p: { x: boundaryX, y: 680 },
      note: '相邻栏沟槽（下层高度带）',
    });
  }

  // ---- 画布四角与外侧 ----
  const corners = [
    ['corner-tl', 0, 0],
    ['corner-tr', DESIGN.W, 0],
    ['corner-bl', 0, DESIGN.H],
    ['corner-br', DESIGN.W, DESIGN.H],
    ['outside-left-mid', -120, 450],
    ['outside-right-mid', DESIGN.W + 120, 450],
  ];
  for (const [id, x, y] of corners) {
    addCurated({ id, kind: 'blank', column: null, expectLayer: null, expectNo: null, p: { x, y }, note: '画布外/角点空白' });
  }

  // ---- 确定性随机点云 ----
  const rng = mulberry32(ds.seed ^ 0x5151_2026);
  for (let k = 0; k < randomCount; k += 1) {
    points.push({
      id: `rand-full-${k}`,
      kind: 'random-full',
      p: { x: rng() * DESIGN.W, y: rng() * DESIGN.H },
    });
  }
  for (let k = 0; k < bandCount; k += 1) {
    points.push({
      id: `rand-band-${k}`,
      kind: 'random-band',
      p: {
        x: DESIGN.marginX + rng() * (DESIGN.W - 2 * DESIGN.marginX),
        y: 100 + rng() * 720,
      },
    });
  }

  return { points, curated };
}

/** 加压随机轮（只用于性能/吞吐观测，不做 oracle 全量比对）。 */
export function buildStressPoints(ds, count = 12000) {
  const rng = mulberry32(ds.seed ^ 0x9a9a_7777);
  const out = [];
  for (let k = 0; k < count; k += 1) {
    // 70% 落在栏带内，30% 全画布，贴近真实悬停分布
    if (rng() < 0.7) {
      out.push({ x: DESIGN.marginX + rng() * (DESIGN.W - 2 * DESIGN.marginX), y: 100 + rng() * 720 });
    } else {
      out.push({ x: rng() * DESIGN.W, y: rng() * DESIGN.H });
    }
  }
  return out;
}
