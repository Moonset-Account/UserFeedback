import { RESOURCE_KINDS, KIND_IDS } from './config.js';

export function planWaves(totalItems, maxPerWave) {
  if (!Number.isInteger(totalItems) || totalItems < 0) {
    throw new Error('项目总数必须是非负整数');
  }
  if (!Number.isInteger(maxPerWave) || maxPerWave <= 0) {
    throw new Error('每波上限必须是正整数');
  }
  const waves = [];
  let remaining = totalItems;
  let waveNo = 1;
  while (remaining > 0) {
    const take = Math.min(maxPerWave, remaining);
    waves.push({
      wave: waveNo,
      startIndex: totalItems - remaining,
      itemCount: take,
      isHalfWave: take < maxPerWave,
    });
    remaining -= take;
    waveNo += 1;
  }
  return waves;
}

/** 第 i 个项目（0 基）固定轮转到底图 / 图例 / 标尺中的一类 */
export function kindOfItem(index) {
  return KIND_IDS[((index % KIND_IDS.length) + KIND_IDS.length) % KIND_IDS.length];
}

/**
 * 为某一波构造两个环境各自的请求任务。
 * 同一波内主文档与线程请求同样的地址（同 URL、各自独立的真实响应）。
 * waveToken 保证不同波之间都是全新的网络响应，而非缓存复用。
 */
export function buildWaveJobs(waveNo, startIndex, itemCount) {
  const token = `wave=${waveNo}&t=${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const shared = [];
  for (let offset = 0; offset < itemCount; offset += 1) {
    const itemIndex = startIndex + offset;
    const kind = kindOfItem(itemIndex);
    const def = RESOURCE_KINDS.find((k) => k.id === kind);
    shared.push({
      itemIndex,
      kind,
      label: def.label,
      url: `${new URL(def.file, location.href).href}?${token}&item=${itemIndex}`,
    });
  }
  return {
    main: shared.map((j) => ({ ...j })),
    worker: shared.map((j) => ({ ...j })),
  };
}

export function normalizeEntry(entry, kind, context, wave) {
  return {
    context,
    wave,
    kind,
    name: entry.name,
    startTime: entry.startTime,
    duration: entry.duration,
    transferSize: entry.transferSize,
    encodedBodySize: entry.encodedBodySize,
    decodedBodySize: entry.decodedBodySize,
    responseStatus:
      typeof entry.responseStatus === 'number' ? entry.responseStatus : 0,
  };
}

export async function safeFetch(url) {
  // 404/500 同样是真实响应并产生计时条目；只有网络层彻底失败才拒绝。
  try {
    const res = await fetch(url, { cache: 'no-store' });
    await res.arrayBuffer();
    return { ok: true, status: res.status };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}
