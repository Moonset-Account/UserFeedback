/**
 * 发布预检引擎（环境无关：浏览器与 Node 共用）。
 *
 * 核对闭环（对应题面）：
 *  1. 在两个子站逐个解析“可见入口”页面，按页面所在相对目录解析全部资源引用，
 *     正确处理查询串（?v=）与页内标记（#section）；
 *  2. 对页面实际引用的资源逐个发起本地 HTTP 核验：必须可下载（2xx），
 *     文本内容中的站点标识 @site:<id> 必须对应当前子站（同一业务组件的错站构建会被发现）；
 *  3. 递归清点公开发布目录，所有文件都应位于可见入口的引用闭包内（可达）；
 *  4. 对“同名内部定位包（*.map）”与“未启用试验件（lab/*）”等禁止类别，
 *     结合目录清单与配置中的负向探针逐个 GET：任何 2xx 即判越界暴露。
 *
 * 引擎自身不发起任何请求：所有 HTTP 经由注入的 http 适配器，且 URL 先经过来源白名单。
 */
import { resolveReference, globMatch } from './resolve.mjs';
import { parseHtmlReferences, extractTitle, looksLikePagePath } from './parse-html.mjs';
import { listDirectory } from './listing.mjs';

export const FINDING_CODE = Object.freeze({
  ENTRY_UNREACHABLE: 'ENTRY_UNREACHABLE',
  REF_BROKEN: 'REF_BROKEN',
  CONTENT_MISMATCH: 'CONTENT_MISMATCH',
  CONTENT_MARKER_MISSING: 'CONTENT_MARKER_MISSING',
  FORBIDDEN_LOCATOR_PACKAGE: 'FORBIDDEN_LOCATOR_PACKAGE',
  FORBIDDEN_EXPERIMENT: 'FORBIDDEN_EXPERIMENT',
  FORBIDDEN_RESOURCE: 'FORBIDDEN_RESOURCE',
  EXTERNAL_REFERENCE_BLOCKED: 'EXTERNAL_REFERENCE_BLOCKED',
  ORPHAN_RESOURCE: 'ORPHAN_RESOURCE',
  LISTING_ERROR: 'LISTING_ERROR',
  CHECK_LIMIT: 'CHECK_LIMIT',
});

const STAMP_RE = /@site\s*:\s*([a-z0-9_-]+)/gi;
const TEXT_EXT_RE = /\.(html?|js|mjs|css|json|svg|map|txt|md|xml|webmanifest)(?:$|\?)/i;

export const DEFAULT_LIMITS = Object.freeze({
  maxPages: 40,
  maxResources: 240,
  maxListingDepth: 8,
  maxListingEntries: 1200,
  fetchConcurrency: 6,
});

export function extractStamps(text) {
  const found = new Set();
  STAMP_RE.lastIndex = 0;
  let m;
  while ((m = STAMP_RE.exec(String(text ?? ''))) !== null) found.add(m[1].toLowerCase());
  return [...found];
}

export function isTextualResponse(contentType, relPath) {
  const ct = String(contentType || '').toLowerCase();
  if (ct.includes('text/') || ct.includes('json') || ct.includes('svg') || ct.includes('javascript') || ct.includes('xml')) {
    return true;
  }
  return TEXT_EXT_RE.test(String(relPath || ''));
}

async function mapPool(items, concurrency, worker) {
  let next = 0;
  const runners = [];
  const run = async () => {
    while (next < items.length) {
      const idx = next;
      next += 1;
      await worker(items[idx], idx);
    }
  };
  for (let i = 0; i < Math.max(1, Math.min(concurrency, items.length)); i += 1) runners.push(run());
  await Promise.all(runners);
}

