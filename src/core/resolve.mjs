/**
 * 引用解析模块（纯函数，浏览器与 Node 测试共用）。
 *
 * 题面要点：
 *  - 两个子站的资源入口都带有相对目录（如 ./assets/js/app.js、../assets/...、../../shared/...）；
 *  - 链接可能附带查询串（?v=1）或页内标记（#section）；
 *  - 预检必须按“页面所在目录”逐个解析，而不是把相对路径当成站点根下的路径。
 *
 * 本模块只做字符串/URL 层面的确定性解析，不发起任何网络请求。
 */

export const DEFAULT_ALLOWED_HOSTS = ['127.0.0.1', 'localhost', '[::1]', '::1'];

/** 判断 URL 的主机（可选端口）是否属于本机回环/策略允许列表。 */
export function hostAllowed(url, allowedHosts = DEFAULT_ALLOWED_HOSTS) {
  if (!url || (url.protocol !== 'http:' && url.protocol !== 'https:')) return false;
  const host = String(url.hostname || '').replace(/^\[|\]$/g, '').toLowerCase(); // IPv6 去掉方括号
  const port = url.port || '';
  return allowedHosts.some((entryRaw) => {
    const entry = String(entryRaw || '').trim().toLowerCase();
    let entryHost = entry;
    let entryPort = '';
    if (entry.startsWith('[')) {
      // [::1] 或 [::1]:8123
      const m = /^\[([^\]]+)\](?::(\d+))?$/.exec(entry);
      if (m) { entryHost = m[1]; entryPort = m[2] || ''; }
    } else if ((entry.match(/:/g) || []).length === 1) {
      // 127.0.0.1:8123（IPv4 只可能有一个冒号）
      const idx = entry.lastIndexOf(':');
      entryHost = entry.slice(0, idx);
      entryPort = entry.slice(idx + 1);
    }
    entryHost = entryHost.replace(/^\[|\]$/g, '');
    if (entryHost !== host) return false;
    if (entryPort !== '' && entryPort !== port) return false; // 配置显式指定端口时才校验
    return true;
  });
}

/**
 * 把一条原始引用解析为可核验的资源描述。
 *
 * @param {object} args
 * @param {string} args.pageUrl  包含该引用的页面的绝对 URL（必须是 http(s)）
 * @param {string} args.ref      HTML 属性中的原始值（可能含空白、查询串、#标记）
 * @param {string[]} [args.allowedRoots] 允许的发布根 URL 前缀（以 / 结尾的目录 URL）
 * @param {string[]} [args.allowedHosts] 允许的主机名列表（默认仅本机回环）
 * @returns {ResolvedRef}
 */
