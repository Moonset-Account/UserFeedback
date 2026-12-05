import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  planSafeFraming,
  rectsOverlap,
  rectContains,
  boundingRect,
  magnificationFraction,
  compareFraction,
  enumerateLegalViewports,
  reduceFraction,
} from '../src/framingPlanner.mjs';

const R = (x, y, w, h) => ({ x, y, w, h });
const WIN = { w: 100, h: 100 };

// ---- 独立校验器：不依赖规划器内部 DP，直接检查轨迹的每条硬约束 ----
function validateTrajectory(result, input) {
  assert.equal(result.ok, true);
  const desktop = { x: 0, y: 0, ...input.desktop };
  const frames = input.frames;
  const maxPan = input.maxPan ?? 0;
  const win = input.windowSize ?? WIN;
  const framePicks = result.frames;

  assert.equal(framePicks.length, frames.length, '每帧一个视口');

  // 1) 每个原帧视口：整数、桌面内、含焦点、不碰本帧禁区
  framePicks.forEach((v, i) => {
    for (const k of ['x', 'y', 'w', 'h']) assert.ok(Number.isInteger(v[k]));
    assert.ok(rectContains(desktop, v), `帧${i}视口在桌面内`);
    assert.ok(rectContains(v, frames[i].focus), `帧${i}包含焦点`);
    for (const fz of frames[i].forbidden ?? []) {
      assert.equal(rectsOverlap(v, fz), false, `帧${i}视口不露出禁区`);
    }
  });

  // 2) 轨迹序列与逐跳约束（节点顺序：frame0 [transition] frame1 ...，
  //    过渡帧排在其“前一个原帧”之后）
  const traj = result.trajectory;
  let ti = 0;
  for (let i = 0; i < framePicks.length; i++) {
    const node = traj[ti++];
    assert.equal(node.kind, 'frame');
    assert.equal(node.frameIndex, i);
    assert.deepEqual(node.viewport, framePicks[i]);
    assert.deepEqual(
      node.magnification,
      magnificationFraction(framePicks[i], win.w, win.h),
    );
    if (i === 0) continue;

    const prev = framePicks[i - 1];
    const cur = framePicks[i];
    const changed =
      prev.x !== cur.x || prev.y !== cur.y ||
      prev.w !== cur.w || prev.h !== cur.h;

    if (changed) {
      const tr = traj[ti++];
      assert.equal(tr.kind, 'transition');
      assert.deepEqual(tr.betweenFrames, [i - 1, i]);
      assert.deepEqual(tr.viewport, boundingRect(prev, cur));
      assert.ok(rectContains(desktop, tr.viewport), '过渡框在桌面内');
      const unionForbidden = [
        ...(frames[i - 1].forbidden ?? []),
        ...(frames[i].forbidden ?? []),
      ];
      for (const fz of unionForbidden) {
        assert.equal(
          rectsOverlap(tr.viewport, fz),
          false,
          `帧${i}过渡框不露出任一相邻帧禁区`,
        );
      }
      assert.deepEqual(
        tr.magnification,
        magnificationFraction(tr.viewport, win.w, win.h),
      );
    }

    assert.ok(
      Math.abs(cur.x - prev.x) <= maxPan &&
        Math.abs(cur.y - prev.y) <= maxPan,
      `帧${i}平移不超过 maxPan=${maxPan}`,
    );
  }
  assert.equal(ti, traj.length, '轨迹节点数与帧/过渡一一对应');

  // 3) 汇总指标
  let movement = 0;
  let minMag = null;
  for (const node of traj) {
    if (!minMag || compareFraction(node.magnification, minMag) < 0) {
      minMag = node.magnification;
    }
  }
  for (let i = 1; i < framePicks.length; i++) {
    movement +=
      Math.abs(framePicks[i].x - framePicks[i - 1].x) +
      Math.abs(framePicks[i].y - framePicks[i - 1].y);
  }
  assert.equal(result.totalMovement, movement);
  assert.deepEqual(result.minimumMagnification, minMag);
  return { movement, minMag };
}

