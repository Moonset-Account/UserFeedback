/**
 * 选择状态机与请求计划（纯逻辑，无 DOM / 网络依赖）。
 *
 * 关键验收点：
 *  - 每张被打开的图版恰好产生两条独立地址请求：coordinates 与 annotations；
 *  - 没有被选中（打开）的图版，请求计划为空 —— 因此请求数为零；
 *  - 每次选择递增 seq，旧会话的迟到结果/动作一律被忽略（竞态防护）。
 */

export const PLATE_IDS = Object.freeze(['amber', 'blue', 'green']);
export const CONTENT_KINDS = Object.freeze(['coordinates', 'annotations']);

export const SelectionStatus = Object.freeze({
  IDLE: 'idle',
  LOADING: 'loading',
  READY: 'ready',
  ERROR: 'error',
});

/** 生成某张图版两条独立内容地址（API 模式）。 */
export function apiAddresses(plateId) {
  return {
    catalog: '/api/v1/catalog',
    coordinates: `/api/v1/plates/${plateId}/coordinates`,
    annotations: `/api/v1/plates/${plateId}/annotations`,
    health: '/api/v1/health',
  };
}

/** 生成纯静态服务模式下的独立 JSON 地址（任何静态 HTTP 服务器均可打开）。 */
export function staticAddresses(plateId) {
  return {
    catalog: 'data/catalog.json',
    coordinates: `data/plates/${plateId}/coordinates.json`,
    annotations: `data/plates/${plateId}/annotations.json`,
  };
}

/**
 * 依据读者实际打开的图版 id 列表生成请求计划。
 * 每张图版固定两条；未出现在 selectedIds 中的图版不会有任何条目。
 *
 * @param {string[]} selectedIds 已打开（选中）的图版 id，按打开顺序
 * @param {(plateId:string)=>{coordinates:string,annotations:string}} [addressesFor]
 * @returns {Array<{plateId:string, content:'coordinates'|'annotations', address:string, group:string}>}
 */
export function buildRequestPlan(selectedIds, addressesFor = apiAddresses) {
  const plan = [];
  for (const plateId of selectedIds) {
    if (!PLATE_IDS.includes(plateId)) {
      throw new Error(`未知图版 id: ${String(plateId)}`);
    }
    const addresses = addressesFor(plateId);
    for (const content of CONTENT_KINDS) {
      plan.push({
        group: `${plateId}:${content}`,
        plateId,
        content,
        address: addresses[content],
      });
    }
  }
  return plan;
}

/**
 * 统计请求台账中每张图版「实际发出」的请求数（累计口径）。
 * UI 台账为每个发出的请求保留一条记录，生命周期中 phase 会从 start 变为 end
 * （成功 / 失败 / 中止），但记录本身即代表一次已发出的请求 —— 竞态中被中止的
 * 请求同样计入（它确实产生了网络访问，只是结果被丢弃）。
 */
export function countIssuedByPlate(entries) {
  const counts = Object.fromEntries(PLATE_IDS.map((id) => [id, { coordinates: 0, annotations: 0, total: 0 }]));
  for (const entry of entries) {
    if (!counts[entry.plateId]) continue;
    if (entry.content !== 'coordinates' && entry.content !== 'annotations') continue;
    counts[entry.plateId][entry.content] += 1;
    counts[entry.plateId].total += 1;
  }
  return counts;
}

export function createInitialSelectionState() {
  return {
    selectedId: null,
    seq: 0,
    status: SelectionStatus.IDLE,
    bundle: null,
    error: null,
    branches: { coordinates: null, annotations: null },
  };
}

/**
 * 选择状态 reducer。所有携带 seq 的动作只对当前会话生效，
 * 从而保证快速切换图版时旧响应不可能渲染到新选择上。
 */
export function selectionReducer(state, action) {
  switch (action.type) {
    case 'SELECT': {
      if (!PLATE_IDS.includes(action.plateId)) return state;
      return {
        ...state,
        selectedId: action.plateId,
        seq: state.seq + 1,
        status: SelectionStatus.LOADING,
        bundle: null,
        error: null,
        branches: { coordinates: null, annotations: null },
      };
    }
    case 'BRANCH_ARRIVED': {
      if (action.seq !== state.seq) return state;
      return { ...state, branches: { ...state.branches, [action.key]: action.payload } };
    }
    case 'READY': {
      if (action.seq !== state.seq) return state;
      return { ...state, status: SelectionStatus.READY, bundle: action.bundle, error: null };
    }
    case 'ERROR': {
      if (action.seq !== state.seq) return state;
      return { ...state, status: SelectionStatus.ERROR, error: action.error, bundle: null };
    }
    case 'RESET': {
      return { ...createInitialSelectionState(), seq: state.seq };
    }
    default:
      return state;
  }
}

/** 极简 store（订阅式），供 UI 控制器使用。 */
export function createStore(reducer, initialState) {
  let state = initialState;
  const listeners = new Set();
  return {
    getState: () => state,
    dispatch(action) {
      state = reducer(state, action);
      for (const listener of listeners) listener(state, action);
      return action;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
