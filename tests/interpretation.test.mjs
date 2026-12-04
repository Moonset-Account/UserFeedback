import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  interpretConfirmation,
  verifyTrajectory,
  connectedColumns,
  INTERPRETATION_STATUS,
  NO_SOLUTION_REASON,
} from '../src/index.mjs';

// 测试助手：对库返回的每条非空轨迹做独立复算，并核对其确认标记与结论一致。
function assertRecheckable(result, input) {
  const { withConfirmation, withoutConfirmation } = result.witnesses;
  for (const [label, traj, expected] of [
    ['with', withConfirmation, true],
    ['without', withoutConfirmation, false],
  ]) {
    if (traj === null) continue;
    const v = verifyTrajectory(traj, input);
    assert.equal(v.valid, true, `${label} trajectory must re-verify: ${JSON.stringify(v.errors)}`);
    // 库的声明、独立复算结果、该槽位的预期三者一致
    assert.equal(traj.hasQualifyingConfirmation, expected, `${label} slot flag mismatch`);
    assert.equal(v.hasQualifyingConfirmation, traj.hasQualifyingConfirmation,
      `${label} re-verification flag disagrees with library declaration`);
  }
}

describe('确定性场景（无重影，1xN 面板）', () => {
  test('窗口内按下确认键且所有可行轨迹都确认 -> confirmed', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[], [1], [1], []],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 1, end: 2 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.CONFIRMED);
    assert.equal(r.wiringFault, false);
    assert.equal(r.witnesses.withoutConfirmation, null);
    assert.deepEqual(r.witnesses.withConfirmation.qualifyingConfirmPressTimes, [1]);
    assertRecheckable(r, input);
  });

  test('确认按在窗口外 -> not_confirmed', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[], [1], [1], []],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 2, end: 3 }, // 按下发生在 t=1，窗口外
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
    assert.equal(r.witnesses.withConfirmation, null);
    assert.deepEqual(r.witnesses.withoutConfirmation.confirmPressTimes, [1]);
    assert.deepEqual(r.witnesses.withoutConfirmation.qualifyingConfirmPressTimes, []);
    assertRecheckable(r, input);
  });

  test('窗口边界：start 上的按下合格，end+1 上的按下不合格', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[], [], [1], [1], []],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 2, end: 2 },
    };
    const inWindow = interpretConfirmation(input);
    assert.equal(inWindow.status, INTERPRETATION_STATUS.CONFIRMED);
    assertRecheckable(inWindow, input);

    const outsideInput = { ...input, window: { start: 0, end: 1 } };
    const outside = interpretConfirmation(outsideInput);
    assert.equal(outside.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
    assertRecheckable(outside, outsideInput);
  });

  test('窗口末端的释放事件不算确认（确认只认按下事件）', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[1], [1], []],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 2, end: 2 }, // t=2 是释放
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
    assertRecheckable(r, input);
  });

  test('多键交错：普通键按下/保持/释放后确认键按下，轨迹唯一', () => {
    const input = {
      rows: 1, columns: 3,
      confirmKey: { row: 0, col: 2 },
      // t0 空；t1 普通键 c0；t2 c0；t3 加确认键 c2；t4 两键；t5 释放 c0；t6 仅 c2；t7 全空
      readings: [[], [0], [0], [0, 2], [0, 2], [2], [2], []],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 3, end: 3 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.CONFIRMED);
    const presses = r.witnesses.withConfirmation.events.filter((e) => e.type === 'press');
    assert.deepEqual(presses.map((e) => e.key.col), [0, 2]);
    assertRecheckable(r, input);
  });
});

