// src/sampler.js
// 精确区域采样器：只复制选框真正需要的原生帧字节，重叠部分只复制一次。
//
// 设计要点（对应题面）：
// 1. 每个屏幕像素取“本帧”的原始 Y、U、V —— 所有读取都以传入 frame 为唯一来源，
//    函数内部不存在任何跨帧/全局状态。
// 2. 跨越色度块边界时，色度平面按 2x2 块边界（cx=floor(x/2)）正确归属，
//    不会把另一侧（相邻块/另一帧）的颜色带进来。
// 3. 多处选框相邻重叠时做区间并集去重，复制字节数即为真实 I/O 量。

/** 限制矩形到帧边界；完全落在帧外时返回 0 尺寸矩形。 */
export function clipRect(rect, frameW, frameH) {
  const x0 = Math.max(rect.x, 0);
  const y0 = Math.max(rect.y, 0);
  const x1 = Math.min(rect.x + rect.width - 1, frameW - 1);
  const y1 = Math.min(rect.y + rect.height - 1, frameH - 1);
  if (x1 < x0 || y1 < y0) return { x: 0, y: 0, width: 0, height: 0 };
  return { x: x0, y: y0, width: x1 - x0 + 1, height: y1 - y0 + 1 };
}

/** 合并同一行内的 [start,end) 区间，返回互不相交的并集区间。 */
function mergeIntervals(intervals) {
  if (intervals.length === 0) return [];
  const sorted = intervals.slice().sort((a, b) => a.start - b.start);
  const merged = [{ start: sorted[0].start, end: sorted[0].end }];
  for (let i = 1; i < sorted.length; i++) {
    const last = merged[merged.length - 1];
    const cur = sorted[i];
    if (cur.start <= last.end) {
      last.end = Math.max(last.end, cur.end); // 相邻（首尾相接）也合并
    } else {
      merged.push({ start: cur.start, end: cur.end });
    }
  }
  return merged;
}

/**
 * 计算一组轴对齐原生矩形在 NV12 帧上需要复制的“字节段”。
 *
 * Y 平面：每行收集 [x0, x1) 字节区间并合并；
 * UV 平面：先把矩形扩展到覆盖其涉及的完整 2x2 色度块
 *   （x 方向 floor/ceil 到偶数边界，y 方向映射到色度行），
 *   再按色度行收集交错字节区间 [2*cx0, 2*cx1) 并合并。
 *
 * @returns {{
 *   ySegments: Array<{offset:number,length:number,row:number}>,
 *   uvSegments: Array<{offset:number,length:number,chromaRow:number}>,
 *   yBytes:number, uvBytes:number, totalBytes:number
 * }}
 */
export function planSegments(rects, frameW, frameH) {
  const yByRow = new Map();   // row -> intervals
  const uvByRow = new Map();  // chromaRow -> intervals

  for (const rawRect of rects) {
    const r = clipRect(rawRect, frameW, frameH);
    if (r.width === 0 || r.height === 0) continue;

    const x0 = r.x;
    const x1 = r.x + r.width;       // exclusive
    const y0 = r.y;
    const y1 = r.y + r.height;      // exclusive

    // --- Y：逐行字节区间 ---
    for (let y = y0; y < y1; y++) {
      if (!yByRow.has(y)) yByRow.set(y, []);
      yByRow.get(y).push({ start: y * frameW + x0, end: y * frameW + x1 });
    }

    // --- UV：扩展到完整色度块，保证跨块边界取到正确归属 ---
    const cx0 = x0 >> 1;
    const cx1 = (x1 + 1) >> 1;           // ceil(x1/2)
    const cy0 = y0 >> 1;
    const cy1 = (y1 + 1) >> 1;           // ceil(y1/2)
    const uvBase = frameW * frameH;
    for (let cy = cy0; cy < cy1; cy++) {
      if (!uvByRow.has(cy)) uvByRow.set(cy, []);
      const rowStart = uvBase + cy * frameW;
      uvByRow.get(cy).push({ start: rowStart + cx0 * 2, end: rowStart + cx1 * 2 });
    }
  }

  const ySegments = [];
  let yBytes = 0;
  for (const [row, intervals] of yByRow) {
    for (const iv of mergeIntervals(intervals)) {
      ySegments.push({ offset: iv.start, length: iv.end - iv.start, row });
      yBytes += iv.end - iv.start;
    }
  }

  const uvSegments = [];
  let uvBytes = 0;
  for (const [chromaRow, intervals] of uvByRow) {
    for (const iv of mergeIntervals(intervals)) {
      uvSegments.push({ offset: iv.start, length: iv.end - iv.start, chromaRow });
      uvBytes += iv.end - iv.start;
    }
  }

  return {
    ySegments,
    uvSegments,
    yBytes,
    uvBytes,
    totalBytes: yBytes + uvBytes,
  };
}

