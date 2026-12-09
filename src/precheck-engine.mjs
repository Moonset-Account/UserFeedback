/**
 * precheck-engine.mjs — 发布预检引擎（浏览器 / Node 共用，零依赖）
 *
 * 核对规则（对应题面）：
 *  1. 逐个核对入口页上的全部可见引用（<a class="entry">），一个都不能跳过；
 *  2. 相对目录路径按入口页 URL 解析成绝对 URL；
 *  3. 归一化缓存键：丢弃页内标记（hash）、查询参数按名排序——同一资源的多个
 *     #sec-N 标记、查询串参数顺序不同都视为同一资源；
 *  4. 空缓存预检：所有 fetch 使用 cache: 'no-store'；去重仅发生在本次预检运行内
 *     （模拟“关闭浏览器缓存、从空缓存开始”的场景）；
 *  5. 正文核对：返回正文必须同时包含 SITE:<本站> 与 VERSION:<所选版本> 标记，
 *     即“引用的内容与本站和所选版本一致”；
 *  6. 缺席资源探测：同名内部定位包与未启用试验件必须返回 404。
 */

/** 从入口页 HTML 提取全部可见入口 href（相对/绝对均可，属性顺序无关） */
export function extractEntryHrefs(html) {
  const hrefs = [];
  const anchorRe = /<a\b([^>]*)>/gi;
  let m;
  while ((m = anchorRe.exec(html)) !== null) {
    const attrs = m[1];
    const classMatch = /\bclass="([^"]*)"/i.exec(attrs);
    if (!classMatch || !/(?:^|\s)entry(?:\s|$)/.test(classMatch[1])) continue;
    const hrefMatch = /\bhref="([^"]+)"/i.exec(attrs);
    if (hrefMatch) hrefs.push(hrefMatch[1]);
  }
  return hrefs;
}

/** 相对 href 按入口页地址解析；查询串与页内标记保留在结果中 */
export function resolveReference(entryUrl, href) {
  return new URL(href, entryUrl).href;
}

/**
 * 归一化缓存键：去掉 hash；查询参数按名排序（同名按值排序）。
 * 例：.../widget.js?z=1&v=v2#sec-3 与 .../widget.js?v=v2&z=1#sec-9 归一为同一键。
 */
export function normalizedKey(absoluteUrl) {
  const u = new URL(absoluteUrl);
  const params = [...u.searchParams.entries()].sort(([ka, va], [kb, vb]) =>
    ka === kb ? va.localeCompare(vb) : ka.localeCompare(kb)
  );
  const search = params.length ? '?' + params.map(([k, v]) => `${k}=${v}`).join('&') : '';
  return `${u.origin}${u.pathname}${search}`;
}

/** 从绝对 URL 取期望版本（查询串 v 参数）与期望站点（路径第一段） */
export function expectedFromUrl(absoluteUrl) {
  const u = new URL(absoluteUrl);
  const segments = u.pathname.split('/').filter(Boolean);
  return {
    site: segments[0] ?? null,
    version: u.searchParams.get('v'),
  };
}

/** 正文标记核对：SITE 与 VERSION 必须同时命中期望值；用负向先行避免前缀伪造 */
export function bodyMatchesExpectations(body, { site, version }) {
  // 标记值可能含连字符（site-a），\b 不足以截断，故显式排除 [A-Za-z0-9_-] 续接
  const siteOk = site !== null && new RegExp(`SITE:${escapeRegExp(site)}(?![\\w-])`).test(body);
  const versionOk =
    version !== null && new RegExp(`VERSION:${escapeRegExp(version)}(?![\\w-])`).test(body);
  return { siteOk, versionOk, ok: siteOk && versionOk };
}