// ---- 独立暴力搜索：全枚举 + DFS，验证最优倍率与最短距离 ----
function bruteForceOptimal(input) {
  const desktop = { x: 0, y: 0, ...input.desktop };
  const win = input.windowSize ?? WIN;
  const maxPan = input.maxPan ?? 0;
  const frames = input.frames;

  const perFrame = frames.map((f) =>
    enumerateLegalViewports(
      f,
      f.viewportSize?.w ?? desktop.w,
      f.viewportSize?.h ?? desktop.h,
      desktop,
      f.viewportSize?.w ?? f.focus.w,
      f.viewportSize?.h ?? f.focus.h,
    ),
  );
  const blocked = perFrame.findIndex((l) => l.length === 0);
  if (blocked >= 0) {
    return { feasible: false, earliestBlocked: blocked };
  }
  const transForbidden = frames
    .slice(1)
    .map((f, i) => [...(frames[i].forbidden ?? []), ...(f.forbidden ?? [])]);

  const edges = (i, p, c) => {
    if (
      Math.abs(c.x - p.x) > maxPan ||
      Math.abs(c.y - p.y) > maxPan
    ) {
      return false;
    }
    const changed =
      p.x !== c.x || p.y !== c.y || p.w !== c.w || p.h !== c.h;
    if (!changed) return true;
    const bb = boundingRect(p, c);
    if (!rectContains(desktop, bb)) return false;
    return transForbidden[i - 1].every((fz) => !rectsOverlap(bb, fz));
  };

  // 每条完整路径的“整段最小倍率”（含过渡框），取路径最大值；
  // 再在达到该倍率的路径中取最小曼哈顿距离。
  let bestLevel = null;
  let bestCost = Infinity;

  function dfs(i, picked) {
    if (i === frames.length) {
      let minMag = magnificationFraction(picked[0], win.w, win.h);
      for (let k = 1; k < picked.length; k++) {
        const m = magnificationFraction(picked[k], win.w, win.h);
        if (compareFraction(m, minMag) < 0) minMag = m;
        if (
          picked[k - 1].x !== picked[k].x ||
          picked[k - 1].y !== picked[k].y ||
          picked[k - 1].w !== picked[k].w ||
          picked[k - 1].h !== picked[k].h
        ) {
          const tm = magnificationFraction(
            boundingRect(picked[k - 1], picked[k]),
            win.w,
            win.h,
          );
          if (compareFraction(tm, minMag) < 0) minMag = tm;
        }
      }
      let cost = 0;
      for (let k = 1; k < picked.length; k++) {
        cost +=
          Math.abs(picked[k].x - picked[k - 1].x) +
          Math.abs(picked[k].y - picked[k - 1].y);
      }
      if (!bestLevel || compareFraction(minMag, bestLevel) > 0) {
        bestLevel = minMag;
        bestCost = cost;
      } else if (compareFraction(minMag, bestLevel) === 0 && cost < bestCost) {
        bestCost = cost;
      }
      return;
    }
    for (const c of perFrame[i]) {
      if (i === 0 || edges(i, picked[i - 1], c)) {
        picked.push(c);
        dfs(i + 1, picked);
        picked.pop();
      }
    }
  }
  dfs(0, []);

  if (!bestLevel) {
    // 独立的逐层前向可达性：最早一个“无入边”的帧即最早无法延续到的帧。
    let reachable = new Set(perFrame[0].map((_, j) => j));
    let earliestBlocked = 0;
    for (let i = 1; i < frames.length; i++) {
      const next = new Set();
      for (let j = 0; j < perFrame[i].length; j++) {
        for (const k of reachable) {
          if (edges(i, perFrame[i - 1][k], perFrame[i][j])) {
            next.add(j);
            break;
          }
        }
      }
      if (next.size === 0) {
        earliestBlocked = i;
        break;
      }
      reachable = next;
    }
    return { feasible: false, earliestBlocked };
  }
  return { feasible: true, bestLevel, bestCost };
}

