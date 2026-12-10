// 一轮“三控件并发读”的纯逻辑模型：不碰 DOM，可在 Node 测试中直接复用。
// 负责三件事：
//   1) 固定原请求次序（各控件的 ordinal/requestIndex）；
//   2) 记录每个控件的回包先后，但不让它影响装配次序；
//   3) 换卷后把旧代结果判为作废，并提供逐字节比对结论。

export const WINDOWS = [
  { key: 'preview', name: '预览层', start: 1024, end: 3072, ordinal: 1 },
  { key: 'lens', name: '放大镜', start: 2048, end: 4096, ordinal: 2 },
  { key: 'strip', name: '缩略条', start: 1024, end: 2048, ordinal: 3 },
];

export const UI_PAGE_SIZE = 1024;

export function createRun({ token, volume, generation }) {
  return {
    token,
    volume,
    generation,
    entries: WINDOWS.map((view) => ({ view, state: 'pending', result: null, error: null })),
    assembled: [],
    mismatches: 0,
    orderOk: false,
    stats: null,
  };
}

/**
 * 记录一个控件的回包。返回 'done' | 'stale' | 'mismatch'。
 * 判定只依赖结果自带的数据，不依赖界面状态。
 */
export function settleEntry(run, index, result) {
  const entry = run.entries[index];
  if (!entry) throw new RangeError('index 越界');
  if (result.volumeId !== run.volume || result.generation !== run.generation) {
    entry.state = 'stale';
    entry.result = result;
    return 'stale';
  }
  if (result.requestIndex !== WINDOWS[index].ordinal - 1) {
    entry.state = 'mismatch';
    entry.result = result;
    return 'mismatch';
  }
  if (result.start !== WINDOWS[index].start || result.end !== WINDOWS[index].end) {
    entry.state = 'mismatch';
    entry.result = result;
    return 'mismatch';
  }
  entry.state = 'done';
  entry.result = result;
  return 'done';
}

/**
 * 收尾：装配只能按 requestIndex；换卷导致的作废不计入装配。
 * expectedFor(result) 返回该区间应有的字节，用于逐字节比对。
 */
export function finalizeRun(run, expectedFor) {
  const done = run.entries.filter((e) => e.state === 'done');
  const stale = run.entries.filter((e) => e.state === 'stale');
  const mismatched = run.entries.filter((e) => e.state === 'mismatch');
  run.stats = run.stats ?? null;

  run.assembled = done
    .map((e) => e.result)
    .sort((a, b) => a.requestIndex - b.requestIndex);

  run.orderOk =
    done.length === WINDOWS.length &&
    mismatched.length === 0 &&
    run.assembled.every((r, i) => r.requestIndex === i) &&
    run.assembled.every((r, i) => r.start === WINDOWS[i].start && r.end === WINDOWS[i].end);

  run.mismatches = mismatched.length;
  for (const r of run.assembled) {
    const expected = expectedFor(r);
    if (!expected) {
      run.mismatches += 1;
      continue;
    }
    if (expected.byteLength !== r.bytes.byteLength) {
      run.mismatches += 1;
      continue;
    }
    for (let i = 0; i < expected.byteLength; i += 1) {
      if (expected[i] !== r.bytes[i]) {
        run.mismatches += 1;
        break;
      }
    }
  }

  return { run, doneCount: done.length, staleCount: stale.length, mismatchedCount: mismatched.length };
}

/** 回包次序（按 settledIndex）与装配次序（按 requestIndex）分开返回，便于展示对比。 */
export function orderingOf(run) {
  const arrival = run.entries
    .filter((e) => e.state === 'done' || e.state === 'stale')
    .map((e) => e.result)
    .sort((a, b) => a.settledIndex - b.settledIndex);
  return {
    arrival: arrival.map((r) => r.requestIndex),
    assembled: run.assembled.map((r) => r.requestIndex),
  };
}
