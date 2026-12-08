/**
 * 批量像素取样器核心（与 DOM 无关，浏览器 / Node 共用）。
 *
 * 题面约束：
 *  - 画布 256×256；坐标为整数像素点；
 *  - 一批点击分布在至多 8 条互不相邻的短扫描带中，带内有重复点与相邻点；
 *  - 返回 RGBA 必须与画面逐点一致，并严格保持点击顺序；
 *  - 整批 getImageData 回读面积合计 <= 96 像素，回读调用 <= 8 次。
 *
 * 策略：
 *  1. 只对“去重后的不同坐标”做读取规划（重复点击不产生额外回读）；
 *  2. 按扫描行 y 分组，行内把连续相邻的 x 合并成最短游程（一条短带 = 一个 1 像素高游程）；
 *  3. 若相邻行上存在完全相同 x/宽度的游程，纵向合并为一个矩形（面积不变、调用更少）；
 *  4. 每个矩形只发起一次 reader.getImageData；
 *  5. 结果按“点击序号”回填，重复坐标复用同一块回读数据，顺序与输入坐标数组一致。
 */

export const CANVAS_SIZE = 256;

/** 题面给出的整批回读上限（调用次数 / 回读像素面积）。 */
export const DEFAULT_LIMITS = Object.freeze({ maxCalls: 8, maxArea: 96 });

/** 整数坐标 -> 一维键，避免字符串分配。 */
export function coordKey(x, y, size = CANVAS_SIZE) {
  return y * size + x;
}

function isInteger(n) {
  return typeof n === 'number' && Number.isInteger(n);
}

/**
 * 把一批点击坐标规划成最少（对本场景形状而言）的回读矩形。
 *
 * @param {Array<{x:number,y:number}>} coords 按点击顺序排列的坐标
 * @param {{size?:number}} [options]
 * @returns {{rects: Array<{x:number,y:number,w:number,h:number}>,
 *            location: Map<number,{rectIndex:number,dx:number,dy:number}>,
 *            size:number}}
 */
export function planReadRects(coords, options = {}) {
  const size = options.size || CANVAS_SIZE;
  if (!Array.isArray(coords)) {
    throw new TypeError('planReadRects: coords 必须是数组');
  }

  // y -> (x -> true)：先对坐标去重，规划只关心需要读哪些像素。
  const rows = new Map();
  coords.forEach((c, i) => {
    if (!c || !isInteger(c.x) || !isInteger(c.y)) {
      throw new RangeError(`坐标 #${i} 不是整数像素坐标: ${JSON.stringify(c)}`);
    }
    if (c.x < 0 || c.y < 0 || c.x >= size || c.y >= size) {
      throw new RangeError(
        `坐标 #${i} (${c.x}, ${c.y}) 超出 ${size}×${size} 画布范围`
      );
    }
    let row = rows.get(c.y);
    if (!row) {
      row = new Map();
      rows.set(c.y, row);
    }
    row.set(c.x, true);
  });

  // 第一阶段：逐行把连续相邻 x 合并成水平游程（h=1）。
  const rowRuns = [];
  const sortedY = [...rows.keys()].sort((a, b) => a - b);
  for (const y of sortedY) {
    const xs = [...rows.get(y).keys()].sort((a, b) => a - b);
    let start = xs[0];
    let prev = xs[0];
    const flush = (end) => {
      rowRuns.push({ x: start, y, w: end - start + 1, h: 1 });
    };
    for (let k = 1; k <= xs.length; k += 1) {
      const cur = xs[k];
      if (k < xs.length && cur === prev + 1) {
        prev = cur;
        continue;
      }
      flush(prev);
      if (k < xs.length) {
        start = cur;
        prev = cur;
      }
    }
  }

  // 第二阶段：相邻扫描行上 x 与宽度完全相同的游程纵向合并。
  const rects = [];
  const spanToRect = new Map(); // `${x}#${w}` -> 当前可继续纵向扩展的矩形
  for (const run of rowRuns) {
    const spanKey = `${run.x}#${run.w}`;
    const candidate = spanToRect.get(spanKey);
    if (candidate && candidate.y + candidate.h === run.y) {
      candidate.h += 1;
    } else {
      const rect = { x: run.x, y: run.y, w: run.w, h: run.h };
      rects.push(rect);
      spanToRect.set(spanKey, rect);
    }
  }

  // 每个被矩形覆盖的像素 -> 它在哪个矩形、矩形内偏移多少。
  const location = new Map();
  rects.forEach((rect, rectIndex) => {
    for (let dy = 0; dy < rect.h; dy += 1) {
      for (let dx = 0; dx < rect.w; dx += 1) {
        location.set(coordKey(rect.x + dx, rect.y + dy, size), {
          rectIndex,
          dx,
          dy,
        });
      }
    }
  });

  return { rects, location, size };
}