describe('矩阵重影与歧义（2x2 面板）', () => {
  const base = {
    rows: 2, columns: 2,
    confirmKey: { row: 0, col: 0 },
    initialClosed: [],
    holdBeats: 2,
    window: { start: 1, end: 1 },
  };
  const seq = (row, lit) => ({ row, lit });
  const readings = [
    seq(0, []), seq(1, []),
    seq(0, [0]), seq(1, [1]), seq(0, [0]), seq(1, [1]), seq(0, [0]), seq(1, [1]),
    seq(0, []), seq(1, []),
  ];

  test('同一读数同时支持有确认与无确认轨迹 -> ambiguous，两条均可复算', () => {
    const r = interpretConfirmation({ ...base, readings });
    assert.equal(r.status, INTERPRETATION_STATUS.AMBIGUOUS);
    assert.ok(r.feasibleTrajectoryCount >= 2);
    assert.equal(r.witnesses.withConfirmation.hasQualifyingConfirmation, true);
    assert.equal(r.witnesses.withoutConfirmation.hasQualifyingConfirmation, false);
    assert.deepEqual(r.witnesses.withConfirmation.qualifyingConfirmPressTimes, [1]);
    assert.ok(
      !r.witnesses.withoutConfirmation.qualifyingConfirmPressTimes.includes(1),
    );
    assertRecheckable(r, { ...base, readings });
  });

  test('数组读数按扫描顺序循环行号，与显式 {row,lit} 等价', () => {
    const cyclic = interpretConfirmation({
      ...base,
      readings: [[], [], [0], [1], [0], [1], [0], [1], [], []],
    });
    const explicit = interpretConfirmation({ ...base, readings });
    assert.equal(cyclic.status, explicit.status);
    assert.equal(cyclic.feasibleTrajectoryCount, explicit.feasibleTrajectoryCount);
    assertRecheckable(cyclic, { ...base, readings: [[], [], [0], [1], [0], [1], [0], [1], [], []] });
  });

  test('窗口平移到所有确认按下都落在窗外时 -> not_confirmed', () => {
    // 窗口放在整个观测序列之后，任何按下事件都不可能落入其中
    const r = interpretConfirmation({ ...base, readings, window: { start: 10, end: 12 } });
    assert.equal(r.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
    assertRecheckable(r, { ...base, readings, window: { start: 10, end:12 } });
  });

  test('重影可隐藏一次确认按下：同一末端下有/无确认两条轨迹均自洽', () => {
    const seq = (row, lit) => ({ row, lit });
    // 全程读数为空；确认键 (0,0) 在行1扫描间隔按下/释放，行1读数不受影响
    const input = {
      rows: 2, columns: 2,
      confirmKey: { row: 0, col: 0 },
      readings: [
        seq(0, []), seq(1, []), seq(0, []), seq(1, []), seq(0, []), seq(1, []),
      ],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 1, end: 1 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.AMBIGUOUS);
    const withEvents = r.witnesses.withConfirmation.events.filter((e) => e.type !== 'none');
    assert.deepEqual(withEvents.map((e) => e.time), [1, 2]);
    assert.deepEqual(
      r.witnesses.withoutConfirmation.events.filter((e) => e.type !== 'none'),
      [],
    );
    assertRecheckable(r, input);
  });
});

describe('保持拍数约束', () => {
  test('按下后不足 holdBeats 拍即要求释放 -> no_solution（非接线异常）', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[], [1], [1], []], // t=1 按下，t=3 释放，仅保持 2 拍
      initialClosed: [],
      holdBeats: 3,
      window: { start: 1, end: 1 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(r.wiringFault, false);
    assert.equal(r.reason, NO_SOLUTION_REASON.HOLD);
    assert.equal(r.atTime, 3);
  });

  test('放宽为 holdBeats=2 后同一读数可签出', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[], [1], [1], []],
      initialClosed: [],
      holdBeats: 2,
      window: { start: 1, end: 1 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.CONFIRMED);
    assertRecheckable(r, input);
  });
});

