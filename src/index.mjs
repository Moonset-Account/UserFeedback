// 确认输入判读库
//
// 物理模型（题目约定）：
//   面板是 rows × columns 的行列机械键矩阵。驱动某一行时，所有与该行通过“闭合键”
//   连通的行/列顶点构成一个二部连通分量，该分量里出现的每一列都会点亮。因此同一
//   分量内多个键同时闭合时，读数无法区分究竟是哪几个键闭合（矩阵“重影”）。
//
// 扫描约定：
//   - 每行按固定顺序循环扫描，每个读数对应一个时刻 t=0..T-1 的一行。
//   - 相邻两次扫描之间，至多有一个键改变状态。
//   - 同一个键按下后至少保持 holdBeats 拍（在时刻 p 按下，最早可在 p+holdBeats 释放）。
//
// 判读结论：
//   confirmed    —— 每一条可行按键轨迹都包含一次落在确认时窗内的确认键按下；
//   ambiguous    —— 同时存在“有合格确认”和“无合格确认”的可行轨迹，各给一条可复算轨迹；
//   not_confirmed —— 存在可行轨迹，但没有任何一条包含合格确认；
//   no_solution  —— 接线/读数异常或保持拍数等约束导致不存在可行轨迹（wiringFault 单独标记）。

const STATUS = Object.freeze({
  CONFIRMED: 'confirmed',
  AMBIGUOUS: 'ambiguous',
  NOT_CONFIRMED: 'not_confirmed',
  NO_SOLUTION: 'no_solution',
});

const REASON = Object.freeze({
  WIRING: 'wiring_fault_no_mask_matches_reading',
  HOLD: 'no_transition_under_hold_constraint',
});

function isNonNegInt(v) {
  return Number.isInteger(v) && v >= 0;
}

function keyId(r, c) {
  return `${r}:${c}`;
}

// 标准化并校验结构化输入；API 结构错误直接抛 TypeError，物理上不可能的读数在搜索阶段
// 以 no_solution 标记而不是抛异常。
function normalizeInput(input) {
  if (input === null || typeof input !== 'object') {
    throw new TypeError('input must be an object');
  }
  const {
    rows,
    columns,
    keys,
    confirmKey,
    readings,
    initialClosed = [],
    holdBeats = 1,
    window,
  } = input;

  if (!isNonNegInt(rows) || rows < 1) throw new TypeError('rows must be a positive integer');
  if (!isNonNegInt(columns) || columns < 1) {
    throw new TypeError('columns must be a positive integer');
  }
  if (!Array.isArray(readings)) throw new TypeError('readings must be an array');
  if (window === null || typeof window !== 'object') {
    throw new TypeError('window must be an object { start, end }');
  }
  if (!isNonNegInt(window.start) || !isNonNegInt(window.end) || window.start > window.end) {
    throw new TypeError('window.start/end must be non-negative integers with start <= end');
  }
  if (!isNonNegInt(holdBeats)) throw new TypeError('holdBeats must be a non-negative integer');

  const normKey = (k, label) => {
    if (k === null || typeof k !== 'object' || !isNonNegInt(k.row) || !isNonNegInt(k.col)) {
      throw new TypeError(`${label} must be an object { row, col } of non-negative integers`);
    }
    if (k.row >= rows || k.col >= columns) {
      throw new TypeError(`${label} (${k.row},${k.col}) is outside the ${rows}x${columns} panel`);
    }
    return { row: k.row, col: k.col };
  };

  let keyList;
  if (keys === undefined) {
    keyList = [];
    for (let r = 0; r < rows; r += 1) {
      for (let c = 0; c < columns; c += 1) keyList.push({ row: r, col: c });
    }
  } else {
    if (!Array.isArray(keys) || keys.length === 0) {
      throw new TypeError('keys must be a non-empty array of { row, col }');
    }
    keyList = keys.map((k) => normKey(k, 'keys[]'));
  }

  const indexOf = new Map();
  keyList.forEach((k, i) => {
    const id = keyId(k.row, k.col);
    if (indexOf.has(id)) throw new TypeError(`duplicate key ${id}`);
    indexOf.set(id, i);
  });

  const confirm = normKey(confirmKey, 'confirmKey');
  const confirmIndex = indexOf.get(keyId(confirm.row, confirm.col));
  if (confirmIndex === undefined) {
    throw new TypeError(`confirmKey (${confirm.row},${confirm.col}) is not among the declared keys`);
  }

  if (!Array.isArray(initialClosed)) throw new TypeError('initialClosed must be an array');
  const initialIndices = [];
  for (const k of initialClosed) {
    const nk = normKey(k, 'initialClosed[]');
    const idx = indexOf.get(keyId(nk.row, nk.col));
    if (idx === undefined) {
      throw new TypeError(`initialClosed key (${nk.row},${nk.col}) is not among the declared keys`);
    }
    initialIndices.push(idx);
  }

  // 读数标准化：每项可以是 [c0, c1, ...]（行号按扫描顺序循环）或 { row, lit: [...] }。
  const normReadings = readings.map((raw, t) => {
    let row;
    let litRaw;
    if (Array.isArray(raw)) {
      row = t % rows;
      litRaw = raw;
    } else if (raw !== null && typeof raw === 'object' && Array.isArray(raw.lit)) {
      if (!isNonNegInt(raw.row) || raw.row >= rows) {
        throw new TypeError(`readings[${t}].row must be an integer in [0, ${rows - 1}]`);
      }
      row = raw.row;
      litRaw = raw.lit;
    } else {
      throw new TypeError(`readings[${t}] must be an array of columns or { row, lit }`);
    }
    const lit = [];
    for (const c of litRaw) {
      if (!isNonNegInt(c)) {
        throw new TypeError(`readings[${t}].lit contains a non-integer column`);
      }
      lit.push(c); // 越界列保留，搜索时作为接线异常处理
    }
    return { row, lit: new Set(lit) };
  });

  return {
    rows,
    columns,
    keyList,
    indexOf,
    confirmIndex,
    initialIndices,
    holdBeats,
    window: { start: window.start, end: window.end },
    readings: normReadings,
  };
}

