// 录音台/剪辑台核心状态机：不依赖 DOM，可用 Node 直接做真实断言。
//
// 题面约束：
// 1. 概览块 = 4096 帧 / 正文 512 字节（左右各 256 字节）。
//    精细块 = 1024 帧 / 正文 2048 字节（左右各 1024 字节）。
// 2. 两个视口可各自独立缩放、平移；区间一律左闭右开。
// 3. 每个视口只绘制“游标所在的那一个块”，不混拼相邻块。
// 4. 游标恰在块末端（如 4096）时归入新块。
// 5. 迟到的旧请求不得覆盖当前分辨率（慢网络下的回退问题）。
// 6. 同一块被重复请求时去重：瀑布中每块只有一条。
// 7. 冷会话预算：仅概览 ≤ 1024 字节；两个粗块 + 三个精细块 ≤ 7168 字节。

export const RESOLUTIONS = Object.freeze({
  coarse: Object.freeze({
    id: 'coarse',
    label: '概览',
    blockFrames: 4096,
    bodyBytes: 512,
    channelBytes: 256,
    framesPerByte: 16,
  }),
  fine: Object.freeze({
    id: 'fine',
    label: '精细',
    blockFrames: 1024,
    bodyBytes: 2048,
    channelBytes: 1024,
    framesPerByte: 1,
  }),
});

export const BUDGETS = Object.freeze({
  overviewBodyBytes: 1024,
  sessionBodyBytes: 7168,
});

export function blockInterval(index, blockFrames) {
  return [index * blockFrames, (index + 1) * blockFrames];
}

// 左闭右开：块末端那一帧属于下一个块。
export function blockIndexAt(frame, blockFrames) {
  if (!Number.isFinite(frame)) throw new TypeError('游标位置必须是有限数字');
  if (frame < 0) throw new RangeError('游标位置不能为负');
  return Math.floor(frame / blockFrames);
}

// 与左闭右开区间 [start, end) 相交的块序号（含端点序号）。
export function blocksIntersecting(start, end, blockFrames) {
  if (!Number.isInteger(start) || !Number.isInteger(end) || end <= start) return [];
  const first = Math.floor(start / blockFrames);
  const last = Math.ceil(end / blockFrames) - 1;
  const out = [];
  for (let i = first; i <= last; i += 1) out.push(i);
  return out;
}

export function keyFor(resolution, index) {
  return `${resolution}#${index}`;
}

export function parseKey(key) {
  const m = /^(coarse|fine)#(\d+)$/.exec(String(key));
  if (!m) throw new TypeError(`非法块键：${key}`);
  return { resolution: m[1], index: Number(m[2]) };
}

function normalizeResolution(value, where) {
  if (!Object.prototype.hasOwnProperty.call(RESOLUTIONS, value)) {
    throw new TypeError(`${where} 的分辨率必须是 coarse 或 fine，收到 ${JSON.stringify(value)}`);
  }
  return value;
}

function normalizeInterval(interval, where) {
  if (!Array.isArray(interval) || interval.length !== 2) {
    throw new TypeError(`${where} 的区间必须是 [start, end)`);
  }
  const [start, end] = interval;
  if (!Number.isInteger(start) || !Number.isInteger(end)) {
    throw new TypeError(`${where} 的区间端点必须是整数帧`);
  }
  if (start < 0) throw new RangeError(`${where} 的区间起点不能为负`);
  if (end <= start) throw new RangeError(`${where} 的区间必须满足 start < end`);
  return [start, end];
}

// 视口当前块：游标所在块；游标落在覆盖区间之外时夹到区间端点，
// 保证视口始终展示自己覆盖范围内的一帧。区间右开，故夹到 end - 1。
export function currentBlockIndex(frame, interval, blockFrames) {
  const [start, end] = interval;
  const clamped = Math.min(Math.max(frame, start), end - 1);
  return blockIndexAt(clamped, blockFrames);
}

