// 安全取景模块（safe framing planner）
//
// 题面模型（本模块采用的精确定义，README 有完整说明）：
// - 桌面为整数格点上的矩形 [0, desktopW) × [0, desktopH)。
// - 所有矩形统一用半开整数矩形 { x, y, w, h }，边界相接（共享边）不算重叠。
// - 直播输出窗口大小固定为 winW × winH（题面“可选窗口尺寸”）。
// - 每帧在桌面上选取一个整数矩形视口 v，必须：
//     1) 完整包含该帧焦点框 focus；
//     2) 完全位于桌面内；
//     3) 与该帧全部禁区互不重叠（允许贴边）。
// - 倍率 mag(v) = min(winW / v.w, winH / v.h)，用分数精确比较。
// - 相邻两帧 i-1、i 的视口平移上限为 maxPan 个整数像素（x、y 各自独立
//   按绝对差判断，即每轴 |dx| <= maxPan、|dy| <= maxPan）。
// - 当且仅当相邻两帧视口矩形不相等（位置移动或尺寸/倍率切换，任一发生）
//   时插入一个过渡帧；视口完全不变时包围框就是其自身，无需额外节点。
//   过渡帧显示前后两个视口的包围矩形 bbox(v_{i-1}, v_i)。包围框天然包含
//   两个焦点；其禁区取两帧禁区的并集；它同样必须完全位于桌面内、与禁区
//   不相交；因为 bbox 与两个视口同左上/右下边缘，过渡帧上的平移量正好
//   等于两原帧视口的位移，故同一 maxPan 约束同时覆盖原帧与过渡帧。
// - 优化顺序：先最大化“整段时间（含过渡帧）观众看到的最小倍率”，
//   再在所有达到该最小倍率的轨迹中最小化总移动距离（视口左上点的
//   逐段曼哈顿距离之和；过渡段两段之和等于两端点的曼哈顿距离）。
// - 不存在任何合法轨迹时，报告最早无法延续到的帧编号（1 基）：
//   某帧本身无任何合法视口则报该帧；否则报第一段无法连通的目标帧。

const isInt = (n) => Number.isInteger(n);

function validateRect(r, name) {
  if (!r || typeof r !== 'object') {
    throw new TypeError(`${name} 必须是矩形对象 { x, y, w, h }`);
  }
  const { x, y, w, h } = r;
  if (![x, y, w, h].every(isInt) || w <= 0 || h <= 0) {
    throw new TypeError(`${name} 的坐标必须为整数且 w、h 为正整数`);
  }
  return { x, y, w, h };
}

// 半开矩形：b 与 a 内部相交（贴边不算）。
export function rectsOverlap(a, b) {
  return (
    a.x < b.x + b.w &&
    b.x < a.x + a.w &&
    a.y < b.y + b.h &&
    b.y < a.y + a.h
  );
}

// a 是否完整包含 b（边界重合允许）。
export function rectContains(a, b) {
  return (
    b.x >= a.x &&
    b.y >= a.y &&
    b.x + b.w <= a.x + a.w &&
    b.y + b.h <= a.y + a.h
  );
}

// 两个矩形的包围矩形。
export function boundingRect(a, b) {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  const r = Math.max(a.x + a.w, b.x + b.w);
  const bottom = Math.max(a.y + a.h, b.y + b.h);
  return { x, y, w: r - x, h: bottom - y };
}

export function rectsEqual(a, b) {
  return a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;
}

// 倍率分数 mag = min(winW/w, winH/h)，约分后返回 { num, den }。
export function magnificationFraction(v, winW, winH) {
  const sxNum = winW;
  const sxDen = v.w;
  const syNum = winH;
  const syDen = v.h;
  // 比较 winW/w 与 winH/h： winW*h vs winH*w
  const lhs = winW * v.h;
  const rhs = winH * v.w;
  const num = lhs <= rhs ? sxNum : syNum;
  const den = lhs <= rhs ? sxDen : syDen;
  return reduceFraction(num, den);
}

export function reduceFraction(num, den) {
  const g = gcd(num, den);
  return { num: num / g, den: den / g };
}

export function gcd(a, b) {
  a = Math.abs(a);
  b = Math.abs(b);
  while (b) {
    [a, b] = [b, a % b];
  }
  return a || 1;
}

// 分数比较：返回 -1 / 0 / 1。
export function compareFraction(a, b) {
  const lhs = a.num * b.den;
  const rhs = b.num * a.den;
  return lhs < rhs ? -1 : lhs > rhs ? 1 : 0;
}