// 为某个闭合掩码构造二部图邻接表（行顶点 0..rows-1，列顶点 rows..rows+columns-1）。
function buildAdjacency(mask, n, keyList, rows, columns) {
  const adj = Array.from({ length: rows + columns }, () => []);
  for (let i = 0; i < n; i += 1) {
    if ((mask & (1n << BigInt(i))) !== 0n) {
      const k = keyList[i];
      const rv = k.row;
      const cv = rows + k.col;
      adj[rv].push(cv);
      adj[cv].push(rv);
    }
  }
  return adj;
}

// 驱动 row 时点亮的列：从该行沿闭合键做连通分量遍历，收集分量内所有列顶点。
export function connectedColumns(row, mask, keyList, rows, columns) {
  const adj = buildAdjacency(mask, keyList.length, keyList, rows, columns);
  const seen = new Array(rows + columns).fill(false);
  const queue = [row];
  seen[row] = true;
  const lit = new Set();
  while (queue.length) {
    const v = queue.shift();
    if (v >= rows) lit.add(v - rows);
    for (const w of adj[v]) {
      if (!seen[w]) {
        seen[w] = true;
        queue.push(w);
      }
    }
  }
  return lit;
}

function setsEqual(a, b) {
  if (a.size !== b.size) return false;
  for (const x of a) if (!b.has(x)) return false;
  return true;
}

function maskFromIndices(indices, n) {
  let mask = 0n;
  for (const i of indices) mask |= 1n << BigInt(i);
  return mask;
}

// 搜索单个时刻使用的物理状态。
function makeState(mask, pressAt) {
  const sigParts = [mask.toString(36)];
  for (const [i, p] of pressAt) sigParts.push(`${i}@${p}`);
  sigParts.sort();
  return { mask, pressAt, signature: sigParts.join('|') };
}

// 枚举从 cur 出发、在时刻 t（事件使 cur -> next 在 t 时刻生效）允许的全部后继状态。
// relaxed=true 时忽略最小保持拍数，用于区分“接线异常”与“保持拍数不满足”。
function enumerateCandidates(cur, t, n, holdBeats, relaxed) {
  const out = [];

  // 1) 无键改变
  out.push({ next: cur, event: { type: 'none' } });

  // 2) 释放一个已闭合且已满足保持拍数的键
  for (const [i, p] of cur.pressAt) {
    if (relaxed || t - p >= holdBeats) {
      const mask = cur.mask & ~(1n << BigInt(i));
      const pressAt = new Map(cur.pressAt);
      pressAt.delete(i);
      out.push({
        next: makeState(mask, pressAt),
        event: { type: 'release', keyIndex: i, time: t },
      });
    }
  }

  // 3) 按下一个当前未闭合的键（按下即完成，事件时刻为 t）
  for (let i = 0; i < n; i += 1) {
    if ((cur.mask & (1n << BigInt(i))) === 0n) {
      const mask = cur.mask | (1n << BigInt(i));
      const pressAt = new Map(cur.pressAt);
      pressAt.set(i, t);
      out.push({
        next: makeState(mask, pressAt),
        event: { type: 'press', keyIndex: i, time: t },
      });
    }
  }
  return out;
}