describe('接线异常单独标记', () => {
  test('稀疏布局中某行无任何连通键却点亮列 -> wiringFault', () => {
    const input = {
      rows: 2, columns: 2,
      keys: [{ row: 1, col: 0 }, { row: 1, col: 1 }],
      confirmKey: { row: 1, col: 0 },
      readings: [{ row: 0, lit: [0] }],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 0, end: 1 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(r.wiringFault, true);
    assert.equal(r.reason, NO_SOLUTION_REASON.WIRING);
    assert.equal(r.atTime, 0);
  });

  test('越界列读数 -> wiringFault', () => {
    const input = {
      rows: 2, columns: 2,
      confirmKey: { row: 0, col: 0 },
      readings: [{ row: 0, lit: [7] }],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 0, end: 1 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(r.wiringFault, true);
  });

  test('3x3 面板上跨两个无连通分量的列不可能同时点亮 -> wiringFault', () => {
    // 键仅在 (0,0) 与 (1,1)：行0所在分量只能到列0，列1属于行1分量
    const input = {
      rows: 3, columns: 3,
      keys: [{ row: 0, col: 0 }, { row: 1, col: 1 }],
      confirmKey: { row: 0, col: 0 },
      readings: [{ row: 0, lit: [0, 1] }],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 0, end: 1 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(r.wiringFault, true);
  });

  test('异常出现在序列中段，atTime 指向首个不可匹配时刻', () => {
    // 稀疏布局：行1只在列0有键，列1对行1永远不可达；前3拍可行，第4拍暴露异常
    const input = {
      rows: 2, columns: 2,
      keys: [{ row: 1, col: 0 }],
      confirmKey: { row: 1, col: 0 },
      readings: [
        { row: 0, lit: [] }, { row: 1, lit: [] },
        { row: 0, lit: [] }, { row: 1, lit: [1] },
      ],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 0, end: 3 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(r.wiringFault, true);
    assert.equal(r.atTime, 3);
  });
});

describe('初始键态', () => {
  test('初始闭合的确认键不产生按下事件，因此不计为合格确认', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[1], [1], []],
      initialClosed: [{ row: 0, col: 1 }],
      holdBeats: 1,
      window: { start: 0, end: 2 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
    assert.deepEqual(r.witnesses.withoutConfirmation.confirmPressTimes, []);
    assertRecheckable(r, input);
  });

  test('初始闭合键释放后再按下确认键可构成合格确认', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[1], [], [1], [1], []],
      initialClosed: [{ row: 0, col: 1 }],
      holdBeats: 1,
      window: { start: 2, end: 2 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.CONFIRMED);
    assert.deepEqual(r.witnesses.withConfirmation.qualifyingConfirmPressTimes, [2]);
    assertRecheckable(r, input);
  });
});

describe('边界与输入校验', () => {
  test('空读数：唯一可行轨迹为空轨迹，结论 not_confirmed', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 0, end: 0 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.NOT_CONFIRMED);
    assert.equal(r.feasibleTrajectoryCount, 1);
    assert.equal(r.witnesses.withoutConfirmation.events.length, 0);
  });

  test('每拍至多一键改变：需要两键同时变化才能匹配读数时无解', () => {
    // 行0从全空读数直接跳到两列同亮，且两键都不在同一连通路径上（1行面板只能逐键变化）
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 0 },
      readings: [[], [0, 1]],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 0, end: 1 },
    };
    const r = interpretConfirmation(input);
    // 第一拍只允许一个键改变，单键只能点亮单列，故读数 [0,1] 不可达
    assert.equal(r.status, INTERPRETATION_STATUS.NO_SOLUTION);
    assert.equal(r.wiringFault, true);
  });

  test('结构化输入错误抛出 TypeError，而物理异常走 no_solution', () => {
    assert.throws(() => interpretConfirmation({}), TypeError);
    assert.throws(
      () => interpretConfirmation({
        rows: 2, columns: 2,
        confirmKey: { row: 0, col: 0 },
        readings: [], window: { start: 0, end: 1 },
        initialClosed: [{ row: 9, col: 9 }],
      }),
      TypeError,
    );
    assert.throws(
      () => interpretConfirmation({
        rows: 2, columns: 2,
        confirmKey: { row: 0, col: 0 },
        readings: [], window: { start: 2, end: 1 },
      }),
      TypeError,
    );
    assert.throws(
      () => interpretConfirmation({
        rows: 2, columns: 2,
        confirmKey: { row: 0, col: 0 },
        readings: [{ row: 9, lit: [] }], window: { start: 0, end: 1 },
      }),
      TypeError,
    );
  });
});