// 枚举某帧在给定尺寸区间下的全部合法视口。
// 返回数组，按 (w, h, x, y) 字典序，保证跨运行确定。
// minW/minH 默认为焦点尺寸；钉死 viewportSize 时传入钉死值以排除更小视口。
export function enumerateLegalViewports(
  frame,
  maxW,
  maxH,
  desktop,
  minW = frame.focus.w,
  minH = frame.focus.h,
) {
  const { focus, forbidden = [] } = frame;
  const out = [];
  for (let w = minW; w <= maxW; w++) {
    for (let h = minH; h <= maxH; h++) {
      // 左上点范围：包含焦点 + 留在桌面内
      const xMin = Math.max(0, focus.x + focus.w - w);
      const xMax = Math.min(desktop.w - w, focus.x);
      const yMin = Math.max(0, focus.y + focus.h - h);
      const yMax = Math.min(desktop.h - h, focus.y);
      if (xMin > xMax || yMin > yMax) continue;
      for (let x = xMin; x <= xMax; x++) {
        for (let y = yMin; y <= yMax; y++) {
          const v = { x, y, w, h };
          let ok = true;
          for (const fz of forbidden) {
            if (rectsOverlap(v, fz)) {
              ok = false;
              break;
            }
          }
          if (ok) out.push(v);
        }
      }
    }
  }
  return out;
}

// 相邻帧两个视口是否可延续：平移限制 + 过渡包围框（若需要）合法。
// transitionForbidden: 两帧禁区并集；needTransition: 视口是否发生变化。
// minLevel: 整段最小倍率下限；过渡包围框的倍率同样不得低于它。
export function viewportsCompatible(
  prev,
  cur,
  maxPan,
  needTransition,
  transitionForbidden,
  desktop,
  winW,
  winH,
  minLevel,
) {
  if (
    Math.abs(cur.x - prev.x) > maxPan ||
    Math.abs(cur.y - prev.y) > maxPan
  ) {
    return false;
  }
  if (!needTransition) return true;
  const bbox = boundingRect(prev, cur);
  if (!rectContains(desktop, bbox)) return false;
  for (const fz of transitionForbidden) {
    if (rectsOverlap(bbox, fz)) return false;
  }
  if (
    compareFraction(
      magnificationFraction(bbox, winW, winH),
      minLevel,
    ) < 0
  ) {
    return false;
  }
  return true;
}

function dedupeRects(rects) {
  const seen = new Set();
  const out = [];
  for (const r of rects) {
    const key = `${r.x},${r.y},${r.w},${r.h}`;
    if (!seen.has(key)) {
      seen.add(key);
      out.push(r);
    }
  }
  return out;
}

// 可达性 / 最短路 DP。
// perFrame[i]：该帧合法视口枚举（已按确定顺序排列）。
// 距离按曼哈顿位移累计；同距取更小的上一帧视口下标，保证确定性。
// 返回：
//   可行时 { reachable:true, endIndex, prev, costTable }
//   不可行时 { reachable:false, earliestBlocked }（最早断链的目标帧下标）
//   prev[i][j]：到达第 i 帧第 j 个视口时上一帧视口的下标（第 0 行为 -1）。
//   costTable[i][j]：到达该状态的最小累计曼哈顿距离。
function runDP(perFrame, ctx, minLevel) {
  const n = perFrame.length;
  const { maxPan, winW, winH, desktop, transitionForbidden } = ctx;
  const prev = [new Array(perFrame[0].length).fill(-1)];
  const costTable = [new Array(perFrame[0].length).fill(0)];

  for (let i = 1; i < n; i++) {
    const curList = perFrame[i];
    const prevList = perFrame[i - 1];
    const prevRow = new Array(curList.length).fill(-1);
    const costRow = new Array(curList.length).fill(Infinity);

    for (let j = 0; j < curList.length; j++) {
      const cur = curList[j];
      let bestCost = Infinity;
      let bestK = -1;
      for (let k = 0; k < prevList.length; k++) {
        const p = prevList[k];
        const needTransition = !rectsEqual(p, cur);
        if (
          !viewportsCompatible(
            p,
            cur,
            maxPan,
            needTransition,
            transitionForbidden[i - 1],
            desktop,
            winW,
            winH,
            minLevel,
          )
        ) {
          continue;
        }
        const step = Math.abs(cur.x - p.x) + Math.abs(cur.y - p.y);
        const cost = costTable[i - 1][k] + step;
        if (cost < bestCost || (cost === bestCost && k < bestK)) {
          bestCost = cost;
          bestK = k;
        }
      }
      if (bestK >= 0) {
        prevRow[j] = bestK;
        costRow[j] = bestCost;
      }
    }

    if (prevRow.every((v) => v < 0)) {
      return { reachable: false, earliestBlocked: i };
    }
    prev.push(prevRow);
    costTable.push(costRow);
  }

  // 选终点：累计距离最小，并列取视口枚举中更小的下标。
  const last = n - 1;
  let endIndex = -1;
  let bestCost = Infinity;
  for (let j = 0; j < perFrame[last].length; j++) {
    const c = costTable[last][j];
    if (c < bestCost || (c === bestCost && j < endIndex)) {
      bestCost = c;
      endIndex = j;
    }
  }
  return { reachable: true, endIndex, prev, costTable };
}