test('A. 单帧：最小视口贴合焦点，倍率最大', () => {
  const input = {
    desktop: { w: 10, h: 8 },
    windowSize: WIN,
    maxPan: 2,
    frames: [{ focus: R(2, 3, 3, 2), forbidden: [] }],
  };
  const r = planSafeFraming(input);
  validateTrajectory(r, input);
  assert.deepEqual(r.frames[0], R(2, 3, 3, 2));
  assert.deepEqual(r.minimumMagnification, reduceFraction(100, 3));
  assert.equal(r.totalMovement, 0);
  assert.equal(r.trajectory.length, 1);
  assert.equal(r.trajectory[0].kind, 'frame');
});

test('B. 两帧平移：放大第二帧视口使左上点不动，零移动且过渡框合法', () => {
  const input = {
    desktop: { w: 7, h: 8 },
    windowSize: WIN,
    maxPan: 4,
    frames: [
      { focus: R(1, 1, 2, 2), forbidden: [] },
      { focus: R(4, 5, 2, 2), forbidden: [] },
    ],
  };
  const r = planSafeFraming(input);
  validateTrajectory(r, input);
  // 最高可行整段倍率 50/3：第二帧取 5×6、与第一帧共用左上点 (1,1)，
  // 过渡包围框就是该 5×6 视口，总移动为 0。
  assert.deepEqual(r.frames[0], R(1, 1, 2, 2));
  assert.deepEqual(r.frames[1], R(1, 1, 5, 6));
  assert.equal(r.trajectory.length, 3);
  assert.equal(r.trajectory[2].kind, 'transition');
  assert.deepEqual(r.trajectory[2].viewport, R(1, 1, 5, 6));
  assert.deepEqual(r.trajectory[2].betweenFrames, [0, 1]);
  assert.deepEqual(r.trajectory[2].magnification, reduceFraction(50, 3));
  assert.equal(r.totalMovement, 0);
  assert.deepEqual(r.minimumMagnification, reduceFraction(50, 3));
});

test('C. 倍率切换：插入一个过渡帧，显示包围矩形；放大视口可零移动', () => {
  const input = {
    desktop: { w: 20, h: 20 },
    windowSize: WIN,
    maxPan: 10,
    frames: [
      { focus: R(2, 2, 2, 2), forbidden: [] },
      { focus: R(4, 4, 4, 4), forbidden: [] },
    ],
  };
  const r = planSafeFraming(input);
  validateTrajectory(r, input);
  // 第二帧取 6×6、左上点 (2,2) 与第一帧一致，过渡框即该 6×6，倍率 50/3。
  assert.deepEqual(r.frames[0], R(2, 2, 2, 2));
  assert.deepEqual(r.frames[1], R(2, 2, 6, 6));
  assert.equal(r.trajectory.length, 3);
  assert.equal(r.trajectory[2].kind, 'transition');
  assert.deepEqual(r.trajectory[2].viewport, R(2, 2, 6, 6));
  assert.deepEqual(r.trajectory[2].betweenFrames, [0, 1]);
  assert.deepEqual(r.trajectory[2].magnification, reduceFraction(50, 3));
  assert.equal(r.totalMovement, 0);
  // 原帧倍率 50 与 50/3，过渡框同为 50/3，整段最小值 50/3
  assert.deepEqual(r.minimumMagnification, reduceFraction(50, 3));
});