// 一次完整搜索。返回 { feasible, endNodes, parents, states, firstBad }。
// firstBad 给出第一个无法匹配读数的时刻（接线异常诊断用）。
function runSearch(cfg, relaxed) {
  const {
    rows, columns, keyList, readings, initialIndices, holdBeats,
    confirmIndex, window,
  } = cfg;
  const n = keyList.length;
  const T = readings.length;

  const initialMask = maskFromIndices(initialIndices, n);
  // 开始时已知闭合的键视为此前已按下，可在任意时刻释放（保持拍数无法追溯）。
  const initialPressAt = new Map(initialIndices.map((i) => [i, -Infinity]));
  const initial = makeState(initialMask, initialPressAt);

  const states = new Map(); // signature -> state
  states.set(initial.signature, initial);
  // 父边表：nodeKey -> Map<源标记 q, { prevKey, event }>。
  // 同一 (时刻,物理状态,目标标记) 可能由不同源标记到达，必须分别记录，
  // 重建时才能选出一条标记自洽（源标记 <= 目标标记）的完整链路。
  const parents = new Map();
  // 节点键包含确认标记 q，保证同一物理状态下“有/无确认”两条路径互不覆盖。
  const nodeKey = (t, sig, q) => `${t}#${q}#${sig}`;

  // 前沿：signature -> Set<0|1>
  let frontier = new Map([[initial.signature, new Set([0])]]);
  let firstBad = null;

  for (let t = 0; t < T; t += 1) {
    const reading = readings[t];
    const nextFrontier = new Map();
    const adjCache = new Map();

    const matchesReading = (state) => {
      let lit = adjCache.get(state.mask);
      if (lit === undefined) {
        // 越界列读数任何掩码都无法产生
        for (const c of reading.lit) {
          if (c >= columns) return false;
        }
        lit = connectedColumns(reading.row, state.mask, keyList, rows, columns);
        adjCache.set(state.mask, lit);
      }
      return setsEqual(lit, reading.lit);
    };

    for (const [sig, qs] of frontier) {
      const cur = states.get(sig);
      const candidates = enumerateCandidates(cur, t, n, holdBeats, relaxed);
      for (const { next, event } of candidates) {
        if (!states.has(next.signature)) states.set(next.signature, next);
        if (!matchesReading(next)) continue;

        const isConfirmPress = event.type === 'press' && event.keyIndex === confirmIndex;
        const inWindow = event.time >= window.start && event.time <= window.end;
        const addQ = isConfirmPress && inWindow ? 1 : 0;

        for (const q of qs) {
          const nq = q === 1 || addQ === 1 ? 1 : 0;
          let bucket = nextFrontier.get(next.signature);
          if (bucket === undefined) {
            bucket = new Set();
            nextFrontier.set(next.signature, bucket);
          }
          const key = nodeKey(t + 1, next.signature, nq);
          let pmap = parents.get(key);
          if (pmap === undefined) {
            pmap = new Map();
            parents.set(key, pmap);
          }
          if (!pmap.has(q)) {
            pmap.set(q, { prevKey: nodeKey(t, sig, q), event });
          }
          bucket.add(nq);
        }
      }
    }

    if (nextFrontier.size === 0) {
      firstBad = t;
      return { feasible: false, endNodes: [], parents, states, firstBad };
    }
    frontier = nextFrontier;
  }

  const endNodes = [];
  for (const [sig, qs] of frontier) {
    for (const q of qs) endNodes.push({ sig, q, key: nodeKey(T, sig, q) });
  }
  return { feasible: true, endNodes, parents, states, firstBad: null };
}

// 节点键格式 `${t}#${q}#${signature}`，signature 内不含 '# '。
function parseNodeKey(key) {
  const first = key.indexOf('#');
  const second = key.indexOf('#', first + 1);
  return {
    t: Number(key.slice(0, first)),
    q: Number(key.slice(first + 1, second)),
    sig: key.slice(second + 1),
  };
}

