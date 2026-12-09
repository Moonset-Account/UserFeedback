import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  PLATE_IDS,
  SelectionStatus,
  buildRequestPlan,
  countIssuedByPlate,
  createInitialSelectionState,
  createStore,
  selectionReducer,
  staticAddresses,
} from '../../src/core/selection.js';

test('初始状态：未选择任何图版、状态 idle、seq=0', () => {
  const state = createInitialSelectionState();
  assert.equal(state.selectedId, null);
  assert.equal(state.seq, 0);
  assert.equal(state.status, SelectionStatus.IDLE);
  assert.equal(state.bundle, null);
});

test('请求计划：空选择 => 零请求（未选图版请求数为零）', () => {
  assert.deepEqual(buildRequestPlan([]), []);
});

test('请求计划：只打开琥珀与蓝两张 => 恰好 4 条独立地址，绿为零', () => {
  const plan = buildRequestPlan(['amber', 'blue']);
  assert.equal(plan.length, 4);

  const byPlate = {};
  for (const item of plan) {
    (byPlate[item.plateId] ??= []).push(item);
  }
  assert.deepEqual(Object.keys(byPlate).sort(), ['amber', 'blue']);
  assert.equal(byPlate.amber.length, 2);
  assert.equal(byPlate.blue.length, 2);
  assert.ok(!('green' in byPlate));

  // 每张图版都是 coordinates + annotations 两条互相独立的地址。
  for (const plateId of ['amber', 'blue']) {
    const contents = byPlate[plateId].map((i) => i.content).sort();
    assert.deepEqual(contents, ['annotations', 'coordinates']);
    const urls = byPlate[plateId].map((i) => i.address);
    assert.equal(new Set(urls).size, 2);
    assert.match(urls[0], new RegExp(`/api/v1/plates/${plateId}/coordinates$`));
    assert.match(urls[1], new RegExp(`/api/v1/plates/${plateId}/annotations$`));
  }
});

test('请求计划：三张全打开 => 每张两条，共 6 条，顺序为坐标先于注名', () => {
  const plan = buildRequestPlan([...PLATE_IDS]);
  assert.equal(plan.length, 6);
  assert.deepEqual(
    plan.map((i) => `${i.plateId}:${i.content}`),
    [
      'amber:coordinates',
      'amber:annotations',
      'blue:coordinates',
      'blue:annotations',
      'green:coordinates',
      'green:annotations',
    ],
  );
});

test('请求计划：静态地址同样独立且指向 data 下的 JSON', () => {
  const plan = buildRequestPlan(['green'], staticAddresses);
  assert.equal(plan.length, 2);
  assert.equal(plan[0].address, 'data/plates/green/coordinates.json');
  assert.equal(plan[1].address, 'data/plates/green/annotations.json');
});

test('请求计划：未知图版 id 直接报错，不产生静默请求', () => {
  assert.throws(() => buildRequestPlan(['violet']), /未知图版/);
});

test('台账计数：每条记录代表一次已发出请求（累计口径，含已完成与被中止）', () => {
  // 与浏览器 UI 台账一致：每个请求一条记录，phase 会从 start 变为 end。
  const entries = [
    { plateId: 'amber', content: 'coordinates', phase: 'end', ok: true },
    { plateId: 'amber', content: 'annotations', phase: 'end', ok: true },
    { plateId: 'blue', content: 'coordinates', phase: 'end', ok: true },
    { plateId: 'blue', content: 'annotations', phase: 'end', ok: false, aborted: true },
  ];
  const counts = countIssuedByPlate(entries);
  assert.deepEqual(counts.amber, { coordinates: 1, annotations: 1, total: 2 });
  assert.deepEqual(counts.blue, { coordinates: 1, annotations: 1, total: 2 });
  assert.deepEqual(counts.green, { coordinates: 0, annotations: 0, total: 0 });

  // 竞态中被中止的请求同样是真实发出的网络访问，必须计入请求数。
  const raceEntries = [
    { plateId: 'blue', content: 'coordinates', phase: 'end', aborted: true },
    { plateId: 'blue', content: 'annotations', phase: 'end', aborted: true },
    { plateId: 'green', content: 'coordinates', phase: 'start' },
  ];
  const raceCounts = countIssuedByPlate(raceEntries);
  assert.deepEqual(raceCounts.blue, { coordinates: 1, annotations: 1, total: 2 });
  assert.deepEqual(raceCounts.green, { coordinates: 1, annotations: 0, total: 1 });
});

test('状态机：SELECT 递增 seq 并进入 loading，清空旧束', () => {
  let state = createInitialSelectionState();
  state = selectionReducer(state, { type: 'SELECT', plateId: 'amber' });
  assert.equal(state.seq, 1);
  state = selectionReducer(state, { type: 'READY', seq: 1, bundle: { identity: { revision: 'R3' } } });
  assert.equal(state.status, 'ready');
  state = selectionReducer(state, { type: 'SELECT', plateId: 'blue' });
  assert.equal(state.selectedId, 'blue');
  assert.equal(state.seq, 2);
  assert.equal(state.status, 'loading');
  assert.equal(state.bundle, null);
  assert.deepEqual(state.branches, { coordinates: null, annotations: null });
});

test('竞态防护：旧 seq 的 READY / BRANCH / ERROR 全部被忽略', () => {
  let state = selectionReducer(createInitialSelectionState(), { type: 'SELECT', plateId: 'amber' });
  assert.equal(state.seq, 1);
  state = selectionReducer(state, { type: 'SELECT', plateId: 'blue' });
  assert.equal(state.seq, 2);

  const staleReady = selectionReducer(state, { type: 'READY', seq: 1, bundle: { stale: true } });
  assert.equal(staleReady.status, 'loading');
  assert.equal(staleReady.bundle, null);

  const staleBranch = selectionReducer(state, {
    type: 'BRANCH_ARRIVED',
    seq: 1,
    key: 'coordinates',
    payload: { at: 10 },
  });
  assert.equal(staleBranch.branches.coordinates, null);

  const staleError = selectionReducer(state, { type: 'ERROR', seq: 1, error: { code: 'X' } });
  assert.equal(staleError.status, 'loading');
  assert.equal(staleError.error, null);

  // 当前 seq 的动作生效
  const currentReady = selectionReducer(state, { type: 'READY', seq: 2, bundle: { ok: true } });
  assert.equal(currentReady.status, 'ready');
  assert.deepEqual(currentReady.bundle, { ok: true });
});

test('store：订阅者按 dispatch 顺序收到状态', () => {
  const store = createStore(selectionReducer, createInitialSelectionState());
  const seen = [];
  const unsubscribe = store.subscribe((state, action) => seen.push([action.type, state.seq]));
  store.dispatch({ type: 'SELECT', plateId: 'green' });
  store.dispatch({ type: 'SELECT', plateId: 'amber' });
  assert.deepEqual(seen, [
    ['SELECT', 1],
    ['SELECT', 2],
  ]);
  assert.equal(store.getState().selectedId, 'amber');
  unsubscribe();
  store.dispatch({ type: 'RESET' });
  assert.equal(seen.length, 2);
});
