import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  interpretConfirmation,
  verifyTrajectory,
  connectedColumns,
  INTERPRETATION_STATUS,
} from '../src/index.mjs';

// 独立暴力参考实现：与被测库共享的只有 connectedColumns 这一纯物理函数，
// 轨迹枚举、约束检查、分类逻辑全部在此重写，用于交叉核对。
// 返回 { total, withQ, withoutQ }，统计满足读数的全部轨迹数量。
function bruteForce(input) {
  const rows = input.rows;
  const columns = input.columns;
  const keyList = input.keys
    || Array.from({ length: rows }, (_, r) => Array.from({ length: columns }, (_, c) => ({ row: r, col: c })))
      .flat();
  const n = keyList.length;
  const id = new Map(keyList.map((k, i) => [`${k.row}:${k.col}`, i]));
  const confirmIndex = id.get(`${input.confirmKey.row}:${input.confirmKey.col}`);
  const h = input.holdBeats ?? 1;
  const T = input.readings.length;
  const readings = input.readings.map((raw, t) => (Array.isArray(raw)
    ? { row: t % rows, lit: new Set(raw) }
    : { row: raw.row, lit: new Set(raw.lit) }));

  let total = 0;
  let withQ = 0;
  let withoutQ = 0;

  // state: { closed:Set<idx>, pressedAt:Map<idx,time>, q:0|1 }
  const initialClosed = new Set(
    (input.initialClosed || []).map((k) => id.get(`${k.row}:${k.col}`)),
  );
  const initialPressedAt = new Map([...initialClosed].map((i) => [i, -Infinity]));
  let frontier = [{ closed: initialClosed, pressedAt: initialPressedAt, q: 0 }];

  for (let t = 0; t < T; t += 1) {
    const next = [];
    for (const st of frontier) {
      const moves = [{ kind: 'none' }];
      for (const i of st.closed) {
        if (t - st.pressedAt.get(i) >= h) moves.push({ kind: 'release', i });
      }
      for (let i = 0; i < n; i += 1) {
        if (!st.closed.has(i)) moves.push({ kind: 'press', i });
      }
      for (const mv of moves) {
        const closed = new Set(st.closed);
        const pressedAt = new Map(st.pressedAt);
        let q = st.q;
        if (mv.kind === 'release') {
          closed.delete(mv.i);
          pressedAt.delete(mv.i);
        } else if (mv.kind === 'press') {
          closed.add(mv.i);
          pressedAt.set(mv.i, t);
          if (mv.i === confirmIndex && t >= input.window.start && t <= input.window.end) q = 1;
        }
        // 物理读数核对
        let mask = 0n;
        for (const i of closed) mask |= 1n << BigInt(i);
        const lit = connectedColumns(readings[t].row, mask, keyList, rows, columns);
        let ok = lit.size === readings[t].lit.size;
        if (ok) for (const c of lit) if (!readings[t].lit.has(c)) ok = false;
        if (ok) next.push({ closed, pressedAt, q });
      }
    }
    frontier = next;
  }
  for (const st of frontier) {
    total += 1;
    if (st.q === 1) withQ += 1; else withoutQ += 1;
  }
  return { total, withQ, withoutQ };
}