/**
 * 执行一批采样：按规划的矩形逐个回读，再按原始点击顺序回填 RGBA。
 *
 * @param {Array<{x:number,y:number}>} coords 点击顺序
 * @param {{getImageData:(x:number,y:number,w:number,h:number)=>{data:Uint8ClampedArray}}} reader
 *        像素读取器（浏览器中可直接包 CanvasRenderingContext2D；测试中用内存缓冲）
 * @param {{size?:number}} [options]
 * @returns {{results:Array<{index:number,x:number,y:number,r:number,g:number,b:number,a:number}>,
 *            rects:Array<{x:number,y:number,w:number,h:number}>,
 *            calls:number, area:number}}
 */
export function sampleColors(coords, reader, options = {}) {
  if (!reader || typeof reader.getImageData !== 'function') {
    throw new TypeError('sampleColors: reader 必须提供 getImageData(x,y,w,h)');
  }
  const plan = planReadRects(coords, options);

  const images = plan.rects.map((rect) =>
    reader.getImageData(rect.x, rect.y, rect.w, rect.h)
  );

  const results = new Array(coords.length);
  for (let i = 0; i < coords.length; i += 1) {
    const c = coords[i];
    const loc = plan.location.get(coordKey(c.x, c.y, plan.size));
    if (!loc) {
      throw new Error(`内部错误：坐标 (${c.x},${c.y}) 未被任何回读矩形覆盖`);
    }
    const rect = plan.rects[loc.rectIndex];
    const data = images[loc.rectIndex].data;
    const p = (loc.dy * rect.w + loc.dx) * 4;
    results[i] = {
      index: i,
      x: c.x,
      y: c.y,
      r: data[p],
      g: data[p + 1],
      b: data[p + 2],
      a: data[p + 3],
    };
  }

  const area = plan.rects.reduce((sum, r) => sum + r.w * r.h, 0);
  return { results, rects: plan.rects, calls: plan.rects.length, area };
}

/**
 * 给任意 reader 包一层计数：只统计经过该包装器的回读调用与面积。
 * 用于把“取样器自身的回读成本”与测试/核验用的独立读取区分开。
 */
export function createCountingReader(inner) {
  const calls = [];
  return {
    calls,
    get callCount() {
      return calls.length;
    },
    get area() {
      return calls.reduce((sum, c) => sum + c.area, 0);
    },
    getImageData(x, y, w, h) {
      calls.push({ x, y, w, h, area: w * h });
      return inner.getImageData(x, y, w, h);
    },
  };
}

/** 对照题面上限检查一批回读指标。 */
export function checkBudget(metrics, limits = DEFAULT_LIMITS) {
  const calls = typeof metrics.calls === 'number' ? metrics.calls : metrics.callCount;
  const area = metrics.area;
  const withinCalls = calls <= limits.maxCalls;
  const withinArea = area <= limits.maxArea;
  return {
    limits,
    calls,
    area,
    withinCalls,
    withinArea,
    ok: withinCalls && withinArea,
  };
}

/**
 * 把点击坐标划分成“扫描带”（同一扫描行上的连续相邻 x 游程），
 * 并记录每条带包含哪些点击序号，用于界面展示与结构断言。
 */