// 某帧允许出现的全部视口尺寸（钉死时只有钉死尺寸）。
function allowedSizes(frame, maxW, maxH) {
  const pinned = frame.viewportSize;
  const wMax = pinned ? pinned.w : maxW;
  const hMax = pinned ? pinned.h : maxH;
  const wMin = pinned ? pinned.w : frame.focus.w;
  const hMin = pinned ? pinned.h : frame.focus.h;
  const out = [];
  for (let w = wMin; w <= wMax; w++) {
    for (let h = hMin; h <= hMax; h++) out.push({ w, h });
  }
  return out;
}

// 收集候选最小倍率，去重后按倍率从大到小排序。来源有两类：
//   1) 每个原帧允许的视口尺寸；
//   2) 相邻两帧视口两两组合得到的过渡包围框尺寸——整段最小倍率可能由
//      过渡框（而非任何原帧）决定，必须一并纳入，否则二分可能漏掉可行 level。
function buildMagnitudeLevels(
  frames,
  winW,
  winH,
  maxW,
  maxH,
  maxPan,
) {
  const levels = new Map(); // key -> fraction
  const addSize = ({ w, h }) => {
    const f = magnificationFraction({ w, h }, winW, winH);
    const key = `${f.num}/${f.den}`;
    if (!levels.has(key)) levels.set(key, f);
  };

  const sizesPerFrame = frames.map((frame) =>
    allowedSizes(frame, maxW, maxH),
  );
  for (const sizes of sizesPerFrame) sizes.forEach(addSize);

  for (let i = 1; i < frames.length; i++) {
    for (const a of sizesPerFrame[i - 1]) {
      for (const b of sizesPerFrame[i]) {
        // 给定两视口尺寸与每轴最大位移 maxPan，包围框宽（高同理）的
        // 精确取值集合为四个角组合：
        //   最小 = max(w1, w2)（左上点重合时）
        //   最大 = max(w1, w2) + maxPan
        // 中间两种 = w1 + maxPan、w2 + maxPan（仅平移一个方向时）。
        const span = (u, v) => {
          const s = new Set([
            Math.max(u, v),
            Math.max(u, v) + maxPan,
            u + maxPan,
            v + maxPan,
          ]);
          return [...s];
        };
        for (const bw of span(a.w, b.w)) {
          for (const bh of span(a.h, b.h)) addSize({ w: bw, h: bh });
        }
      }
    }
  }
  return [...levels.values()].sort(compareFraction).reverse();
}

// 在“整段最小倍率至少为 level”的上限下枚举各帧视口并做可达性 DP。
function evaluateLevel(level, frames, ctx) {
  const { winW, winH, desktop, memo } = ctx;
  const key = `${level.num}/${level.den}`;
  if (memo.has(key)) return memo.get(key);

  // mag = min(winW/w, winH/h) >= level
  //   winW/w >= level  => w <= floor(winW * den / num)
  //   winH/h >= level  => h <= floor(winH * den / num)
  const capW = Math.min(
    ctx.globalMaxW,
    Math.floor((winW * level.den) / level.num),
  );
  const capH = Math.min(
    ctx.globalMaxH,
    Math.floor((winH * level.den) / level.num),
  );

  const perFrame = frames.map((frame) => {
    const pinned = frame.viewportSize;
    if (pinned) {
      // 钉死尺寸必须整体满足该倍率上限，否则该帧在此 level 下无合法视口。
      if (pinned.w > capW || pinned.h > capH) return [];
      return enumerateLegalViewports(
        frame,
        pinned.w,
        pinned.h,
        desktop,
        pinned.w,
        pinned.h,
      );
    }
    return enumerateLegalViewports(frame, capW, capH, desktop);
  });

  let result;
  if (perFrame.some((list) => list.length === 0)) {
    const idx = perFrame.findIndex((list) => list.length === 0);
    result = { feasible: false, earliestBlocked: idx, perFrame, capW, capH };
  } else {
    const dp = runDP(perFrame, ctx, level);
    result = dp.reachable
      ? {
          feasible: true,
          perFrame,
          capW,
          capH,
          endIndex: dp.endIndex,
          prev: dp.prev,
          costTable: dp.costTable,
        }
      : {
          feasible: false,
          earliestBlocked: dp.earliestBlocked,
          perFrame,
          capW,
          capH,
        };
  }
  memo.set(key, result);
  return result;
}

