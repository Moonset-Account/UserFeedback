'use strict';

/**
 * CI fixture scheduler.
 *
 * Two executor machines, up to 12 test groups. Each test needs a warm fixture
 * on a machine to run. Fixture lifecycle per machine:
 *
 *   EMPTY --prepare(j)--> WARM(j, unused) --run(j)--> WARM(j, used)  (j clean)
 *        \                                            \> DIRTY        (j dirty)
 *   DIRTY --prepare(j)--> WARM(j, unused)             (re-initialization)
 *
 * Rules (see README.md for the full specification):
 *  - prepare(m, j): takes prep[j], occupies machine m, allowed in any fixture
 *    state (initializing an empty fixture, re-initializing a dirty one, or
 *    re-purposing a warm one that is no longer needed).
 *  - run(m, j): takes run[j], occupies machine m. Requires every predecessor
 *    of j to have finished running (release is instantaneous and uses no
 *    machine resource), and the fixture on m to be WARM(x, used) with either
 *    x === j (prepared for j) or used === true and an edge x -> j (an
 *    "adjacent" test reusing the still-warm fixture of its predecessor).
 *  - move(a, b): takes transferTime, occupies BOTH machines. Requires the
 *    fixture on a to be WARM and machine b to hold no fixture (EMPTY). The
 *    warm fixture (including its "warmed by x / used" state) moves to b.
 *  - A dirty fixture cannot run tests and cannot be moved; it must be
 *    re-initialized via prepare.
 *
 * Goal: minimize the makespan, i.e. the earliest time at which every test
 * has finished running. The returned action list is replayable and can be
 * validated independently with verifySchedule().
 */

const EMPTY = 0;
const WARM = 1;
const DIRTY = 2;

const MAX_TESTS = 12;
const MACHINE_COUNT = 2;

/* ------------------------------------------------------------------ */
/* input normalization / validation                                    */
/* ------------------------------------------------------------------ */

function checkDuration(value, name) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
    throw new TypeError(`${name} must be a finite number >= 0`);
  }
  return value;
}

function normalizeInput(input) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw new TypeError('input must be an object');
  }
  const tests = input.tests;
  if (!Array.isArray(tests)) throw new TypeError('input.tests must be an array');
  if (tests.length > MAX_TESTS) {
    throw new RangeError(`at most ${MAX_TESTS} tests are supported`);
  }
  const n = tests.length;
  const prep = new Array(n);
  const run = new Array(n);
  const dirty = new Array(n);
  for (let i = 0; i < n; i++) {
    const t = tests[i];
    if (t === null || typeof t !== 'object' || Array.isArray(t)) {
      throw new TypeError(`tests[${i}] must be an object`);
    }
    prep[i] = checkDuration(t.prep, `tests[${i}].prep`);
    run[i] = checkDuration(t.run, `tests[${i}].run`);
    dirty[i] = t.dirty === true;
  }

  const edges = input.edges === undefined ? [] : input.edges;
  if (!Array.isArray(edges)) {
    throw new TypeError('input.edges must be an array of [pred, succ] pairs');
  }
  const preds = [];
  const predMask = new Array(n).fill(0);
  for (let i = 0; i < n; i++) preds.push([]);
  for (const edge of edges) {
    if (!Array.isArray(edge) || edge.length !== 2) {
      throw new TypeError('each edge must be a [pred, succ] pair');
    }
    const a = edge[0];
    const b = edge[1];
    if (!Number.isInteger(a) || !Number.isInteger(b) || a < 0 || b < 0 || a >= n || b >= n) {
      throw new RangeError('edge endpoints must be valid test indices');
    }
    if (a === b) throw new Error('self edges are not allowed');
    if ((predMask[b] & (1 << a)) === 0) {
      predMask[b] |= 1 << a;
      preds[b].push(a);
    }
  }

  // Topological order (Kahn) + cycle detection.
  const indeg = preds.map((p) => p.length);
  const queue = [];
  for (let i = 0; i < n; i++) if (indeg[i] === 0) queue.push(i);
  const topo = [];
  while (queue.length > 0) {
    const u = queue.shift();
    topo.push(u);
    for (let v = 0; v < n; v++) {
      if ((predMask[v] & (1 << u)) !== 0) {
        indeg[v] -= 1;
        if (indeg[v] === 0) queue.push(v);
      }
    }
  }
  if (topo.length !== n) throw new Error('precedence relations contain a cycle');

  const transferTime = input.transferTime === undefined
    ? 0
    : checkDuration(input.transferTime, 'input.transferTime');

  // reuseTo[x]: bitmask of tests allowed to reuse a fixture warmed by x.
  const reuseTo = new Array(n).fill(0);
  for (let b = 0; b < n; b++) {
    for (const a of preds[b]) reuseTo[a] |= 1 << b;
  }

  return {
    n, prep, run, dirty, preds, predMask, topo, transferTime, reuseTo,
    fullMask: (1 << n) - 1,
  };
}