/**
 * 按计划真正从原生帧复制字节（Uint8Array 切片的并集）。
 * 返回一个新的 Uint8Array，内容按段顺序拼接；段描述随附以便渲染器定位。
 * 这是从“原生帧复制的数据总量”的真实执行路径，planSegments 的统计与之一致。
 */
export function copyPlannedBytes(frame, plan) {
  const out = new Uint8Array(plan.totalBytes);
  let pos = 0;
  for (const seg of [...plan.ySegments, ...plan.uvSegments]) {
    out.set(frame.data.subarray(seg.offset, seg.offset + seg.length), pos);
    pos += seg.length;
  }
  return out;
}

/**
 * 便捷入口：一组原生矩形 -> 计划 + 实际复制结果 + 字节统计。
 */
export function sampleRegions(frame, rects) {
  const plan = planSegments(rects, frame.width, frame.height);
  const copied = copyPlannedBytes(frame, plan);
  return { plan, copied, totalBytes: plan.totalBytes };
}

/**
 * 旧实现：整片 slab 读取（待优化的基线）。
 *
 * 横屏取 42x28、竖屏取 28x42 的整块 NV12：
 *   42*28*1.5 = 1764 字节；28*42*1.5 = 1764 字节。
 * 即使标注只落在三个小选框内，旧代码也把整块 slab 全部读出，
 * 且 slab 边缘可能越过色度块边界，把另一侧颜色带到放大画面里。
 */
export function legacySlabRead(frame, rect, orientationPortrait) {
  const slabW = orientationPortrait ? 28 : 42;
  const slabH = orientationPortrait ? 42 : 28;
  const clipped = clipRect(
    { x: rect.x, y: rect.y, width: slabW, height: slabH },
    frame.width,
    frame.height,
  );
  // NV12 的色度平面要求偶数尺寸；旧整片读取在帧边缘也必须按 2x2 块对齐，
  // 否则 slab 尾部会读到不完整色度块。这里向下取整到偶数。
  const slab = {
    ...clipped,
    width: clipped.width - (clipped.width & 1),
    height: clipped.height - (clipped.height & 1),
  };
  // 旧代码按整块紧凑布局复制：Y 区 + UV 区，一次整片读取
  const yByteCount = slab.width * slab.height;
  const uvByteCount = slab.width * (slab.height / 2); // 交错 UV 每行 width 字节
  return {
    slab,
    bytes: yByteCount + uvByteCount,
    yByteCount,
    uvByteCount,
  };
}

/**
 * 返回某个原生矩形触及的色度块范围（用于诊断/可视化跨块边界）。
 */
export function chromaBlocksOfRect(rect) {
  const x0 = rect.x;
  const x1 = rect.x + rect.width;
  const y0 = rect.y;
  const y1 = rect.y + rect.height;
  return {
    cx0: x0 >> 1,
    cx1: (x1 + 1) >> 1,
    cy0: y0 >> 1,
    cy1: (y1 + 1) >> 1,
    crossesVerticalBlockBoundary: (x0 & 1) === 1 || (x1 & 1) === 1,
    crossesHorizontalBlockBoundary: (y0 & 1) === 1 || (y1 & 1) === 1,
  };
}