function relOf(url, rootUrl) {
  const u = new URL(url);
  const r = new URL(rootUrl);
  const rootPath = r.pathname.endsWith('/') ? r.pathname : `${r.pathname}/`;
  const p = decodeURIComponent(u.pathname);
  return p.startsWith(rootPath) ? p.slice(rootPath.length) : p.replace(/^\//, '');
}

function ownerOfRel(rel, sites) {
  // 按目录前缀归属子站；dir 为空串表示该 profile 只有一个位于发布根的子站（边界夹具）。
  // 多个子站目录并存时取最长前缀，避免 alpha 与 alpha-lab 之类前缀互相误判。
  const target = String(rel || '');
  let best = null;
  for (const s of sites || []) {
    const d = s.dir || '';
    const matched = d === '' ? true : target === d || target.startsWith(`${d}/`);
    if (matched && (!best || d.length > (best.dir || '').length)) best = s;
  }
  return best;
}

/**
 * 对一个预检 profile 执行完整核对。
 *
 * @param {object} profile  配置中的单个 profile（releaseRoot/entries/forbiddenRules/...）
 * @param {object} options
 * @param {string} options.configBaseUrl  配置文件所在 URL（用于把相对 releaseRoot 解析为绝对 URL）
 * @param {{get:Function}} options.http    HTTP 适配器
 * @param {string[]} [options.allowedHosts]
 * @param {object} [options.limits]
 * @param {(e:{phase:string,message:string})=>void} [options.onEvent]
 * @returns {Promise<object>} 结构化报告
 */
export async function runProfile(profile, options = {}) {
  const http = options.http;
  if (!http || typeof http.get !== 'function') throw new Error('runProfile 需要 http 适配器（get(url)）');
  const configBaseUrl = options.configBaseUrl || 'http://127.0.0.1:8123/samples/precheck.config.json';
  const allowedHosts = options.allowedHosts || profile.originPolicy?.allowHosts || ['127.0.0.1', 'localhost', '[::1]', '::1'];
  const limits = { ...DEFAULT_LIMITS, ...(options.limits || {}) };
  const emit = options.onEvent || (() => {});
  const startedAt = Date.now();

  /** @type {any[]} */
  const findings = [];
  const findingKeys = new Set();
  const addFinding = (f) => {
    const key = `${f.code}|${f.relPath || ''}|${f.siteId || ''}`;
    if (findingKeys.has(key)) return null;
    findingKeys.add(key);
    const finding = { id: `F-${String(findings.length + 1).padStart(3, '0')}`, severity: 'error', ...f };
    findings.push(finding);
    return finding;
  };

  // ---- 解析发布根与子站清单 ----
  const rootWithSlash = profile.releaseRoot.endsWith('/') ? profile.releaseRoot : `${profile.releaseRoot}/`;
  const releaseRootUrl = new URL(rootWithSlash, configBaseUrl).toString();

  const siteMap = new Map();
  for (const e of profile.entries || []) {
    if (!siteMap.has(e.siteId)) {
      siteMap.set(e.siteId, {
        id: e.siteId,
        token: e.expectToken || e.siteId,
        label: e.name || e.siteId,
        dir: '',
        entries: [],
      });
    }
    const site = siteMap.get(e.siteId);
    const entryUrl = new URL(e.url, releaseRootUrl).toString();
    const rel = relOf(entryUrl, releaseRootUrl);
    site.entries.push({ ...e, url: entryUrl, rel });
  }
  // 子站目录取该站全部入口“目录段”的最长公共前缀：
  //   alpha/index.html + alpha/pages/guide.html → alpha
  //   index.html + pages/help.html（根级单站夹具）→ ''（发布根本身）
  const sites = [...siteMap.values()];
  for (const site of sites) {
    const dirLists = site.entries.map((e) => e.rel.split('/').slice(0, -1));
    let common = dirLists[0] ? [...dirLists[0]] : [];
    for (const dl of dirLists.slice(1)) {
      let k = 0;
      while (k < common.length && k < dl.length && common[k] === dl[k]) k += 1;
      common = common.slice(0, k);
    }
    site.dir = common.join('/');
  }

  const resourceRecords = [];
  const reachablePathnames = new Set();
  const pageReports = [];

  // ---- 阶段 1：可见入口页面解析 + 同站页面闭包 ----
  const pageQueue = [];
  for (const site of sites) for (const e of site.entries) pageQueue.push({ ...e, siteId: site.id });
  const visitedPages = new Set();
  /** @type {Map<string, any>} */
  const assetJobs = new Map();
  let pagesCrawled = 0;

  emit({ phase: 'crawl', message: `逐个解析两个子站的可见入口（初始 ${pageQueue.length} 个页面）` });

  while (pageQueue.length > 0) {
    const entry = pageQueue.shift();
    if (visitedPages.has(entry.url)) continue;
    visitedPages.add(entry.url);
    if (pagesCrawled >= limits.maxPages) {
      addFinding({ code: FINDING_CODE.CHECK_LIMIT, severity: 'warning', message: `页面闭包达到上限 ${limits.maxPages}，其余页面未展开` });
      break;
    }
    pagesCrawled += 1;
    emit({ phase: 'page', message: `解析入口 ${entry.rel}` });

    /** @type {any} */
    let res;
    try {
      res = await http.get(entry.url);
    } catch (err) {
      addFinding({
        code: FINDING_CODE.ENTRY_UNREACHABLE, severity: 'error', siteId: entry.siteId,
        relPath: entry.rel, url: entry.url, message: `入口请求失败：${err && err.message || err}`,
      });
      continue;
    }

    const pageRecord = {
      kind: 'page', siteId: entry.siteId, relPath: entry.rel, url: entry.url,
      status: res.status, bytes: res.bytes || 0, contentType: res.contentType || '',
      ms: res.ms || 0, title: extractTitle(res.text || ''), stamps: extractStamps(res.text || ''),
    };
    resourceRecords.push(pageRecord);
    reachablePathnames.add(new URL(entry.url).pathname);

    if (res.status !== 200) {
      addFinding({
        code: FINDING_CODE.ENTRY_UNREACHABLE, severity: 'error', siteId: entry.siteId,
        relPath: entry.rel, url: entry.url, message: `可见入口不可下载：HTTP ${res.status}`,
      });
      continue;
    }

    const refs = parseHtmlReferences(res.text || '');
    const refViews = [];
    for (const ref of refs) {
      const resolved = resolveReference({
        pageUrl: entry.url, ref: ref.rawRef,
        allowedRoots: [releaseRootUrl], allowedHosts,
      });

      if (resolved.kind === 'empty' || resolved.kind === 'non-http-scheme') continue;

      if (resolved.blocked) {
        addFinding({
          code: FINDING_CODE.EXTERNAL_REFERENCE_BLOCKED, severity: 'error', siteId: entry.siteId,
          relPath: entry.rel, url: resolved.requestUrl || ref.rawRef,
          message: `页面 ${entry.rel} 引用了发布根/本机允许列表之外的目标（${resolved.blockReason}）：${ref.rawRef}；引擎未发起该请求`,
        });
        continue;
      }
      if (!resolved.ok || !resolved.pathname) continue;

      reachablePathnames.add(resolved.pathname);
      const rel = resolved.relToRoot != null && resolved.relToRoot !== ''
        ? resolved.relToRoot
        : relOf(resolved.pathUrl, releaseRootUrl);
      const owner = ownerOfRel(rel, sites);
      refViews.push({
        tag: ref.tag, attr: ref.attr, role: ref.role, rawRef: ref.rawRef,
        requestUrl: resolved.requestUrl, relPath: rel, kind: resolved.kind,
        query: resolved.search, hash: resolved.hash, ownerSiteId: owner ? owner.id : null,
      });

      if (ref.role === 'page' && looksLikePagePath(resolved.pathname) && resolved.withinRoot) {
        if (!visitedPages.has(resolved.requestUrl) && pageQueue.length < limits.maxPages) {
          pageQueue.push({ siteId: owner ? owner.id : entry.siteId, url: resolved.requestUrl, rel, name: ref.rawRef });
        }
      } else if (!assetJobs.has(resolved.requestUrl)) {
        assetJobs.set(resolved.requestUrl, {
          url: resolved.requestUrl, pathname: resolved.pathname, rel,
          siteId: owner ? owner.id : entry.siteId, rawRef: ref.rawRef, tag: ref.tag, attr: ref.attr,
        });
      }
    }

    pageReports.push({
      siteId: entry.siteId, relPath: entry.rel, title: pageRecord.title,
      status: res.status, refCount: refs.length, refs: refViews,
    });
  }

  // ---- 阶段 2：并发核验全部被引用资源 ----
  const assets = [...assetJobs.values()];
  if (assets.length > limits.maxResources) {
    addFinding({ code: FINDING_CODE.CHECK_LIMIT, severity: 'warning', message: `引用资源数 ${assets.length} 超过上限 ${limits.maxResources}，仅核验前 ${limits.maxResources} 个` });
    assets.length = limits.maxResources;
  }
  emit({ phase: 'fetch', message: `核验页面实际引用的资源 ${assets.length} 个（并发 ${limits.fetchConcurrency}）` });

  await mapPool(assets, limits.fetchConcurrency, async (job) => {
    /** @type {any} */
    let res;
    try {
      res = await http.get(job.url);
    } catch (err) {
      resourceRecords.push({ kind: 'asset', ...job, status: 0, bytes: 0, ms: 0, stamps: [], error: String(err && err.message || err) });
      addFinding({
        code: FINDING_CODE.REF_BROKEN, severity: 'error', siteId: job.siteId,
        relPath: job.rel, url: job.url, message: `页面实际引用的资源无法下载：${err && err.message || err}`,
      });
      return;
    }
    const stamps = isTextualResponse(res.contentType, job.rel) ? extractStamps(res.text || '') : [];
    resourceRecords.push({
      kind: 'asset', ...job, status: res.status, ok: res.ok, bytes: res.bytes || 0,
      contentType: res.contentType || '', ms: res.ms || 0, stamps, truncated: !!res.truncated,
    });
    if (res.status < 200 || res.status >= 400) {
      addFinding({
        code: FINDING_CODE.REF_BROKEN, severity: 'error', siteId: job.siteId,
        relPath: job.rel, url: job.url, message: `页面实际引用的资源不可下载：HTTP ${res.status}（原始引用 ${job.rawRef}）`,
      });
    }
  });

  // 内容对应站点：对所有取回的文本（含页面自身）校验 @site 标识。
  for (const rec of resourceRecords) {
    if (!rec.stamps || rec.stamps.length === 0 || rec.status !== 200) continue;
    const owner = ownerOfRel(rec.relPath || '', sites);
    if (!owner) continue;
    for (const stamp of rec.stamps) {
      if (stamp !== owner.token) {
        addFinding({
          code: FINDING_CODE.CONTENT_MISMATCH, severity: 'error', siteId: owner.id,
          relPath: rec.relPath, url: rec.url,
          message: `内容站点标识为 @site:${stamp}，与当前子站「${owner.label}」（期望 @site:${owner.token}）不对应：同一业务组件疑似混入了另一子站的构建内容`,
        });
      }
    }
  }

  // 关键资源必须携带与当前站点一致的标识。
  for (const rule of profile.requireStampGlobs || []) {
    for (const site of sites) {
      const matched = resourceRecords.filter(
        (r) => r.relPath && globMatch(rule, r.relPath) &&
          (r.siteId === site.id || ownerOfRel(r.relPath, sites)?.id === site.id),
      );
      for (const rec of matched) {
        if (rec.status === 200 && !(rec.stamps || []).includes(site.token)) {
          addFinding({
            code: FINDING_CODE.CONTENT_MARKER_MISSING, severity: 'error', siteId: site.id,
            relPath: rec.relPath, url: rec.url,
            message: `关键业务资源缺少对应当前站点的内容标识 @site:${site.token}（要求匹配 ${rule}）`,
          });
        }
      }
    }
  }

  // ---- 阶段 3：递归清点公开发布目录 ----
  emit({ phase: 'inventory', message: `清点公开发布目录 ${profile.releaseRoot}` });
  const inventory = await listDirectory(http, releaseRootUrl, {
    maxDepth: limits.maxListingDepth, maxEntries: limits.maxListingEntries,
  });
  if (inventory.truncated) {
    addFinding({ code: FINDING_CODE.CHECK_LIMIT, severity: 'warning', message: '目录清点达到条目上限，结果可能不完整' });
  }
  for (const ie of inventory.errors) {
    addFinding({
      code: FINDING_CODE.LISTING_ERROR, severity: 'warning', url: ie.url,
      message: `目录清单获取失败：${ie.status ? `HTTP ${ie.status}` : ie.error || '未知错误'}`,
    });
  }

  const forbiddenRules = profile.forbiddenRules || [];
  /** @type {Map<string, {code:string,label:string,relPath:string,url:string,siteId:?string}>} */
  const forbiddenTargets = new Map();
  const inventoryRows = [];

  for (const f of inventory.files) {
    const owner = ownerOfRel(f.rel, sites);
    const reachable = reachablePathnames.has(f.pathname);
    inventoryRows.push({ relPath: f.rel, url: f.url, ownerSiteId: owner ? owner.id : null, reachable });

    for (const rule of forbiddenRules) {
      if (globMatch(rule.glob, f.rel)) {
        const key = `${rule.code}|${f.rel}`;
        if (!forbiddenTargets.has(key)) {
          forbiddenTargets.set(key, {
            code: rule.code, label: rule.label || rule.code, relPath: f.rel, url: f.url,
            siteId: owner ? owner.id : null, source: 'directory-inventory',
          });
        }
      }
    }

    if (!reachable) {
      const isForbidden = forbiddenRules.some((r) => globMatch(r.glob, f.rel));
      if (!isForbidden) {
        addFinding({
          code: FINDING_CODE.ORPHAN_RESOURCE, severity: 'warning', siteId: owner ? owner.id : null,
          relPath: f.rel, url: f.url,
          message: `文件位于公开发布目录，但不在任何可见入口的引用闭包内（不可达静态资源）：${f.rel}`,
        });
      }
    }
  }

  // 配置中显式列出的负向探针（题面四个“本应缺席”资源的逐站逐项核对）。
  const probeRows = [];
  for (const probe of profile.negativeProbes || []) {
    const probeUrl = new URL(probe.path, releaseRootUrl).toString();
    const key = `${probe.code || FINDING_CODE.FORBIDDEN_RESOURCE}|${probe.path}`;
    if (!forbiddenTargets.has(key)) {
      forbiddenTargets.set(key, {
        code: probe.code || FINDING_CODE.FORBIDDEN_RESOURCE,
        label: probe.label || probe.path, relPath: probe.path, url: probeUrl,
        siteId: probe.siteId || null, source: 'negative-probe',
      });
    }
    probeRows.push({ ...probe, url: probeUrl });
  }

  // ---- 阶段 4：对全部禁止类别目标逐个 GET，确认是否“仍可下载” ----
  emit({ phase: 'negative-probe', message: `逐个核验 ${forbiddenTargets.size} 个应缺席资源` });
  const targetResults = [];
  await mapPool([...forbiddenTargets.values()], limits.fetchConcurrency, async (target) => {
    /** @type {any} */
    let res;
    try {
      res = await http.get(target.url);
    } catch (err) {
      targetResults.push({ ...target, status: 0, downloadable: false, error: String(err && err.message || err) });
      return; // 网络层失败等同于不可下载，但目录中存在该文件时清单侧已记录
    }
    const downloadable = res.status >= 200 && res.status < 400;
    targetResults.push({ ...target, status: res.status, bytes: res.bytes || 0, downloadable });
    if (downloadable) {
      addFinding({
        code: target.code, severity: 'error', siteId: target.siteId,
        relPath: target.relPath, url: target.url,
        message: `${target.label}不应出现在公开发布目录却仍可下载（HTTP ${res.status}，${res.bytes || 0} 字节，发现来源：${target.source}）：${target.relPath}`,
      });
    }
  });
  // 把探测结果回填到 probeRows（按 url 关联），供报告展示 404/200。
  for (const pr of probeRows) {
    const tr = targetResults.find((t) => t.url === pr.url);
    if (tr) { pr.status = tr.status; pr.downloadable = tr.downloadable; pr.bytes = tr.bytes; }
  }

  const elapsedMs = Date.now() - startedAt;
  const sortedFindings = [...findings].sort((a, b) => {
    const sev = (f) => (f.severity === 'error' ? 0 : f.severity === 'warning' ? 1 : 2);
    return sev(a) - sev(b) || a.code.localeCompare(b.code) || a.relPath.localeCompare(b.relPath);
  }).map((f, i) => ({ ...f, id: `F-${String(i + 1).padStart(3, '0')}` }));

  const errorCount = sortedFindings.filter((f) => f.severity === 'error').length;
  const warningCount = sortedFindings.filter((f) => f.severity === 'warning').length;

  return {
    schema: 'release-precheck-report/1',
    profileId: profile.id || profile.title || 'profile',
    profileTitle: profile.title || profile.id || '',
    releaseRoot: releaseRootUrl,
    generatedAt: new Date().toISOString(),
    elapsedMs,
    ok: errorCount === 0,
    counts: {
      findings: sortedFindings.length,
      errors: errorCount,
      warnings: warningCount,
      pagesCrawled,
      assetsChecked: assets.length,
      inventoryFiles: inventory.files.length,
      inventoryDirs: inventory.dirsVisited,
      forbiddenTargets: forbiddenTargets.size,
      requests: resourceRecords.length + inventory.dirsVisited + forbiddenTargets.size,
    },
    sites: sites.map((s) => ({
      id: s.id, token: s.token, label: s.label, dir: s.dir,
      entries: s.entries.map((e) => ({ relPath: e.rel, url: e.url, name: e.name || '' })),
    })),
    pageReports,
    resources: resourceRecords,
    inventory: inventoryRows,
    forbiddenChecks: targetResults,
    probes: probeRows,
    findings: sortedFindings,
  };
}

/** 把报告压成一行中文摘要（CLI/日志用）。 */
export function summarizeReport(report) {
  const c = report.counts;
  return [
    `[${report.profileId}] ${report.profileTitle}`,
    `  发布根: ${report.releaseRoot}`,
    `  入口页面 ${c.pagesCrawled} 个 / 引用资源核验 ${c.assetsChecked} 个 / 目录文件 ${c.inventoryFiles} 个 / 应缺席探针 ${c.forbiddenTargets} 个`,
    `  发现 ${c.findings} 项（错误 ${c.errors}，警告 ${c.warnings}），用时 ${report.elapsedMs}ms → ${report.ok ? '通过 ✅' : '未通过 ❌'}`,
  ].join('\n');
}