/* ------------------------------------------------------------------ */
/* search state helpers                                                */
/* ------------------------------------------------------------------ */

function cloneNode(node) {
  return {
    t: node.t,
    busy: [node.busy[0], node.busy[1]],
    fix: [node.fix[0], node.fix[1]],
    warmTest: [node.warmTest[0], node.warmTest[1]],
    warmUsed: [node.warmUsed[0], node.warmUsed[1]],
    done: node.done,
    running: node.running.map((e) => ({ j: e.j, m: e.m, end: e.end })),
    parent: node.parent,
    action: node.action,
    key: null,
    lb: 0,
  };
}

// Apply every run completion with end <= node.t to the state.
function normalizeEvents(node, data) {
  let i = 0;
  while (i < node.running.length) {
    const e = node.running[i];
    if (e.end <= node.t) {
      node.done |= 1 << e.j;
      if (data.dirty[e.j]) {
        node.fix[e.m] = DIRTY;
        node.warmTest[e.m] = -1;
        node.warmUsed[e.m] = false;
      } else {
        node.fix[e.m] = WARM;
        node.warmTest[e.m] = e.j;
        node.warmUsed[e.m] = true;
      }
      node.running.splice(i, 1);
      i = 0;
    } else {
      i += 1;
    }
  }
}

function isRunning(node, j) {
  for (const e of node.running) if (e.j === j) return true;
  return false;
}

// j may start running now: incomplete, not running, all predecessors done.
function isReleased(node, data, j) {
  if ((node.done & (1 << j)) !== 0) return false;
  if (isRunning(node, j)) return false;
  return (data.predMask[j] & ~node.done) === 0;
}

// A fixture may be (re-)initialized for j only if no live fixture is already
// configured for j (a duplicate warm fixture could never both be consumed).
function canPrepare(node, j) {
  if ((node.done & (1 << j)) !== 0) return false;
  if (isRunning(node, j)) return false;
  if (node.warmTest[0] === j || node.warmTest[1] === j) return false;
  return true;
}

// Canonical state key. Times are normalized relative to node.t (the future
// of a state is time-shift invariant), and the two machines are symmetric,
// so machines are ordered canonically inside the key.
function stateKey(node) {
  const t = node.t;
  const sig = (m) => [
    node.fix[m],
    node.warmTest[m],
    node.warmUsed[m] ? 1 : 0,
    Math.max(0, node.busy[m] - t),
  ];
  const s0 = sig(0);
  const s1 = sig(1);
  let first = 0;
  for (let i = 0; i < 4; i++) {
    if (s1[i] < s0[i]) { first = 1; break; }
    if (s1[i] > s0[i]) { first = 0; break; }
  }
  const name = first === 0 ? ['a', 'b'] : ['b', 'a'];
  const parts = [];
  for (const e of node.running) parts.push(`${e.j},${name[e.m]},${e.end - t}`);
  parts.sort();
  const sa = first === 0 ? s0 : s1;
  const sb = first === 0 ? s1 : s0;
  return `${node.done}|${sa.join(',')}|${sb.join(',')}|${parts.join(';')}`;
}