test('D. 平移受限：紧倍率无解时放大视口换取可达，过渡框决定整段最小倍率', () => {
  const desktop = { w: 30, h: 10 };
  const input = {
    desktop,
    windowSize: WIN,
    maxPan: 3,
    frames: [
      { focus: R(1, 1, 2, 2), forbidden: [] },
      { focus: R(9, 1, 2, 2), forbidden: [] },
    ],
  };
  const r = planSafeFraming(input);
  validateTrajectory(r, input);
  // 紧倍率（50）下两帧最小视口 x 差 8 > maxPan；最高可行整段倍率为 10：
  // 第二帧放大到 10×2、x=1，与第一帧共用左上点，过渡框即 (1,1,10,2)。
  assert.deepEqual(r.frames[0], R(1, 1, 2, 2));
  assert.deepEqual(r.frames[1], R(1, 1, 10, 2));
  assert.equal(r.trajectory.length, 3);
  assert.equal(r.trajectory[2].kind, 'transition');
  assert.deepEqual(r.trajectory[2].viewport, R(1, 1, 10, 2));
  assert.deepEqual(r.minimumMagnification, reduceFraction(10, 1));
  assert.equal(r.totalMovement, 0);
});

test('E. 整段无解：相邻帧各自合法但过渡包围框必露禁区，报告最早帧', () => {
  const input = {
    desktop: { w: 10, h: 10 },
    windowSize: WIN,
    maxPan: 9,
    frames: [
      { focus: R(0, 0, 2, 2), forbidden: [] },
      {
        focus: R(8, 8, 2, 2),
        forbidden: [R(4, 4, 2, 2)],
      },
    ],
  };
  // 两帧本身都有合法视口
  assert.ok(
    enumerateLegalViewports(
      input.frames[0],
      10,
      10,
      { x: 0, y: 0, w: 10, h: 10 },
    ).length > 0,
  );
  assert.ok(
    enumerateLegalViewports(
      input.frames[1],
      10,
      10,
      { x: 0, y: 0, w: 10, h: 10 },
    ).length > 0,
  );
  const r = planSafeFraming(input);
  assert.equal(r.ok, false);
  assert.equal(r.earliestBlockedFrame, 2);
  assert.equal(r.blockedZeroIndexed, 1);
  assert.equal(r.reason, 'no_continuous_path');
});

test('F. 单帧本身无合法视口：焦点与禁区重叠输入被拒；贴边则可行', () => {
  const base = {
    desktop: { w: 8, h: 8 },
    windowSize: WIN,
    maxPan: 0,
  };
  assert.throws(
    () =>
      planSafeFraming({
        ...base,
        frames: [
          { focus: R(2, 2, 2, 2), forbidden: [R(3, 3, 2, 2)] },
        ],
      }),
    /重叠/,
  );
  // 禁区贴住焦点右侧：最小视口 = 焦点框，不重叠，合法
  const touchInput = {
    ...base,
    frames: [
      { focus: R(2, 2, 2, 2), forbidden: [R(4, 2, 2, 2)] },
    ],
  };
  const r = planSafeFraming(touchInput);
  validateTrajectory(r, touchInput);
  assert.deepEqual(r.frames[0], R(2, 2, 2, 2));
});

test('G. 贴边不算露出：视口与禁区共享边合法', () => {
  const input = {
    desktop: { w: 10, h: 10 },
    windowSize: WIN,
    maxPan: 0,
    frames: [
      { focus: R(0, 0, 2, 2), forbidden: [R(2, 0, 3, 5)] },
    ],
  };
  const r = planSafeFraming(input);
  validateTrajectory(r, input);
  assert.deepEqual(r.frames[0], R(0, 0, 2, 2));
  assert.equal(rectsOverlap(r.frames[0], R(2, 0, 3, 5)), false);
});