// 固定伪随机发生器，保证测试可复算
function mulberry32(seed) {
  let a = seed;
  return () => {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe('穷举交叉验证（合成随机小面板）', () => {
  test('2x2 / 2x3 面板上多组随机读数的分类与暴力参考实现一致', () => {
    const rand = mulberry32(20261205);
    const panels = [
      { rows: 2, columns: 2 },
      { rows: 2, columns: 3 },
    ];
    let checked = 0;
    for (const panel of panels) {
      const keyList = [];
      for (let r = 0; r < panel.rows; r += 1) {
        for (let c = 0; c < panel.columns; c += 1) keyList.push({ row: r, col: c });
      }
      for (let sample = 0; sample < 40; sample += 1) {
        const T = 4 + Math.floor(rand() * 5);
        const readings = [];
        for (let t = 0; t < T; t += 1) {
          const row = t % panel.rows;
          const lit = [];
          for (let c = 0; c < panel.columns; c += 1) {
            if (rand() < 0.35) lit.push(c);
          }
          readings.push({ row, lit });
        }
        const confirmKey = keyList[Math.floor(rand() * keyList.length)];
        const wStart = Math.floor(rand() * (T + 2));
        const input = {
          ...panel,
          confirmKey,
          readings,
          initialClosed: [],
          holdBeats: 1 + Math.floor(rand() * 2),
          window: { start: wStart, end: wStart + Math.floor(rand() * 3) },
        };

        const ref = bruteForce(input);
        const got = interpretConfirmation(input);

        if (ref.total === 0) {
          assert.equal(got.status, INTERPRETATION_STATUS.NO_SOLUTION);
        } else if (ref.withQ === 0) {
          assert.equal(got.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
        } else if (ref.withoutQ === 0) {
          assert.equal(got.status, INTERPRETATION_STATUS.CONFIRMED);
        } else {
          assert.equal(got.status, INTERPRETATION_STATUS.AMBIGUOUS);
        }
        // 库按末端（物理状态,确认标记）去重计数，必然不超过完整路径数
        assert.ok(got.feasibleTrajectoryCount <= ref.total);

        // 对所有可行分类返回的轨迹逐条独立复算
        if (got.status !== INTERPRETATION_STATUS.NO_SOLUTION) {
          for (const traj of [got.witnesses.withConfirmation, got.witnesses.withoutConfirmation]) {
            if (traj) {
              const v = verifyTrajectory(traj, input);
              assert.equal(v.valid, true, JSON.stringify(v.errors));
            }
          }
        }
        checked += 1;
      }
    }
    assert.ok(checked >= 80, `expected >=80 cross-checked cases, got ${checked}`);
  });

  test('稀疏布局：接线异常与保持拍数无解都能被参考实现复现', () => {
    const rand = mulberry32(42);
    let wiringSeen = 0;
    const keys = [{ row: 1, col: 0 }, { row: 1, col: 1 }];

    // 随机样本覆盖接线异常（可能抽到无键连接的列2）
    for (let sample = 0; sample < 60; sample += 1) {
      const T = 3 + Math.floor(rand() * 3);
      const readings = [];
      for (let t = 0; t < T; t += 1) {
        const row = t % 2;
        const lit = [];
        if (rand() < 0.4) lit.push(Math.floor(rand() * 3));
        readings.push({ row, lit });
      }
      const input = {
        rows: 2, columns: 3, keys,
        confirmKey: { row: 1, col: 0 },
        readings,
        initialClosed: [],
        holdBeats: 1 + Math.floor(rand() * 3),
        window: { start: 0, end: T },
      };
      const ref = bruteForce(input);
      const got = interpretConfirmation(input);
      if (ref.total === 0) {
        assert.equal(got.status, INTERPRETATION_STATUS.NO_SOLUTION);
        if (got.wiringFault) wiringSeen += 1;
      }
    }
    assert.ok(wiringSeen > 0, 'expected at least one wiring fault sample');

    // 确定性保持拍数无解：t=1 按下，t=3 即要求释放（仅保持2拍 < holdBeats=4）
    const holdInput = {
      rows: 2, columns: 3, keys,
      confirmKey: { row: 1, col: 0 },
      readings: [
        { row: 0, lit: [] }, { row: 1, lit: [] },
        { row: 0, lit: [] }, { row: 1, lit: [] },
      ],
      initialClosed: [],
      holdBeats: 4,
      window: { start: 0, end: 4 },
    };
    // 该读数其实不强迫释放，改为末端强制空且中间亮一次：按下后两拍必须释放
    const forced = {
      ...holdInput,
      readings: [
        { row: 0, lit: [] }, { row: 1, lit: [0] },
        { row: 0, lit: [] }, { row: 1, lit: [] },
      ],
      holdBeats: 4,
    };
    const refHold = bruteForce(forced);
    const gotHold = interpretConfirmation(forced);
    assert.equal(refHold.total, 0);
    assert.equal(gotHold.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(gotHold.wiringFault, false);
  });
});