function escapeRegExp(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * 执行单站预检。
 * @returns 本站的逐引用核对结果、唯一地址数与回源次数等统计
 */
export async function precheckSite({ baseUrl, siteId, fetchImpl = fetch, cache = 'no-store', dedupe }) {
  const entryUrl = `${baseUrl.replace(/\/$/, '')}/${siteId}/index.html`;
  const entryRes = await fetchImpl(entryUrl, { cache });
  if (!entryRes.ok) {
    throw new Error(`入口页不可达: ${entryUrl} -> HTTP ${entryRes.status}`);
  }
  const html = await entryRes.text();
  const hrefs = extractEntryHrefs(html);

  const references = [];
  const originHits = []; // 本次运行真正回源拿到资源正文的唯一地址

  for (const href of hrefs) {
    const absoluteUrl = resolveReference(entryUrl, href);
    const key = normalizedKey(absoluteUrl);
    const expected = expectedFromUrl(absoluteUrl);
    let record;

    if (dedupe.has(key)) {
      // 同一资源已在本次运行中回源核对过：复用结论，不再产生网络请求
      const first = dedupe.get(key);
      record = {
        href, absoluteUrl, key, expected,
        status: first.status,
        reused: true,
        checks: first.checks,
        ok: first.ok,
      };
    } else {
      const res = await fetchImpl(absoluteUrl, { cache });
      const body = await res.text();
      const checks = bodyMatchesExpectations(body, expected);
      record = {
        href, absoluteUrl, key, expected,
        status: res.status,
        reused: false,
        checks,
        ok: res.ok && checks.ok,
      };
      dedupe.set(key, { status: res.status, checks, ok: record.ok });
      if (res.ok) {
        originHits.push(key); // 源站实际返回了资源正文
      }
    }
    references.push(record);
  }

  // 缺席资源探测：内部定位包 / 未启用试验件必须 404
  const map = await loadResourceMap(baseUrl, fetchImpl, cache);
  const siteMap = map.sites[siteId];
  const forbiddenChecks = [];
  for (const item of siteMap.forbidden) {
    const url = `${baseUrl.replace(/\/$/, '')}/${siteId}/${item.urlPath}`;
    const res = await fetchImpl(url, { cache });
    await res.text().catch(() => '');
    forbiddenChecks.push({
      urlPath: `${siteId}/${item.urlPath}`,
      kind: item.kind,
      status: res.status,
      ok: res.status === 404,
    });
  }

  return {
    site: siteId,
    totalReferences: references.length,
    passed: references.filter((r) => r.ok).length,
    failed: references.filter((r) => !r.ok).length,
    uniqueAddresses: new Set(references.map((r) => r.key)).size,
    originBodyResponses: originHits.length,
    originKeys: originHits,
    forbiddenChecks,
    references,
  };
}

async function loadResourceMap(baseUrl, fetchImpl, cache) {
  const res = await fetchImpl(`${baseUrl.replace(/\/$/, '')}/resource-map.json`, { cache });
  if (!res.ok) throw new Error(`resource-map.json 不可达: HTTP ${res.status}`);
  return res.json();
}

/** 服务端统计（本地服务器提供；浏览器与 Node 走同一 HTTP 接口） */
export async function getStats(baseUrl, fetchImpl = fetch) {
  const res = await fetchImpl(`${baseUrl.replace(/\/$/, '')}/__stats`);
  return res.json();
}

export async function resetStats(baseUrl, fetchImpl = fetch) {
  const res = await fetchImpl(`${baseUrl.replace(/\/$/, '')}/__stats/reset`, { method: 'POST' });
  return res.json();
}

/**
 * 完整预检：按给定子站顺序执行，全站共享同一个去重表。
 * 返回逐站结果与合计；originBodyResponsesTotal 即“源站实际返回资源正文的请求合计”。
 */
export async function runPrecheck({ baseUrl, siteOrder, fetchImpl = fetch, cache = 'no-store' }) {
  const dedupe = new Map();
  const perSite = [];
  for (const siteId of siteOrder) {
    perSite.push(await precheckSite({ baseUrl, siteId, fetchImpl, cache, dedupe }));
  }
  const originBodyResponsesTotal = perSite.reduce((n, r) => n + r.originBodyResponses, 0);
  const totalReferences = perSite.reduce((n, r) => n + r.totalReferences, 0);
  const totalPassed = perSite.reduce((n, r) => n + r.passed, 0);
  const totalFailed = perSite.reduce((n, r) => n + r.failed, 0);
  const allForbiddenAbsent = perSite.every((r) => r.forbiddenChecks.every((c) => c.ok));
  return {
    siteOrder,
    perSite,
    totalReferences,
    totalPassed,
    totalFailed,
    originBodyResponsesTotal,
    withinOriginLimit: originBodyResponsesTotal <= 8,
    allForbiddenAbsent,
  };
}