// Admissible lower bound on the final makespan reachable from this state:
// max of a machine-capacity bound and a precedence critical-path bound.
function lowerBound(node, data) {
  const n = data.n;
  const t = node.t;
  if (node.done === data.fullMask && node.running.length === 0) return t;
  let rem = 0;
  for (const e of node.running) rem += e.end - t;
  for (let j = 0; j < n; j++) {
    if ((node.done & (1 << j)) !== 0 || isRunning(node, j)) continue;
    rem += data.run[j];
    // j can only avoid a fresh preparation by reusing the clean fixture of a
    // non-dirty predecessor; otherwise its preparation is unavoidable work.
    const warming = node.warmTest[0] === j || node.warmTest[1] === j;
    const mayReuse = data.preds[j].some((p) => !data.dirty[p]);
    if (!warming && !mayReuse) rem += data.prep[j];
  }
  const b0 = node.busy[0];
  const b1 = node.busy[1];
  let lb = Math.max(t, b0, b1, (b0 + b1 + rem) / 2);
  const fin = new Array(n);
  for (const j of data.topo) {
    if ((node.done & (1 << j)) !== 0) { fin[j] = t; continue; }
    let runningEnd = -1;
    for (const e of node.running) if (e.j === j) { runningEnd = e.end; break; }
    if (runningEnd >= 0) { fin[j] = runningEnd; continue; }
    let s = t;
    for (const p of data.preds[j]) if (fin[p] > s) s = fin[p];
    fin[j] = s + data.run[j];
  }
  for (let j = 0; j < n; j++) if (fin[j] > lb) lb = fin[j];
  return lb;
}

/* ------------------------------------------------------------------ */
/* best-first search                                                   */
/* ------------------------------------------------------------------ */

class MinHeap {
  constructor() {
    this.items = [];
    this.prios = [];
  }

  size() {
    return this.items.length;
  }

  push(item, prio) {
    this.items.push(item);
    this.prios.push(prio);
    let i = this.items.length - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (this.prios[p] <= this.prios[i]) break;
      this.swap(i, p);
      i = p;
    }
  }

  pop() {
    const top = this.items[0];
    const lastItem = this.items.pop();
    const lastPrio = this.prios.pop();
    if (this.items.length > 0) {
      this.items[0] = lastItem;
      this.prios[0] = lastPrio;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1;
        const r = l + 1;
        let s = i;
        if (l < this.prios.length && this.prios[l] < this.prios[s]) s = l;
        if (r < this.prios.length && this.prios[r] < this.prios[s]) s = r;
        if (s === i) break;
        this.swap(i, s);
        i = s;
      }
    }
    return top;
  }

  swap(a, b) {
    const ti = this.items[a];
    this.items[a] = this.items[b];
    this.items[b] = ti;
    const tp = this.prios[a];
    this.prios[a] = this.prios[b];
    this.prios[b] = tp;
  }
}

function expand(node, data, push) {
  const t = node.t;
  const n = data.n;
  for (let m = 0; m < MACHINE_COUNT; m++) {
    if (node.busy[m] > t) continue; // machine busy
    const other = 1 - m;
    if (node.fix[m] === WARM) {
      const x = node.warmTest[m];
      // run candidates on the warm fixture
      for (let j = 0; j < n; j++) {
        if (j !== x && !(node.warmUsed[m] && (data.reuseTo[x] & (1 << j)) !== 0)) continue;
        if (!isReleased(node, data, j)) continue;
        const child = cloneNode(node);
        const end = t + data.run[j];
        child.busy[m] = end;
        child.running.push({ j, m, end });
        child.parent = node;
        child.action = { kind: 'run', machine: m, test: j, start: t, end };
        push(child);
      }
      // move the warm fixture to the other machine
      if (node.busy[other] <= t && node.fix[other] === EMPTY) {
        const child = cloneNode(node);
        const end = t + data.transferTime;
        child.busy[m] = end;
        child.busy[other] = end;
        child.fix[other] = WARM;
        child.warmTest[other] = node.warmTest[m];
        child.warmUsed[other] = node.warmUsed[m];
        child.fix[m] = EMPTY;
        child.warmTest[m] = -1;
        child.warmUsed[m] = false;
        child.parent = node;
        child.action = { kind: 'move', from: m, to: other, start: t, end };
        push(child);
      }
    }
    // (re-)initialize the fixture for some test
    for (let j = 0; j < n; j++) {
      if (!canPrepare(node, j)) continue;
      const child = cloneNode(node);
      const end = t + data.prep[j];
      child.busy[m] = end;
      child.fix[m] = WARM;
      child.warmTest[m] = j;
      child.warmUsed[m] = false;
      child.parent = node;
      child.action = { kind: 'prepare', machine: m, test: j, start: t, end };
      push(child);
    }
  }
  // idle until the next machine-release event
  let nextT = Infinity;
  for (let m = 0; m < MACHINE_COUNT; m++) {
    if (node.busy[m] > t && node.busy[m] < nextT) nextT = node.busy[m];
  }
  if (nextT !== Infinity) {
    const child = cloneNode(node);
    child.t = nextT;
    child.parent = node;
    child.action = null;
    push(child);
  }
}

