/*
 * 后台工作线程：每一波由主文档新建，独立请求该波分到的资源。
 * 它拥有独立的 PerformanceResourceTiming 集合（主文档的
 * performance.getEntriesByType 看不到这些条目），因此由线程自己
 * 采集计时条目并通过 postMessage 回传，保证两个环境的真实响应
 * 都能计入分类总次数与解码字节。
 */
function normalize(entry, kind, context, wave) {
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

async function safeFetch(url) {
  // 404/500 同样会产生真实响应并产生计时条目；只有网络层彻底失败才拒绝。
  try {
    const res = await fetch(url, { cache: 'no-store' });
    await res.arrayBuffer();
    return { ok: true, status: res.status };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

self.onmessage = async (event) => {
  const { wave, jobs, missingKinds = [] } = event.data;
  const missing = new Set(missingKinds);
  const before = new Set(performance.getEntriesByType('resource').map((e) => e.name));

  const results = [];
  for (const job of jobs) {
    const url = missing.has(job.kind) ? `${job.url}&missing=1` : job.url;
    // eslint-disable-next-line no-await-in-loop
    const r = await safeFetch(url);
    results.push({ kind: job.kind, url, ...r });
  }

  // 只取本波新产生的条目：404 边界地址是原地址加参数后的变体，
  // 因此用「实际请求 URL → 类别」映射做精确匹配，避免串波。
  const all = performance.getEntriesByType('resource');
  const urlByKind = new Map(results.map((r) => [r.url, r.kind]));
  const entries = [];
  for (const e of all) {
    if (!before.has(e.name) && urlByKind.has(e.name)) {
      entries.push(normalize(e, urlByKind.get(e.name), 'worker', wave));
    }
  }

  self.postMessage({
    type: 'wave-complete',
    wave,
    results,
    entries,
  });
};