test('H. 过渡帧禁区为两帧并集：只在前一帧出现的禁区也会挡住过渡框', () => {
  const input = {
    desktop: { w: 12, h: 12 },
    windowSize: WIN,
    maxPan: 8,
    frames: [
      // 帧0 视口只能取 (0,0,2,2)（焦点即最小）；禁区在 (3,3)
      { focus: R(0, 0, 2, 2), forbidden: [R(3, 3, 2, 2)] },
      // 帧1 焦点 (6,6)，自身禁区不影响其小视口
      { focus: R(6, 6, 2, 2), forbidden: [] },
    ],
  };
  const r = planSafeFraming(input);
  // 过渡 bbox=(0,0,8,8) 必与帧0禁区 (3,3,2,2) 重叠
  assert.equal(r.ok, false);
  assert.equal(r.earliestBlockedFrame, 2);
});

test('I. 倍率相同但宽高不同：尺寸变化仍需过渡帧，过渡框倍率同样为该值', () => {
  const input = {
    desktop: { w: 12, h: 12 },
    windowSize: { w: 12, h: 12 },
    maxPan: 6,
    frames: [
      { focus: R(0, 0, 2, 4), forbidden: [] }, // mag = min(6,3)=3
      { focus: R(4, 0, 4, 4), forbidden: [] }, // mag = min(3,3)=3
    ],
  };
  const r = planSafeFraming(input);
  validateTrajectory(r, input);
  // 两视口倍率均为 3，但视口不同 -> 插入一个过渡帧（包围矩形）
  assert.equal(r.trajectory.length, 3);
  assert.equal(r.trajectory[2].kind, 'transition');
  assert.deepEqual(r.trajectory[2].viewport, R(0, 0, 8, 4));
  assert.deepEqual(r.trajectory[2].magnification, { num: 3, den: 2 });
  assert.deepEqual(r.minimumMagnification, { num: 3, den: 2 });
});

test('J. 多帧断链：第 3 帧无法延续，报告最早不能延续到的帧', () => {
  // 三帧都钉死 2×2 视口；maxPan=0 要求相邻视口左上点完全相同。
  // 帧0、帧1 焦点相同可完全重合；帧2 焦点在 x=8，无公共左上点 -> 断在帧3。
  const input = {
    desktop: { w: 20, h: 6 },
    windowSize: WIN,
    maxPan: 0,
    frames: [
      {
        focus: R(0, 0, 2, 2),
        forbidden: [],
        viewportSize: { w: 2, h: 2 },
      },
      {
        focus: R(0, 0, 2, 2),
        forbidden: [],
        viewportSize: { w: 2, h: 2 },
      },
      {
        focus: R(8, 0, 2, 2),
        forbidden: [],
        viewportSize: { w: 2, h: 2 },
      },
    ],
  };
  const r = planSafeFraming(input);
  assert.equal(r.ok, false);
  assert.equal(r.earliestBlockedFrame, 3);
  assert.equal(r.blockedZeroIndexed, 2);
});

test('K. viewportSize 可选钉死：只在允许尺寸内规划，且钉死过紧可致无解', () => {
  const base = {
    desktop: { w: 20, h: 20 },
    windowSize: WIN,
    maxPan: 5,
  };
  // 可行：两帧都钉死 4×4，焦点间距 1，可共用左上点，过渡框跨度 5 <= 5。
  const okInput = {
    ...base,
    frames: [
      {
        focus: R(1, 1, 2, 2),
        forbidden: [],
        viewportSize: { w: 4, h: 4 },
      },
      {
        focus: R(2, 2, 2, 2),
        forbidden: [],
        viewportSize: { w: 4, h: 4 },
      },
    ],
  };
  const r = planSafeFraming(okInput);
  validateTrajectory(r, okInput);
  for (const v of r.frames) {
    assert.equal(v.w, 4);
    assert.equal(v.h, 4);
  }
  // maxPan=5 下两视口可共用左上点 (1,1)、完全重合，故无过渡帧、零移动
  assert.equal(r.trajectory.length, 2);
  assert.equal(r.totalMovement, 0);

  // 钉死过紧：第二帧焦点移到 x=6，两个 4×4 视口在 maxPan=0 下无法共用
  // 左上点（最小位移 2），又不允许放大换可达 -> 无解，报告第 2 帧无法延续。
  const tight = planSafeFraming({
    ...base,
    maxPan: 0,
    frames: [
      okInput.frames[0],
      {
        focus: R(6, 1, 2, 2),
        forbidden: [],
        viewportSize: { w: 4, h: 4 },
      },
    ],
  });
  assert.equal(tight.ok, false);
  assert.equal(tight.earliestBlockedFrame, 2);
  assert.equal(tight.reason, 'no_continuous_path');

  // 对照：同样焦点但放开钉死后，放大视口即可零移动通过。
  const loose = planSafeFraming({
    ...base,
    maxPan: 0,
    frames: [
      { focus: R(1, 1, 2, 2), forbidden: [] },
      { focus: R(6, 1, 2, 2), forbidden: [] },
    ],
  });
  assert.equal(loose.ok, true);
  assert.ok(loose.frames.some((v) => v.w > 4 || v.h > 4));
});