function reconstructActions(node) {
  const actions = [];
  for (let cur = node; cur && cur.action; cur = cur.parent) actions.push(cur.action);
  actions.reverse();
  return actions;
}

/* ------------------------------------------------------------------ */
/* greedy upper bound (never uses moves; always a feasible schedule)   */
/* ------------------------------------------------------------------ */

function greedySchedule(data) {
  const n = data.n;
  let t = 0;
  const busy = [0, 0];
  const fix = [EMPTY, EMPTY];
  const warmTest = [-1, -1];
  const warmUsed = [false, false];
  let done = 0;
  const running = [];
  const actions = [];
  const released = (j) => (done & (1 << j)) === 0
    && !running.some((e) => e.j === j)
    && (data.predMask[j] & ~done) === 0;

  for (let iter = 0; iter < 1000000; iter++) {
    let i = 0;
    while (i < running.length) {
      if (running[i].end <= t) {
        const e = running.splice(i, 1)[0];
        done |= 1 << e.j;
        if (data.dirty[e.j]) {
          fix[e.m] = DIRTY;
          warmTest[e.m] = -1;
          warmUsed[e.m] = false;
        } else {
          fix[e.m] = WARM;
          warmTest[e.m] = e.j;
          warmUsed[e.m] = true;
        }
        i = 0;
      } else {
        i += 1;
      }
    }
    if (done === data.fullMask && running.length === 0) {
      return { makespan: t, actions };
    }
    let acted = false;
    for (let m = 0; m < MACHINE_COUNT && !acted; m++) {
      if (busy[m] > t) continue;
      if (fix[m] === WARM) {
        const x = warmTest[m];
        let pick = -1;
        for (let j = 0; j < n; j++) {
          if (!released(j)) continue;
          if (j !== x && !(warmUsed[m] && (data.reuseTo[x] & (1 << j)) !== 0)) continue;
          if (pick === -1 || data.run[j] > data.run[pick]) pick = j;
        }
        if (pick !== -1) {
          const end = t + data.run[pick];
          busy[m] = end;
          running.push({ j: pick, m, end });
          actions.push({ kind: 'run', machine: m, test: pick, start: t, end });
          acted = true;
          break;
        }
      }
      let pick = -1;
      for (let j = 0; j < n; j++) {
        if (!released(j)) continue;
        if (warmTest[0] === j || warmTest[1] === j) continue;
        if (pick === -1 || data.run[j] > data.run[pick]) pick = j;
      }
      if (pick !== -1) {
        const end = t + data.prep[pick];
        busy[m] = end;
        fix[m] = WARM;
        warmTest[m] = pick;
        warmUsed[m] = false;
        actions.push({ kind: 'prepare', machine: m, test: pick, start: t, end });
        acted = true;
        break;
      }
    }
    if (acted) continue;
    let nextT = Infinity;
    for (let m = 0; m < MACHINE_COUNT; m++) {
      if (busy[m] > t && busy[m] < nextT) nextT = busy[m];
    }
    if (nextT === Infinity) return { makespan: Infinity, actions: null };
    t = nextT;
  }
  return { makespan: Infinity, actions: null };
}

