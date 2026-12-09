import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  CONVERGENCE_WINDOW_MS,
  ConvergenceCode,
  ConvergenceError,
  assertSamePlateRevision,
  createConvergenceGate,
} from '../../src/core/convergence.js';

const AMBER_R3 = {
  plateId: 'amber',
  plateName: '琥珀矿带图版',
  revision: 'R3',
};

const coordEnvelope = (overrides = {}) => ({
  ok: true,
  content: 'coordinates',
  ...AMBER_R3,
  features: [{ id: 'C1' }],
  ...overrides,
});

const annEnvelope = (overrides = {}) => ({
  ok: true,
  content: 'annotations',
  ...AMBER_R3,
  labels: [{ id: 'N1' }],
  ...overrides,
});

const later = (ms, value) => new Promise((resolve) => setTimeout(() => resolve(value), ms));
const never = () => new Promise(() => {});

test('汇合窗口常量为题面规定的 450ms', () => {
  assert.equal(CONVERGENCE_WINDOW_MS, 450);
  const gate = createConvergenceGate();
  assert.equal(typeof gate.join, 'function');
});

test('正常：两条请求在窗口内到齐且图版名/修订一致 -> 提交完整束并记录时序', async () => {
  const gate = createConvergenceGate({ windowMs: 450 });
  const branchEvents = [];
  const started = performance.now();

  const bundle = await gate.join(
    {
      coordinates: later(60, coordEnvelope()),
      annotations: later(240, annEnvelope()),
    },
    AMBER_R3,
    { onBranch: (key, info) => branchEvents.push({ key, at: info.at, ok: info.ok }) },
  );

  assert.equal(bundle.identity.plateId, 'amber');
  assert.equal(bundle.identity.plateName, '琥珀矿带图版');
  assert.equal(bundle.identity.revision, 'R3');
  assert.ok(bundle.coordinates.features.length === 1);
  assert.ok(bundle.annotations.labels.length === 1);
  assert.ok(bundle.timings.coordinatesAt < bundle.timings.annotationsAt);
  assert.ok(bundle.timings.committedAt >= bundle.timings.annotationsAt);
  assert.ok(bundle.timings.committedAt <= 450);
  assert.ok(performance.now() - started < 500);
  assert.deepEqual(branchEvents.map((e) => e.key), ['coordinates', 'annotations']);
  assert.ok(branchEvents[0].at <= branchEvents[1].at);
});

test('边界：注名超过窗口仍未到齐 -> CONVERGENCE_TIMEOUT，且不提交', async () => {
  const gate = createConvergenceGate({ windowMs: 40 });
  await assert.rejects(
    gate.join(
      { coordinates: later(10, coordEnvelope()), annotations: never() },
      AMBER_R3,
    ),
    (error) => {
      assert.ok(error instanceof ConvergenceError);
      assert.equal(error.code, ConvergenceCode.TIMEOUT);
      assert.equal(error.details.windowMs, 40);
      return true;
    },
  );
});

test('边界：窗口极短且两条都慢 -> 超时', async () => {
  const gate = createConvergenceGate({ windowMs: 20 });
  await assert.rejects(
    gate.join(
      { coordinates: later(60, coordEnvelope()), annotations: later(80, annEnvelope()) },
      AMBER_R3,
    ),
    /CONVERGENCE_TIMEOUT|汇合窗口/,
  );
});

test('边界：坐标修订为旧编号 -> IDENTITY_MISMATCH', () => {
  assert.throws(
    () => assertSamePlateRevision(coordEnvelope({ revision: 'R0-LEGACY' }), annEnvelope(), AMBER_R3),
    (error) => error.code === ConvergenceCode.MISMATCH && /coordinates\.revision/.test(error.message + error.details.problems.join(';')),
  );
});

test('边界：注名与坐标修订彼此不一致 -> IDENTITY_MISMATCH', async () => {
  const gate = createConvergenceGate({ windowMs: 100 });
  await assert.rejects(
    gate.join(
      { coordinates: Promise.resolve(coordEnvelope()), annotations: Promise.resolve(annEnvelope({ revision: 'R9-STALE' })) },
      AMBER_R3,
    ),
    (error) => {
      assert.equal(error.code, ConvergenceCode.MISMATCH);
      assert.ok(error.details.problems.some((p) => p.includes('两份内容修订不同')));
      return true;
    },
  );
});

test('边界：响应属于另一张图版（读者选琥珀，响应是蓝）-> MISMATCH', async () => {
  const gate = createConvergenceGate({ windowMs: 100 });
  const blueR1 = { plateId: 'blue', plateName: '蓝河水系图版', revision: 'R1' };
  await assert.rejects(
    gate.join(
      {
        coordinates: Promise.resolve(coordEnvelope(blueR1)),
        annotations: Promise.resolve(annEnvelope(blueR1)),
      },
      AMBER_R3,
    ),
    (error) => {
      assert.equal(error.code, ConvergenceCode.MISMATCH);
      assert.ok(error.details.problems.some((p) => p.includes('plateId')));
      return true;
    },
  );
});

test('竞态：会话已被更新选择取代（isCurrent=false）-> SUPERSEDED', async () => {
  const gate = createConvergenceGate({ windowMs: 100 });
  await assert.rejects(
    gate.join(
      { coordinates: Promise.resolve(coordEnvelope()), annotations: Promise.resolve(annEnvelope()) },
      AMBER_R3,
      { isCurrent: () => false },
    ),
    (error) => error.code === ConvergenceCode.SUPERSEDED,
  );
});

test('边界：任一请求失败 -> REQUEST_FAILED，错误中带分支信息', async () => {
  const gate = createConvergenceGate({ windowMs: 100 });
  await assert.rejects(
    gate.join(
      {
        coordinates: Promise.reject(new Error('network down')),
        annotations: Promise.resolve(annEnvelope()),
      },
      AMBER_R3,
    ),
    (error) => {
      assert.equal(error.code, ConvergenceCode.FAILED);
      assert.equal(error.details.failures[0].key, 'coordinates');
      assert.match(error.details.failures[0].message, /network down/);
      return true;
    },
  );
});

test('边界：超时后迟到的响应不会导致提交或未处理拒绝', async () => {
  const gate = createConvergenceGate({ windowMs: 25 });
  let lateResolved = false;
  const lateAnnotations = later(90, annEnvelope()).then((v) => {
    lateResolved = true;
    return v;
  });

  await assert.rejects(
    gate.join(
      { coordinates: Promise.resolve(coordEnvelope()), annotations: lateAnnotations },
      AMBER_R3,
    ),
    (error) => error.code === ConvergenceCode.TIMEOUT,
  );

  // 等待迟到分支落地；它被 gate 内部 track 捕获，不应产生 unhandled rejection。
  await later(120);
  assert.equal(lateResolved, true);
});

test('可注入时钟：两份先到齐时超时定时器被清除', async () => {
  let timeoutRegistered = false;
  let clearedHandle = null;
  const gate = createConvergenceGate({
    windowMs: 450,
    now: () => 0,
    setTimer: (fn) => {
      timeoutRegistered = true;
      return 1;
    },
    clearTimer: (handle) => {
      clearedHandle = handle;
    },
  });

  const bundle = await gate.join(
    { coordinates: Promise.resolve(coordEnvelope()), annotations: Promise.resolve(annEnvelope()) },
    AMBER_R3,
  );
  assert.equal(bundle.identity.revision, 'R3');
  assert.equal(timeoutRegistered, true);
  assert.equal(clearedHandle, 1);
});