test('L. 参数校验：非法矩形、越界焦点、负 maxPan 均抛错', () => {
  assert.throws(() =>
    planSafeFraming({
      desktop: { w: 0, h: 8 },
      frames: [{ focus: R(0, 0, 1, 1) }],
    }),
  );
  assert.throws(() =>
    planSafeFraming({
      desktop: { w: 8, h: 8 },
      frames: [{ focus: R(6, 6, 4, 4) }],
    }),
  );
  assert.throws(() =>
    planSafeFraming({
      desktop: { w: 8, h: 8 },
      maxPan: -1,
      frames: [{ focus: R(0, 0, 1, 1) }],
    }),
  );
  assert.throws(() =>
    planSafeFraming({ desktop: { w: 8, h: 8 }, frames: [] }),
  );
});

test('M. 合成随机小网格：规划器与独立暴力搜索在倍率/距离/断链上完全一致', () => {
  // 确定性伪随机（线性同余），不依赖外部依赖
  let seed = 20261206;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    return seed / 2147483648;
  };
  const pick = (n) => Math.floor(rand() * n);

  let feasibleCount = 0;
  let infeasibleCount = 0;
  const TRIALS = 120;
  for (let trial = 0; trial < TRIALS; trial++) {
    const W = 5 + pick(5); // 5..9
    const H = 5 + pick(5);
    const n = 2 + pick(3); // 2..4 帧
    const maxPan = pick(3); // 0..2
    const frames = [];
    for (let i = 0; i < n; i++) {
      const fw = 1 + pick(2);
      const fh = 1 + pick(2);
      const fx = pick(W - fw + 1);
      const fy = pick(H - fh + 1);
      const focus = R(fx, fy, fw, fh);
      const forbidden = [];
      const fzCount = pick(3);
      for (let k = 0; k < fzCount; k++) {
        const zw = 1 + pick(2);
        const zh = 1 + pick(2);
        const zx = pick(W - zw + 1);
        const zy = pick(H - zh + 1);
        const fz = R(zx, zy, zw, zh);
        // 保证焦点与禁区不重叠（否则输入本身非法）
        if (!rectsOverlap(focus, fz)) forbidden.push(fz);
      }
      frames.push({ focus, forbidden });
    }
    const input = {
      desktop: { w: W, h: H },
      windowSize: { w: 12, h: 12 },
      maxPan,
      frames,
    };

    const r = planSafeFraming(input);
    const brute = bruteForceOptimal(input);

    if (brute.feasible) {
      feasibleCount++;
      assert.equal(r.ok, true, `trial ${trial} 应可行`);
      validateTrajectory(r, input);
      assert.deepEqual(
        r.minimumMagnification,
        brute.bestLevel,
        `trial ${trial} 最小倍率应为最优`,
      );
      assert.equal(
        r.totalMovement,
        brute.bestCost,
        `trial ${trial} 总距离应最短`,
      );
    } else {
      infeasibleCount++;
      assert.equal(r.ok, false, `trial ${trial} 应不可行`);
      assert.equal(
        r.blockedZeroIndexed,
        brute.earliestBlocked,
        `trial ${trial} 最早断链帧一致`,
      );
    }
  }
  // 两类情形都要实际覆盖到，避免空转
  assert.ok(feasibleCount > 0, `应出现可行实例，实际 ${feasibleCount}`);
  assert.ok(infeasibleCount > 0, `应出现不可行实例，实际 ${infeasibleCount}`);
});