/* ------------------------------------------------------------------ */
/* public API                                                          */
/* ------------------------------------------------------------------ */

/**
 * Compute an optimal schedule.
 *
 * @param {object} input
 * @param {Array<{prep:number, run:number, dirty?:boolean}>} input.tests (<= 12)
 * @param {Array<[number, number]>} [input.edges] precedence pairs [pred, succ]
 * @param {number} [input.transferTime] fixture move duration (default 0)
 * @returns {{makespan:number, actions:Array<object>}}
 */
function schedulePipeline(input) {
  const data = normalizeInput(input);
  if (data.n === 0) return { makespan: 0, actions: [] };

  const ctx = { best: Infinity, bestActions: null };
  const greedy = greedySchedule(data);
  if (greedy.actions !== null) {
    ctx.best = greedy.makespan;
    ctx.bestActions = greedy.actions;
  }

  const heap = new MinHeap();
  const seen = new Map();
  const push = (node) => {
    normalizeEvents(node, data);
    const key = stateKey(node);
    const prev = seen.get(key);
    if (prev !== undefined && prev <= node.t) return;
    seen.set(key, node.t);
    node.key = key;
    node.lb = lowerBound(node, data);
    if (node.lb >= ctx.best) return;
    heap.push(node, node.lb);
  };

  push({
    t: 0,
    busy: [0, 0],
    fix: [EMPTY, EMPTY],
    warmTest: [-1, -1],
    warmUsed: [false, false],
    done: 0,
    running: [],
    parent: null,
    action: null,
    key: null,
    lb: 0,
  });

  while (heap.size() > 0) {
    const node = heap.pop();
    if (node.lb >= ctx.best) break; // heap is ordered: nothing better remains
    if (seen.get(node.key) < node.t) continue; // stale, dominated entry
    if (node.done === data.fullMask && node.running.length === 0) {
      ctx.best = node.t;
      ctx.bestActions = reconstructActions(node);
      continue;
    }
    expand(node, data, push);
  }

  if (ctx.bestActions === null) throw new Error('no feasible schedule exists');
  return { makespan: ctx.best, actions: ctx.bestActions };
}

/**
 * Replay a schedule and check every constraint. Returns the replayed
 * makespan (the latest run end) together with a list of violations.
 *
 * @param {object} input same shape as for schedulePipeline
 * @param {{makespan:number, actions:Array<object>}} result
 * @returns {{valid:boolean, makespan:number, errors:string[]}}
 */