// 沿父边重建一条完整轨迹，并把内部 keyIndex 还原为 { row, col }。
function reconstruct(endKey, search, cfg) {
  const { parents, states } = search;
  const { keyList, rows, columns, confirmIndex, readings } = cfg;
  const T = readings.length;

  const events = new Array(T);
  const sigChain = new Array(T + 1);
  let key = endKey;
  for (let t = T; t >= 1; t -= 1) {
    const target = parseNodeKey(key);
    const pmap = parents.get(key);
    if (!pmap) throw new Error(`internal: missing parent links at ${key}`);
    // 目标标记为 0 时只能走源标记 0；目标标记为 1 时优先源 1、否则源 0。
    const sourceQ = target.q === 1 && pmap.has(1) ? 1 : 0;
    const link = pmap.get(sourceQ);
    if (!link) throw new Error(`internal: no self-consistent parent at ${key}`);
    const at = t - 1;
    let event = link.event;
    if (event.type !== 'none') {
      const k = keyList[event.keyIndex];
      event = {
        type: event.type,
        time: event.time,
        key: { row: k.row, col: k.col },
        isConfirmKey: event.keyIndex === confirmIndex,
      };
    }
    events[at] = event;
    sigChain[t] = target.sig;
    key = link.prevKey;
  }
  sigChain[0] = parseNodeKey(key).sig;

  const statesOut = sigChain.map((sig, t) => {
    const st = states.get(sig);
    const closed = [...st.pressAt.keys()]
      .map((i) => ({ row: keyList[i].row, col: keyList[i].col }))
      .sort((a, b) => a.row - b.row || a.col - b.col);
    return { time: t, closed };
  });

  const confirmPresses = events
    .filter((e) => e.type === 'press' && e.isConfirmKey)
    .map((e) => e.time);
  const qualifying = confirmPresses.filter(
    (p) => p >= cfg.window.start && p <= cfg.window.end,
  );

  return {
    events,
    states: statesOut,
    confirmPressTimes: confirmPresses,
    qualifyingConfirmPressTimes: qualifying,
    hasQualifyingConfirmation: qualifying.length > 0,
    panel: { rows, columns },
    window: { ...cfg.window },
  };
}

function noSolution(cfg, strictSearch) {
  // 再跑一次忽略保持拍数的松弛搜索，判断读数本身是否存在任何掩码可匹配。
  const relaxed = runSearch(cfg, true);
  let reason;
  let wiringFault;
  let atTime = strictSearch.firstBad;
  if (relaxed.feasible) {
    reason = REASON.HOLD;
    wiringFault = false;
  } else {
    reason = REASON.WIRING;
    wiringFault = true;
    atTime = relaxed.firstBad;
  }
  const result = {
    status: STATUS.NO_SOLUTION,
    wiringFault,
    reason,
    atTime,
    feasibleTrajectoryCount: 0,
  };
  return result;
}