test('N. 默认窗口尺寸 100×100 与显式传入一致', () => {
  const frames = [{ focus: R(0, 0, 2, 2), forbidden: [] }];
  const r1 = planSafeFraming({ desktop: { w: 6, h: 6 }, frames });
  const r2 = planSafeFraming({
    desktop: { w: 6, h: 6 },
    windowSize: { w: 100, h: 100 },
    frames,
  });
  assert.deepEqual(r1.frames, r2.frames);
  assert.deepEqual(r1.minimumMagnification, r2.minimumMagnification);
});

test('O. 带 viewportSize 钉死的合成随机实例：与暴力搜索逐项一致', () => {
  let seed = 777001;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    return seed / 2147483648;
  };
  const pick = (n) => Math.floor(rand() * n);

  let feasibleCount = 0;
  let infeasibleCount = 0;
  const TRIALS = 40;
  for (let trial = 0; trial < TRIALS; trial++) {
    const W = 6 + pick(4); // 6..9
    const H = 6 + pick(4);
    const n = 2 + pick(2); // 2..3 帧
    const maxPan = pick(3); // 0..2
    const frames = [];
    for (let i = 0; i < n; i++) {
      const fw = 1 + pick(2);
      const fh = 1 + pick(2);
      const fx = pick(W - fw + 1);
      const fy = pick(H - fh + 1);
      const focus = R(fx, fy, fw, fh);
      const forbidden = [];
      const fzCount = pick(2);
      for (let k = 0; k < fzCount; k++) {
        const zw = 1 + pick(2);
        const zh = 1 + pick(2);
        const zx = pick(W - zw + 1);
        const zy = pick(H - zh + 1);
        const fz = R(zx, zy, zw, zh);
        if (!rectsOverlap(focus, fz)) forbidden.push(fz);
      }
      // 一半帧钉死一个能容纳焦点的视口尺寸
      const viewportSize =
        rand() < 0.5
          ? { w: fw + pick(3), h: fh + pick(3) }
          : undefined;
      frames.push({ focus, forbidden, ...(viewportSize ? { viewportSize } : {}) });
    }
    const input = {
      desktop: { w: W, h: H },
      windowSize: { w: 12, h: 12 },
      maxPan,
      frames,
    };

    const r = planSafeFraming(input);
    const brute = bruteForceOptimal(input);
    if (brute.feasible) {
      feasibleCount++;
      assert.equal(r.ok, true, `pinned trial ${trial} 应可行`);
      validateTrajectory(r, input);
      assert.deepEqual(r.minimumMagnification, brute.bestLevel);
      assert.equal(r.totalMovement, brute.bestCost);
      // 钉死帧的视口尺寸必须严格等于钉死值
      r.frames.forEach((v, i) => {
        const pin = input.frames[i].viewportSize;
        if (pin) {
          assert.equal(v.w, pin.w);
          assert.equal(v.h, pin.h);
        }
      });
    } else {
      infeasibleCount++;
      assert.equal(r.ok, false, `pinned trial ${trial} 应不可行`);
      assert.equal(r.blockedZeroIndexed, brute.earliestBlocked);
    }
  }
  assert.ok(feasibleCount > 0, `应出现可行钉死实例，实际 ${feasibleCount}`);
  assert.ok(infeasibleCount > 0, `应出现不可行钉死实例，实际 ${infeasibleCount}`);
});