function verifySchedule(input, result) {
  const data = normalizeInput(input);
  const errors = [];
  if (result === null || typeof result !== 'object' || !Array.isArray(result.actions)) {
    return { valid: false, makespan: NaN, errors: ['result must be an object with an actions array'] };
  }
  const n = data.n;
  const busy = [0, 0];
  const fix = [EMPTY, EMPTY];
  const warmTest = [-1, -1];
  const warmUsed = [false, false];
  const runEnd = new Array(n).fill(-1);
  let makespan = 0;

  const entries = result.actions.map((action, index) => ({ action, index }));
  entries.sort((a, b) => {
    const sa = a.action && typeof a.action.start === 'number' ? a.action.start : 0;
    const sb = b.action && typeof b.action.start === 'number' ? b.action.start : 0;
    return sa - sb || a.index - b.index;
  });

  const validMachine = (m) => Number.isInteger(m) && m >= 0 && m < MACHINE_COUNT;
  const validTest = (j) => Number.isInteger(j) && j >= 0 && j < n;

  for (const { action, index } of entries) {
    const where = `actions[${index}]`;
    if (action === null || typeof action !== 'object') {
      errors.push(`${where}: not an object`);
      continue;
    }
    const { kind, start, end } = action;
    if (typeof start !== 'number' || !Number.isFinite(start) || start < 0
        || typeof end !== 'number' || !Number.isFinite(end) || end < start) {
      errors.push(`${where}: invalid interval [${start}, ${end}]`);
      continue;
    }
    if (kind === 'prepare') {
      const m = action.machine;
      const j = action.test;
      if (!validMachine(m) || !validTest(j)) {
        errors.push(`${where}: invalid machine or test`);
        continue;
      }
      if (busy[m] > start) errors.push(`${where}: machine ${m} is busy until ${busy[m]}`);
      if (runEnd[j] >= 0) errors.push(`${where}: test ${j} already ran`);
      if (end - start !== data.prep[j]) {
        errors.push(`${where}: prepare duration must be ${data.prep[j]}`);
      }
      busy[m] = Math.max(busy[m], end);
      fix[m] = WARM;
      warmTest[m] = j;
      warmUsed[m] = false;
    } else if (kind === 'run') {
      const m = action.machine;
      const j = action.test;
      if (!validMachine(m) || !validTest(j)) {
        errors.push(`${where}: invalid machine or test`);
        continue;
      }
      if (busy[m] > start) errors.push(`${where}: machine ${m} is busy until ${busy[m]}`);
      if (runEnd[j] >= 0) errors.push(`${where}: test ${j} already ran`);
      if (fix[m] !== WARM) {
        errors.push(`${where}: machine ${m} does not hold a warm fixture`);
      } else {
        const x = warmTest[m];
        if (j !== x && !(warmUsed[m] && (data.reuseTo[x] & (1 << j)) !== 0)) {
          errors.push(`${where}: fixture warmed by test ${x} cannot run test ${j}`);
        }
      }
      for (const p of data.preds[j]) {
        if (runEnd[p] < 0) {
          errors.push(`${where}: predecessor ${p} of test ${j} has not run`);
        } else if (runEnd[p] > start) {
          errors.push(`${where}: predecessor ${p} finishes at ${runEnd[p]}, after start ${start}`);
        }
      }
      if (end - start !== data.run[j]) {
        errors.push(`${where}: run duration must be ${data.run[j]}`);
      }
      busy[m] = Math.max(busy[m], end);
      if (data.dirty[j]) {
        fix[m] = DIRTY;
        warmTest[m] = -1;
        warmUsed[m] = false;
      } else {
        fix[m] = WARM;
        warmTest[m] = j;
        warmUsed[m] = true;
      }
      if (runEnd[j] < 0 || end < runEnd[j]) runEnd[j] = end;
      if (end > makespan) makespan = end;
    } else if (kind === 'move') {
      const from = action.from;
      const to = action.to;
      if (!validMachine(from) || !validMachine(to) || from === to) {
        errors.push(`${where}: invalid machines`);
        continue;
      }
      if (busy[from] > start) errors.push(`${where}: machine ${from} is busy until ${busy[from]}`);
      if (busy[to] > start) errors.push(`${where}: machine ${to} is busy until ${busy[to]}`);
      if (fix[from] !== WARM) {
        errors.push(`${where}: source machine ${from} does not hold a warm fixture`);
      }
      if (fix[to] !== EMPTY) {
        errors.push(`${where}: destination machine ${to} is not empty`);
      }
      if (end - start !== data.transferTime) {
        errors.push(`${where}: move duration must be ${data.transferTime}`);
      }
      busy[from] = Math.max(busy[from], end);
      busy[to] = Math.max(busy[to], end);
      if (fix[from] === WARM && fix[to] === EMPTY) {
        fix[to] = WARM;
        warmTest[to] = warmTest[from];
        warmUsed[to] = warmUsed[from];
        fix[from] = EMPTY;
        warmTest[from] = -1;
        warmUsed[from] = false;
      }
    } else {
      errors.push(`${where}: unknown action kind ${String(kind)}`);
    }
  }

  for (let j = 0; j < n; j++) {
    if (runEnd[j] < 0) errors.push(`test ${j} never ran`);
  }
  if (result.makespan !== makespan) {
    errors.push(`reported makespan ${result.makespan} does not match replayed makespan ${makespan}`);
  }
  return { valid: errors.length === 0, makespan, errors };
}

module.exports = {
  schedulePipeline,
  verifySchedule,
  EMPTY,
  WARM,
  DIRTY,
};