function backtrack(result) {
  const { perFrame, prev, endIndex } = result;
  const n = perFrame.length;
  const picked = new Array(n);
  let j = endIndex;
  for (let i = n - 1; i >= 0; i--) {
    picked[i] = perFrame[i][j];
    j = i === 0 ? -1 : prev[i][j];
  }
  return picked;
}

function buildTrajectory(picked, ctx) {
  const { winW, winH, transitionForbidden, desktop, maxPan } = ctx;
  const trajectory = [];
  let totalMovement = 0;
  let minMag = null;
  const frameMag = [];

  for (let i = 0; i < picked.length; i++) {
    const v = picked[i];
    const mag = magnificationFraction(v, winW, winH);
    frameMag.push(mag);
    if (minMag === null || compareFraction(mag, minMag) < 0) minMag = mag;
  }

  for (let i = 0; i < picked.length; i++) {
    const v = picked[i];
    trajectory.push({
      kind: 'frame',
      frameIndex: i,
      viewport: { ...v },
      magnification: { ...frameMag[i] },
    });
    if (i === 0) continue;

    const prevV = picked[i - 1];
    const step = Math.abs(v.x - prevV.x) + Math.abs(v.y - prevV.y);
    totalMovement += step;

    if (!rectsEqual(prevV, v)) {
      const bbox = boundingRect(prevV, v);
      const tMag = magnificationFraction(bbox, winW, winH);
      if (compareFraction(tMag, minMag) < 0) minMag = tMag;
      // 构造期断言：过渡帧必须合法（evaluateLevel 已保证）。
      if (!rectContains(desktop, bbox)) {
        throw new Error(`内部错误：帧 ${i} 的过渡包围框超出桌面`);
      }
      for (const fz of transitionForbidden[i - 1]) {
        if (rectsOverlap(bbox, fz)) {
          throw new Error(`内部错误：帧 ${i} 的过渡包围框露出禁区`);
        }
      }
      if (
        Math.abs(v.x - prevV.x) > maxPan ||
        Math.abs(v.y - prevV.y) > maxPan
      ) {
        throw new Error(`内部错误：帧 ${i} 的平移超出 maxPan`);
      }
      trajectory.push({
        kind: 'transition',
        betweenFrames: [i - 1, i],
        viewport: { ...bbox },
        magnification: { ...tMag },
      });
    }
  }

  return { trajectory, totalMovement, minMagnification: minMag };
}

/**
 * 规划安全取景轨迹。
 *
 * @param {object} input
 * @param {{w:number,h:number}} input.desktop          桌面尺寸（正整数）
 * @param {Array<{focus:{x,y,w,h}, forbidden?:Array<{x,y,w,h}>, viewportSize?:{w,h}}>} input.frames
 *        每帧：必须看清的焦点框、严禁出镜区域（可空）、可选视口尺寸钉死
 * @param {{w:number,h:number}} [input.windowSize]     可选输出窗口尺寸，默认 100×100
 * @param {number} [input.maxPan=0]                    每帧每轴可平移的最大整数像素
 * @returns {{ok:true, trajectory, frames, totalMovement, minimumMagnification,
 *            achievedMinimumMagnification, windowSize, maxPan} |
 *          {ok:false, reason, earliestBlockedFrame, blockedZeroIndexed, windowSize, maxPan}}
 */