// 独立复算：不依赖搜索内部结构，直接按物理规则核对一条轨迹。
// 返回 { valid, errors }，供调用方验证库给出的轨迹确实可复算。
export function verifyTrajectory(trajectory, input) {
  const cfg = normalizeInput(input);
  const { rows, columns, keyList, indexOf, readings, holdBeats, window } = cfg;
  const errors = [];
  const T = readings.length;

  if (!trajectory || typeof trajectory !== 'object') {
    return { valid: false, errors: ['trajectory must be an object'] };
  }
  if (!Array.isArray(trajectory.events) || trajectory.events.length !== T) {
    errors.push(`events must be an array of length ${T}`);
  }
  if (!Array.isArray(trajectory.states) || trajectory.states.length !== T + 1) {
    errors.push(`states must be an array of length ${T + 1}`);
  }
  if (errors.length) return { valid: false, errors };

  const closed = new Set(cfg.initialIndices);
  const pressTime = new Map(cfg.initialIndices.map((i) => [i, -Infinity]));
  const declared = new Set(indexOf.values());

  for (let t = 0; t < T; t += 1) {
    // 1) 状态快照与事件一致性
    const snap = trajectory.states[t];
    const snapSet = new Set(
      snap.closed
        .map((k) => indexOf.get(keyId(k.row, k.col)))
        .filter((i) => i !== undefined),
    );
    if (snapSet.size !== snap.closed.length) errors.push(`state[${t}] contains undeclared key`);
    if (![...closed].every((i) => snapSet.has(i)) || ![...snapSet].every((i) => closed.has(i))) {
      errors.push(`state[${t}] snapshot does not match simulated closed set`);
    }

    const ev = trajectory.events[t];
    if (ev.type === 'press') {
      const i = indexOf.get(keyId(ev.key.row, ev.key.col));
      if (i === undefined || !declared.has(i)) {
        errors.push(`event[${t}] presses undeclared key`);
      } else if (closed.has(i)) {
        errors.push(`event[${t}] presses already-closed key ${ev.key.row},${ev.key.col}`);
      } else {
        closed.add(i);
        pressTime.set(i, t);
      }
    } else if (ev.type === 'release') {
      const i = indexOf.get(keyId(ev.key.row, ev.key.col));
      if (i === undefined || !closed.has(i)) {
        errors.push(`event[${t}] releases key that is not closed`);
      } else {
        if (t - pressTime.get(i) < holdBeats) {
          errors.push(
            `event[${t}] releases key after only ${t - pressTime.get(i)} beats (< holdBeats=${holdBeats})`,
          );
        }
        closed.delete(i);
        pressTime.delete(i);
      }
    } else if (ev.type !== 'none') {
      errors.push(`event[${t}] has unknown type ${ev.type}`);
    }

    // 2) 每拍至多一个改变：events 本身每拍至多一个事件，天然满足；再核对末端快照
    const endSnap = trajectory.states[t + 1];
    const endSet = new Set(
      endSnap.closed.map((k) => indexOf.get(keyId(k.row, k.col))).filter((i) => i !== undefined),
    );
    if (![...closed].every((i) => endSet.has(i)) || ![...endSet].every((i) => closed.has(i))) {
      errors.push(`state[${t + 1}] snapshot does not match state after event[${t}]`);
    }

    // 3) 读数核对：连通分量点亮列
    const mask = maskFromIndices([...closed], keyList.length);
    const lit = connectedColumns(readings[t].row, mask, keyList, rows, columns);
    if (!setsEqual(lit, readings[t].lit)) {
      errors.push(`reading[${t}] not reproduced by trajectory state`);
    }
  }

  // 4) 合格确认声明核对
  const qualifying = trajectory.events
    .filter(
      (e) => e.type === 'press'
        && e.isConfirmKey
        && e.time >= window.start
        && e.time <= window.end,
    )
    .map((e) => e.time);
  const declaredQ = [...(trajectory.qualifyingConfirmPressTimes || [])].sort((a, b) => a - b);
  if (JSON.stringify(qualifying.sort((a, b) => a - b)) !== JSON.stringify(declaredQ)) {
    errors.push('qualifyingConfirmPressTimes does not match independently recomputed events');
  }
  const hasQ = qualifying.length > 0;
  if (hasQ !== !!trajectory.hasQualifyingConfirmation) {
    errors.push('hasQualifyingConfirmation flag inconsistent with recomputed events');
  }

  return { valid: errors.length === 0, errors, hasQualifyingConfirmation: hasQ };
}

// 主入口：解释确认输入。
export function interpretConfirmation(input) {
  const cfg = normalizeInput(input);

  if (cfg.readings.length === 0) {
    // 没有任何观测：唯一可行轨迹是空轨迹，且不可能包含确认。
    const empty = {
      events: [],
      states: [{
        time: 0,
        closed: cfg.initialIndices.map((i) => ({ ...cfg.keyList[i] })),
      }],
      confirmPressTimes: [],
      qualifyingConfirmPressTimes: [],
      hasQualifyingConfirmation: false,
      panel: { rows: cfg.rows, columns: cfg.columns },
      window: { ...cfg.window },
    };
    return {
      status: STATUS.NOT_CONFIRMED,
      wiringFault: false,
      feasibleTrajectoryCount: 1,
      witnesses: { withConfirmation: null, withoutConfirmation: empty },
    };
  }

  const strict = runSearch(cfg, false);
  if (!strict.feasible) {
    return noSolution(cfg, strict);
  }

  const withNode = strict.endNodes.find((e) => e.q === 1);
  const withoutNode = strict.endNodes.find((e) => e.q === 0);

  const base = {
    wiringFault: false,
    feasibleTrajectoryCount: strict.endNodes.length,
  };

  if (withNode && !withoutNode) {
    return {
      ...base,
      status: STATUS.CONFIRMED,
      witnesses: {
        withConfirmation: reconstruct(withNode.key, strict, cfg),
        withoutConfirmation: null,
      },
    };
  }
  if (!withNode && withoutNode) {
    return {
      ...base,
      status: STATUS.NOT_CONFIRMED,
      witnesses: {
        withConfirmation: null,
        withoutConfirmation: reconstruct(withoutNode.key, strict, cfg),
      },
    };
  }
  return {
    ...base,
    status: STATUS.AMBIGUOUS,
    witnesses: {
      withConfirmation: reconstruct(withNode.key, strict, cfg),
      withoutConfirmation: reconstruct(withoutNode.key, strict, cfg),
    },
  };
}

export { STATUS as INTERPRETATION_STATUS, REASON as NO_SOLUTION_REASON };