export function resolveReference({ pageUrl, ref, allowedRoots = [], allowedHosts = DEFAULT_ALLOWED_HOSTS }) {
  const rawRef = String(ref ?? '').trim();
  const base = new URL(pageUrl);

  /** @type {ResolvedRef} */
  const out = {
    rawRef,
    pageUrl,
    ok: false,
    kind: 'unknown',
    requestUrl: null, // 实际发起 HTTP 请求的 URL（已去掉 #fragment，保留查询串）
    pathUrl: null,    // 去掉查询串与 fragment 后的资源路径 URL（用于与目录清单比对）
    pathname: null,
    search: '',
    hash: '',
    relToRoot: null,
    rootIndex: -1,
    blocked: false,
    blockReason: null,
    note: null,
  };

  if (!rawRef) {
    out.kind = 'empty';
    out.note = '空引用';
    return out;
  }

  // 非 HTTP(S) 的协议/伪协议：不发起请求，也不纳入资源闭包。
  const lower = rawRef.toLowerCase();
  if (
    lower.startsWith('javascript:') ||
    lower.startsWith('mailto:') ||
    lower.startsWith('tel:') ||
    lower.startsWith('sms:') ||
    lower.startsWith('data:') ||
    lower.startsWith('blob:') ||
    lower.startsWith('about:')
  ) {
    out.kind = 'non-http-scheme';
    out.note = '非 http(s) 引用，跳过网络核验';
    out.ok = true;
    return out;
  }

  /** @type {URL} */
  let resolved;
  try {
    resolved = new URL(rawRef, base);
  } catch {
    out.kind = 'unparseable';
    out.blocked = true;
    out.blockReason = 'URL_PARSE_ERROR';
    out.note = '引用无法按页面基址解析';
    return out;
  }

  out.hash = resolved.hash || '';
  out.search = resolved.search || '';

  // 区分引用形态，便于报告与测试。
  if (/^https?:\/\//i.test(rawRef)) out.kind = 'absolute-url';
  else if (rawRef.startsWith('//')) out.kind = 'protocol-relative';
  else if (rawRef.startsWith('/')) out.kind = 'absolute-path';
  else if (rawRef.startsWith('#')) out.kind = 'hash-only';
  else if (rawRef.startsWith('?')) out.kind = 'query-only';
  else out.kind = 'relative';

  // 防御性数据最小化：默认只允许本机回环目标，任何外部主机一律不请求。
  if (!hostAllowed(resolved, allowedHosts)) {
    out.blocked = true;
    out.blockReason = 'EXTERNAL_ORIGIN_NOT_ALLOWED';
    out.note = `目标主机 ${resolved.host} 不在本机允许列表中，已阻止请求`;
    return out;
  }

  // fragment 不会发送给服务器；请求 URL 仅去除 hash。
  const request = new URL(resolved.toString());
  request.hash = '';
  out.requestUrl = request.toString();

  const pathOnly = new URL(resolved.toString());
  pathOnly.hash = '';
  pathOnly.search = '';
  out.pathUrl = pathOnly.toString();
  out.pathname = pathOnly.pathname;

  // 与允许的发布根做前缀 containment 判定（目录边界，避免 /release-bad-evil 冒充 /release-bad/）。
  const roots = allowedRoots
    .map((r) => (r.endsWith('/') ? r : r + '/'))
    .map((r) => new URL(r));
  for (let i = 0; i < roots.length; i += 1) {
    const root = roots[i];
    const rootPath = root.pathname;
    if (
      resolved.origin === root.origin &&
      (out.pathname === rootPath.replace(/\/$/, '') || out.pathname.startsWith(rootPath))
    ) {
      out.rootIndex = i;
      out.withinRoot = true;
      out.relToRoot = decodeURIComponent(out.pathname.slice(rootPath.length));
      break;
    }
  }
  if (out.withinRoot !== true) {
    // 指向允许根之外的本机路径：仍可核验可达性，但标记为越出发布根（由策略决定是否判违规）。
    out.withinRoot = false;
    out.note = '解析结果不在配置的发布根目录内';
  }

  out.ok = true;
  return out;
}

/** 把文件系统/URL 路径按 POSIX 风格归一化（仅用于模式匹配与展示）。 */
export function normalizePosixPath(p) {
  return String(p).replace(/\\/g, '/').replace(/\/{2,}/g, '/');
}

/**
 * 极简 glob 匹配（支持 **、*、? 与目录分隔符），避免引入依赖。
 * 示例："**\/assets\/shared\/widget.js"、"**\/*.map"、"**\/lab\/**"。
 */
export function globMatch(pattern, path) {
  const pat = normalizePosixPath(pattern);
  const target = normalizePosixPath(path);
  // 转义正则特殊字符，再把 glob 语法翻译为正则。
  let re = '';
  for (let i = 0; i < pat.length; i += 1) {
    const c = pat[i];
    if (c === '*') {
      if (pat[i + 1] === '*') {
        // ** 匹配任意字符（含 /）
        re += '.*';
        i += 1;
        if (pat[i + 1] === '/') i += 1; // 吃掉 ** 后的 /
      } else {
        re += '[^/]*';
      }
    } else if (c === '?') {
      re += '[^/]';
    } else if ('.+^${}()|[]\\'.includes(c)) {
      re += `\\${c}`;
    } else {
      re += c;
    }
  }
  return new RegExp(`^${re}$`).test(target);
}

/** 从 URL 中取出相对某个根的 POSIX 路径。 */
export function relPathFromUrl(urlLike, rootUrl) {
  const u = new URL(urlLike);
  const r = new URL(rootUrl);
  const rootPath = r.pathname.endsWith('/') ? r.pathname : `${r.pathname}/`;
  let p = decodeURIComponent(u.pathname);
  if (p.startsWith(rootPath)) return normalizePosixPath(p.slice(rootPath.length));
  return normalizePosixPath(p.replace(/^\//, ''));
}