export function groupClickBands(coords) {
  const indicesByY = new Map();
  coords.forEach((c, i) => {
    if (!indicesByY.has(c.y)) indicesByY.set(c.y, []);
    indicesByY.get(c.y).push(i);
  });

  const bands = [];
  const sortedY = [...indicesByY.keys()].sort((a, b) => a - b);
  for (const y of sortedY) {
    const clickIndices = indicesByY.get(y);
    const distinctX = [...new Set(clickIndices.map((i) => coords[i].x))].sort(
      (a, b) => a - b
    );
    // 行内按相邻关系切游程。
    const runs = [];
    let runStart = 0;
    for (let k = 1; k <= distinctX.length; k += 1) {
      if (k < distinctX.length && distinctX[k] === distinctX[k - 1] + 1) continue;
      runs.push([distinctX[runStart], distinctX[k - 1]]);
      runStart = k;
    }
    for (const [xStart, xEnd] of runs) {
      const clicks = clickIndices
        .filter((i) => coords[i].x >= xStart && coords[i].x <= xEnd)
        .sort((a, b) => a - b);
      bands.push({
        y,
        xStart,
        xEnd,
        width: xEnd - xStart + 1,
        clicks,
        distinctCount: new Set(clicks.map((i) => coords[i].x)).size,
        hasDuplicate: clicks.length > new Set(clicks.map((i) => coords[i].x)).size,
        hasAdjacent: (() => {
          const xs = [...new Set(clicks.map((i) => coords[i].x))].sort(
            (a, b) => a - b
          );
          for (let k = 1; k < xs.length; k += 1) {
            if (xs[k] === xs[k - 1] + 1) return true;
          }
          return false;
        })(),
      });
    }
  }
  return bands;
}

/** 每个点击序号 -> 所属扫描带编号（与 groupClickBands 的顺序一致）。 */
export function bandIndexByClick(coords) {
  const bands = groupClickBands(coords);
  const bandOf = new Array(coords.length).fill(-1);
  bands.forEach((band, bi) => {
    band.clicks.forEach((ci) => {
      bandOf[ci] = bi;
    });
  });
  return bandOf;
}

/* ---------------- 对照基线（仅用于演示/测试成本对比，不是本题方案） ---------------- */

/** 题面叙事中的反例：整幅 256×256 画布一次性回读（65536 像素）。 */
export function sampleWholeCanvas(coords, reader, size = CANVAS_SIZE) {
  const rect = { x: 0, y: 0, w: size, h: size };
  const data = reader.getImageData(rect.x, rect.y, rect.w, rect.h).data;
  const results = coords.map((c, i) => {
    const p = (c.y * size + c.x) * 4;
    return {
      index: i,
      x: c.x,
      y: c.y,
      r: data[p],
      g: data[p + 1],
      b: data[p + 2],
      a: data[p + 3],
    };
  });
  return { results, rects: [rect], calls: 1, area: size * size };
}

/** 朴素逐点读取：每个坐标一次 1×1 getImageData。 */
export function samplePerClick(coords, reader) {
  const results = new Array(coords.length);
  const rects = new Array(coords.length);
  for (let i = 0; i < coords.length; i += 1) {
    const c = coords[i];
    const rect = { x: c.x, y: c.y, w: 1, h: 1 };
    rects[i] = rect;
    const d = reader.getImageData(rect.x, rect.y, 1, 1).data;
    results[i] = {
      index: i,
      x: c.x,
      y: c.y,
      r: d[0],
      g: d[1],
      b: d[2],
      a: d[3],
    };
  }
  return { results, rects, calls: coords.length, area: coords.length };
}

/** 比较两批 RGBA 结果是否逐点一致（忽略 index 字段，按数组位置比较）。 */
export function resultsEqual(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    const x = a[i];
    const y = b[i];
    if (x.r !== y.r || x.g !== y.g || x.b !== y.b || x.a !== y.a) return false;
  }
  return true;
}