export function createDesk(options = {}) {
  const loader = options.loader;
  if (typeof loader !== 'function') throw new TypeError('createDesk 需要 loader(resolution, index) 函数');

  const startFrame = options.startFrame ?? 4096;
  if (!Number.isInteger(startFrame) || startFrame < 0) {
    throw new TypeError('startFrame 必须是非负整数');
  }

  const initialViewports = options.viewports;
  if (!Array.isArray(initialViewports) || initialViewports.length !== 2) {
    throw new TypeError('createDesk 需要恰好两个初始视口');
  }

  const blocks = new Map(); // key -> 已到达的块
  const inflight = new Map(); // key -> 在途 Promise
  const listeners = new Set();

  const stats = {
    bodyBytes: 0,
    requests: [], // 瀑布：每块只一条
    duplicateSuppressed: 0,
    staleIgnored: 0,
  };

  let frame = startFrame;

  const viewports = initialViewports.map((raw, i) => {
    if (!raw || typeof raw.id !== 'string' || raw.id.length === 0) {
      throw new TypeError(`第 ${i + 1} 个视口缺少 id`);
    }
    return {
      id: raw.id,
      resolution: normalizeResolution(raw.resolution, `视口 ${raw.id}`),
      interval: normalizeInterval(raw.interval, `视口 ${raw.id}`),
      version: 0,
      status: 'loading',
      currentKey: null,
      currentIndex: null,
      error: null,
      loaded: new Map(),
    };
  });
  if (viewports[0].id === viewports[1].id) throw new TypeError('两个视口的 id 必须不同');

  function requestBlock(resolution, index) {
    const key = keyFor(resolution, index);
    if (blocks.has(key)) return { promise: Promise.resolve(blocks.get(key)), fresh: false };
    if (inflight.has(key)) {
      stats.duplicateSuppressed += 1;
      return { promise: inflight.get(key), fresh: false };
    }
    const entry = { key, resolution, index, bytes: RESOLUTIONS[resolution].bodyBytes };
    stats.requests.push(entry);
    const promise = Promise.resolve()
      .then(() => loader(resolution, index))
      .then(
        (block) => {
          if (!block || block.key !== key) {
            throw new Error(`数据源返回的块与请求不符：期望 ${key}`);
          }
          if (block.body.length !== RESOLUTIONS[resolution].bodyBytes) {
            throw new Error(`块 ${key} 的正文长度应为 ${RESOLUTIONS[resolution].bodyBytes} 字节`);
          }
          blocks.set(key, block);
          stats.bodyBytes += block.body.length;
          inflight.delete(key);
          return block;
        },
        (error) => {
          inflight.delete(key);
          throw error;
        },
      );
    inflight.set(key, promise);
    return { promise, fresh: true };
  }

  // 每个视口加载与自己覆盖区间相交的块（区间左闭右开），跨视口去重；
  // 只绘制“当前块”：游标所在块，游标在区间外时取区间端点所在块。
  // 一次原子配置只产生一个版本；旧版本的响应迟到时被丢弃。
  function refreshViewport(vp) {
    const spec = RESOLUTIONS[vp.resolution];
    vp.version += 1;
    const version = vp.version;
    vp.loaded = new Map();
    vp.currentIndex = currentBlockIndex(frame, vp.interval, spec.blockFrames);
    vp.currentKey = keyFor(vp.resolution, vp.currentIndex);
    vp.status = 'loading';
    vp.error = null;

    const wanted = blocksIntersecting(vp.interval[0], vp.interval[1], spec.blockFrames);
    if (!wanted.includes(vp.currentIndex)) wanted.push(vp.currentIndex);

    let sawFresh = false;
    const pending = wanted.map((index) => {
      const req = requestBlock(vp.resolution, index);
      if (req.fresh) sawFresh = true;
      const key = keyFor(vp.resolution, index);
      return req.promise.then(
        (block) => {
          if (vp.version === version) vp.loaded.set(key, block);
        },
        (error) => {
          if (vp.version !== version) return;
          vp.status = 'error';
          vp.error = String(error && error.message ? error.message : error);
        },
      );
    });

    Promise.all(pending).then(() => {
      if (vp.version !== version) {
        // 旧批次迟到：只影响自己，绝不覆盖当前画面。
        if (sawFresh) stats.staleIgnored += 1;
        emit();
        return;
      }
      if (vp.status !== 'error') vp.status = 'settled';
      emit();
    });
  }

  function findViewport(id) {
    const vp = viewports.find((candidate) => candidate.id === id);
    if (!vp) throw new Error(`未知视口：${id}`);
    return vp;
  }

  function emit() {
    for (const listener of [...listeners]) listener();
  }

  function snapshotViewport(vp) {
    const current = vp.loaded.get(vp.currentKey) ?? null;
    return {
      id: vp.id,
      resolution: vp.resolution,
      resolutionLabel: RESOLUTIONS[vp.resolution].label,
      blockFrames: RESOLUTIONS[vp.resolution].blockFrames,
      interval: [vp.interval[0], vp.interval[1]],
      status: vp.status,
      currentKey: vp.currentKey,
      currentIndex: vp.currentIndex,
      loadedKeys: [...vp.loaded.keys()],
      blockInterval: current ? [current.interval[0], current.interval[1]] : null,
      left: current ? current.left : null,
      right: current ? current.right : null,
      error: vp.error,
    };
  }

  const desk = {
    get frame() {
      return frame;
    },

    getState() {
      return {
        frame,
        viewports: viewports.map(snapshotViewport),
        stats: {
          bodyBytes: stats.bodyBytes,
          requestCount: stats.requests.length,
          requestKeys: stats.requests.map((entry) => entry.key),
          requestBytes: stats.requests.map((entry) => entry.bytes),
          duplicateSuppressed: stats.duplicateSuppressed,
          staleIgnored: stats.staleIgnored,
        },
      };
    },

    // 该视口当前块（若尚未到达则为 null）。
    blockFor(id) {
      const vp = findViewport(id);
      return vp.loaded.get(vp.currentKey) ?? null;
    },

    // 该视口覆盖区间内已加载的块，按帧序排列。
    loadedBlocks(id) {
      const vp = findViewport(id);
      return [...vp.loaded.values()].sort((a, b) => a.interval[0] - b.interval[0]);
    },

    isSettled() {
      return viewports.every((vp) => vp.status !== 'loading');
    },

    whenSettled() {
      if (desk.isSettled()) return Promise.resolve();
      return new Promise((resolve) => {
        const check = () => {
          if (desk.isSettled()) {
            listeners.delete(check);
            resolve();
          }
        };
        listeners.add(check);
      });
    },

    // 单个视口停稳（另一个视口的数据仍可能在途）。
    whenViewportSettled(id) {
      const vp = findViewport(id);
      if (vp.status !== 'loading') return Promise.resolve();
      return new Promise((resolve) => {
        const check = () => {
          if (vp.status !== 'loading') {
            listeners.delete(check);
            resolve();
          }
        };
        listeners.add(check);
      });
    },

    subscribe(listener) {
      if (typeof listener !== 'function') throw new TypeError('subscribe 需要函数');
      listeners.add(listener);
      return () => listeners.delete(listener);
    },

    setFrame(next) {
      if (!Number.isInteger(next) || next < 0) throw new TypeError('游标位置必须是非负整数');
      if (next === frame) return;
      frame = next;
      for (const vp of viewports) refreshViewport(vp);
      emit();
    },

    // 分辨率与区间一起原子修改，避免中间态产生多余请求。
    configureViewport(id, config = {}) {
      const vp = findViewport(id);
      const resolution = config.resolution === undefined
        ? vp.resolution
        : normalizeResolution(config.resolution, `视口 ${id}`);
      const interval = config.interval === undefined
        ? vp.interval
        : normalizeInterval(config.interval, `视口 ${id}`);
      if (vp.resolution === resolution && vp.interval[0] === interval[0] && vp.interval[1] === interval[1]) {
        return;
      }
      vp.resolution = resolution;
      vp.interval = interval;
      refreshViewport(vp);
      emit();
    },

    setResolution(id, resolution) {
      desk.configureViewport(id, { resolution });
    },

    setInterval(id, start, end) {
      desk.configureViewport(id, { interval: [start, end] });
    },

    // 两个视口各自平移，互不影响（方向相反时也各自保持自己的读数）。
    pan(id, deltaFrames) {
      if (!Number.isInteger(deltaFrames)) throw new TypeError('平移量必须是整数帧');
      const vp = findViewport(id);
      const width = vp.interval[1] - vp.interval[0];
      const start = Math.max(0, vp.interval[0] + deltaFrames);
      desk.configureViewport(id, { interval: [start, start + width] });
    },
  };

  for (const vp of viewports) refreshViewport(vp);
  return desk;
}