describe('独立复算 verifyTrajectory', () => {
  test('篡改轨迹事件会被复算抓到', () => {
    const input = {
      rows: 1, columns: 2,
      confirmKey: { row: 0, col: 1 },
      readings: [[], [1], [1], []],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 1, end: 2 },
    };
    const r = interpretConfirmation(input);
    const good = r.witnesses.withConfirmation;
    assert.equal(verifyTrajectory(good, input).valid, true);

    const tampered = structuredClone(good);
    // 删掉按下事件但保留闭合状态快照 -> 状态与事件不一致
    tampered.events[1] = { type: 'none' };
    const v1 = verifyTrajectory(tampered, input);
    assert.equal(v1.valid, false);
    assert.ok(v1.errors.length > 0);

    // 伪造合格确认标记 -> 标记与事件不一致
    const lie = structuredClone(good);
    lie.qualifyingConfirmPressTimes = [];
    lie.hasQualifyingConfirmation = false;
    const v2 = verifyTrajectory(lie, input);
    assert.equal(v2.valid, false);
  });
});

describe('连通分量工具函数', () => {
  test('仅闭合对角键时两者分属不同分量，驱动行0只点亮列0', () => {
    const keys = [
      { row: 0, col: 0 }, { row: 0, col: 1 },
      { row: 1, col: 0 }, { row: 1, col: 1 },
    ];
    // 闭合 (0,0) 与 (1,1)，掩码位 0 和 3：无连通路径
    const lit = connectedColumns(0, 0b1001n, keys, 2, 2);
    assert.deepEqual([...lit].sort(), [0]);
  });

  test('闭合键把两行两列连成一个分量时驱动行0点亮两列（重影）', () => {
    const keys = [
      { row: 0, col: 0 }, { row: 0, col: 1 },
      { row: 1, col: 0 }, { row: 1, col: 1 },
    ];
    // 闭合 (0,0)、(1,0)、(1,1)，掩码位 0、2、3
    const lit = connectedColumns(0, 0b1101n, keys, 2, 2);
    assert.deepEqual([...lit].sort(), [0, 1]);
  });

  test('无闭合键时驱动任何行都点亮空列集', () => {
    const keys = [{ row: 0, col: 0 }, { row: 1, col: 1 }];
    assert.deepEqual([...connectedColumns(0, 0n, keys, 2, 2)], []);
    assert.deepEqual([...connectedColumns(1, 0n, keys, 2, 2)], []);
  });
});

describe('稍大规模冒烟（3x3 全键面板）', () => {
  const allEmpty = {
    rows: 3, columns: 3,
    confirmKey: { row: 2, col: 2 },
    readings: [
      { row: 0, lit: [] }, { row: 1, lit: [] }, { row: 2, lit: [] },
    ],
    initialClosed: [],
    holdBeats: 1,
    window: { start: 0, end: 2 },
  };

  test('全空读数下存在静默按键轨迹，也存在空轨迹 -> ambiguous/或至少可复算', () => {
    const r = interpretConfirmation(allEmpty);
    assert.ok([
      INTERPRETATION_STATUS.AMBIGUOUS,
      INTERPRETATION_STATUS.NOT_CONFIRMED,
    ].includes(r.status));
    assertRecheckable(r, allEmpty);
  });

  test('行2读到列2时确认与重影轨迹并存 -> ambiguous，两条轨迹均可复算', () => {
    const input = {
      rows: 3, columns: 3,
      confirmKey: { row: 2, col: 2 },
      readings: [
        { row: 0, lit: [] }, { row: 1, lit: [] }, { row: 2, lit: [2] },
        { row: 0, lit: [] }, { row: 1, lit: [] }, { row: 2, lit: [2] },
      ],
      initialClosed: [],
      holdBeats: 1,
      window: { start: 2, end: 2 },
    };
    const r = interpretConfirmation(input);
    assert.equal(r.status, INTERPRETATION_STATUS.AMBIGUOUS);
    assert.equal(r.witnesses.withConfirmation.hasQualifyingConfirmation, true);
    assert.equal(r.witnesses.withoutConfirmation.hasQualifyingConfirmation, false);
    assertRecheckable(r, input);
  });
});
