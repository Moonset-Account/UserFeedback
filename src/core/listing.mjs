/**
 * 公开发布目录清点：通过 HTTP 目录索引递归枚举静态文件。
 *
 * 同时兼容：
 *  - 本仓库 scripts/serve.mjs 输出的类 Python 目录清单；
 *  - `python3 -m http.server` 自带的 Directory listing。
 *
 * 只向下递归，忽略 "../"、外部源与非 http(s) 链接；带深度/数量上限，防止异常清单导致失控。
 * 这是“公开发布目录只能含可达静态资源”中“清点目录实际内容”的一侧。
 */
import { relPathFromUrl } from './resolve.mjs';

const ANCHOR_RE = /<a\b[^>]*?href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^>\s]+))[^>]*>([\s\S]*?)<\/a>/gi;
const TAG_STRIP_RE = /<[^>]*>/g;

export function parseListingAnchors(html) {
  /** @type {{href:string,text:string}[]} */
  const anchors = [];
  let m;
  ANCHOR_RE.lastIndex = 0;
  while ((m = ANCHOR_RE.exec(String(html ?? ''))) !== null) {
    const href = (m[1] ?? m[2] ?? m[3] ?? '').trim();
    const text = (m[4] ?? '').replace(TAG_STRIP_RE, '').trim();
    if (href) anchors.push({ href, text });
  }
  return anchors;
}

/**
 * 递归列出目录下全部文件。
 * @param {{get:Function}} http  HTTP 适配器
 * @param {string} dirUrl         目录 URL（建议以 / 结尾）
 * @param {object} [options]
 */
export async function listDirectory(http, dirUrl, options = {}) {
  const maxDepth = options.maxDepth ?? 8;
  const maxEntries = options.maxEntries ?? 1200;
  const origin = new URL(dirUrl).origin;

  /** @type {{url:string, depth:number}[]} */
  const queue = [{ url: dirUrl, depth: 0 }];
  const seenDirs = new Set();
  /** @type {{url:string, pathname:string}[]} */
  const files = [];
  /** @type {{url:string, error?:string, status?:number}[]} */
  const errors = [];
  let truncated = false;

  while (queue.length > 0) {
    const job = queue.shift();
    if (seenDirs.has(job.url)) continue;
    seenDirs.add(job.url);

    let res;
    try {
      res = await http.get(job.url);
    } catch (err) {
      errors.push({ url: job.url, error: String(err && err.message || err) });
      continue;
    }
    if (!res || res.status !== 200 || typeof res.text !== 'string') {
      errors.push({ url: job.url, status: res ? res.status : 0 });
      continue;
    }

    const anchors = parseListingAnchors(res.text);
    for (const a of anchors) {
      const href = a.href;
      if (!href || href.charAt(0) === '#' || href.charAt(0) === '?') continue;
      // 非 http(s) 协议（如 mailto:）不处理；协议相对 URL 交给 URL 解析。
      if (/^[a-z][a-z0-9+.-]*:/i.test(href) && !/^https?:/i.test(href)) continue;
      if (href === '../' || href.startsWith('../') || href === '..') continue; // 不向上游走

      let u;
      try {
        u = new URL(href, job.url);
      } catch {
        continue;
      }
      if (u.origin !== origin) continue;

      const looksDir = href.endsWith('/') || a.text.endsWith('/');
      if (looksDir) {
        if (job.depth < maxDepth) queue.push({ url: u.toString(), depth: job.depth + 1 });
      } else {
        files.push({ url: u.toString(), pathname: u.pathname });
      }

      if (files.length + queue.length + seenDirs.size > maxEntries) {
        truncated = true;
        queue.length = 0;
        break;
      }
    }
  }

  const rootUrl = new URL(dirUrl);
  return {
    root: dirUrl,
    files: files.map((f) => ({
      url: f.url,
      pathname: f.pathname,
      rel: relPathFromUrl(f.url, rootUrl.toString()),
    })),
    errors,
    truncated,
    dirsVisited: seenDirs.size,
  };
}