export function planSafeFraming(input) {
  if (!input || typeof input !== 'object') {
    throw new TypeError('input 必须是对象');
  }
  const desktop = validateRect(
    { x: 0, y: 0, w: input.desktop?.w, h: input.desktop?.h },
    'desktop',
  );
  const { frames } = input;
  if (!Array.isArray(frames) || frames.length === 0) {
    throw new TypeError('frames 必须是非空数组');
  }
  const winW = input.windowSize?.w ?? 100;
  const winH = input.windowSize?.h ?? 100;
  if (!isInt(winW) || !isInt(winH) || winW <= 0 || winH <= 0) {
    throw new TypeError('windowSize 的 w、h 必须为正整数');
  }
  const maxPan = input.maxPan ?? 0;
  if (!isInt(maxPan) || maxPan < 0) {
    throw new TypeError('maxPan 必须为非负整数');
  }

  const normFrames = frames.map((frame, i) => {
    if (!frame || typeof frame !== 'object') {
      throw new TypeError(`frames[${i}] 必须是对象`);
    }
    const focus = validateRect(frame.focus, `frames[${i}].focus`);
    if (!rectContains(desktop, focus)) {
      throw new RangeError(`frames[${i}].focus 超出桌面范围`);
    }
    const forbidden = (frame.forbidden ?? []).map((fz, j) => {
      const r = validateRect(fz, `frames[${i}].forbidden[${j}]`);
      if (!rectContains(desktop, r)) {
        throw new RangeError(`frames[${i}].forbidden[${j}] 超出桌面范围`);
      }
      if (rectsOverlap(focus, fz)) {
        throw new RangeError(
          `frames[${i}].forbidden[${j}] 与焦点框重叠，该帧不存在合法视口`,
        );
      }
      return r;
    });
    let viewportSize = null;
    if (frame.viewportSize) {
      const { w, h } = frame.viewportSize;
      if (!isInt(w) || !isInt(h) || w <= 0 || h <= 0) {
        throw new TypeError(
          `frames[${i}].viewportSize 的 w、h 必须为正整数`,
        );
      }
      if (w < focus.w || h < focus.h) {
        throw new RangeError(
          `frames[${i}].viewportSize 小于焦点框，无法包含焦点`,
        );
      }
      if (w > desktop.w || h > desktop.h) {
        throw new RangeError(`frames[${i}].viewportSize 大于桌面`);
      }
      viewportSize = { w, h };
    }
    return { focus, forbidden, viewportSize };
  });

  // 过渡帧禁区：相邻两帧禁区的并集（去重）。
  const transitionForbidden = normFrames.slice(1).map((frame, i) =>
    dedupeRects([...normFrames[i].forbidden, ...frame.forbidden]),
  );

  const ctx = {
    desktop,
    maxPan,
    winW,
    winH,
    transitionForbidden,
    globalMaxW: desktop.w,
    globalMaxH: desktop.h,
    memo: new Map(),
  };

  const levels = buildMagnitudeLevels(
    normFrames,
    winW,
    winH,
    desktop.w,
    desktop.h,
    maxPan,
  );

  // 第一目标：二分求最大的“整段最小倍率”L*。
  // 单调性：倍率上限放松（视口允许更大）只会扩大每帧合法集合。
  let lo = 0;
  let hi = levels.length - 1;
  let bestLevel = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const res = evaluateLevel(levels[mid], normFrames, ctx);
    if (res.feasible) {
      bestLevel = levels[mid];
      hi = mid - 1; // 尝试更高倍率
    } else {
      lo = mid + 1;
    }
  }

  if (!bestLevel) {
    // 最宽松上限（整桌面）仍不可行：定位最早无法延续到的帧。
    const loosest = evaluateLevel(levels[levels.length - 1], normFrames, ctx);
    const blocked = loosest.earliestBlocked;
    const reason =
      normFrames[blocked] &&
      enumerateLegalViewports(
        normFrames[blocked],
        desktop.w,
        desktop.h,
        desktop,
      ).length === 0
        ? 'frame_has_no_legal_viewport'
        : 'no_continuous_path';
    return {
      ok: false,
      reason,
      earliestBlockedFrame: blocked + 1,
      blockedZeroIndexed: blocked,
      windowSize: { w: winW, h: winH },
      maxPan,
    };
  }

  // 第二目标：在全部满足 mag >= L* 的视口构成的同一张图上做一次全局
  // 最短路径 DP。允许选用“实际倍率高于 L*、尺寸更大”的视口，只要不跌破
  // 整段最小值——这样才能找到真正的全局最小总移动距离。
  const finalRes = evaluateLevel(bestLevel, normFrames, ctx);
  const picked = backtrack(finalRes);
  const { trajectory, totalMovement, minMagnification } = buildTrajectory(
    picked,
    ctx,
  );

  return {
    ok: true,
    trajectory,
    frames: picked.map((v) => ({ ...v })),
    totalMovement,
    minimumMagnification: { ...minMagnification },
    achievedMinimumMagnification: { ...bestLevel },
    windowSize: { w: winW, h: winH },
    maxPan,
  };
}
