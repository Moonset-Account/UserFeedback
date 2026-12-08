/**
 * 可见入口引用解析（零依赖）。
 *
 * 预检对象是“页面上实际可见/会被加载的入口”：
 *  - 只从真实标签属性与内联样式 url() 中提取引用；
 *  - HTML 注释里的内容不算可见入口（例如被注释掉的旧试验件引用）；
 *  - 不执行脚本，因此不会触发任何代码，符合防御性最小化要求。
 */

const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };

export function decodeEntities(s) {
  return String(s).replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]+);/g, (m, body) => {
    if (body[0] === '#') {
      const code = body[1] === 'x' || body[1] === 'X'
        ? parseInt(body.slice(2), 16)
        : parseInt(body.slice(1), 10);
      return Number.isFinite(code) ? String.fromCodePoint(code) : m;
    }
    return Object.prototype.hasOwnProperty.call(ENTITIES, body) ? ENTITIES[body] : m;
  });
}

/** 解析一个开标签内的属性串为 Map（属性名小写）。 */
export function parseAttributes(attrText) {
  const attrs = new Map();
  if (!attrText) return attrs;
  const re = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let m;
  while ((m = re.exec(attrText)) !== null) {
    const name = m[1].toLowerCase();
    let value = m[2] ?? m[3] ?? m[4] ?? '';
    attrs.set(name, decodeEntities(value).trim());
  }
  return attrs;
}

const TAG_RE = /<([a-zA-Z][a-zA-Z0-9-]*)((?:\s[^<>]*?)?)\/?>/g;
const STYLE_BLOCK_RE = /<style\b[^>]*>([\s\S]*?)<\/style>/gi;
const URL_IN_CSS_RE = /url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]+))\s*\)/gi;
const REFRESH_URL_RE = /url\s*=\s*([^;]+)/i;

/**
 * 从 HTML 文本提取可见引用。
 * @returns {Array<{tag:string, attr:string, rawRef:string, role:'asset'|'page', source:string}>}
 */
export function parseHtmlReferences(html) {
  const source = String(html ?? '');
  // 先移除注释：注释中的入口不是“可见入口”。
  const withoutComments = source.replace(/<!--[\s\S]*?-->/g, '');
  /** @type {any[]} */
  const refs = [];
  const seen = new Set();

  const push = (tag, attr, rawRef, role, source2) => {
    const value = String(rawRef ?? '').trim();
    if (!value) return;
    const key = `${tag}|${attr}|${value}`;
    if (seen.has(key)) return;
    seen.add(key);
    refs.push({ tag: tag.toLowerCase(), attr, rawRef: value, role, source: source2 || 'html-tag' });
  };

  let m;
  TAG_RE.lastIndex = 0;
  while ((m = TAG_RE.exec(withoutComments)) !== null) {
    const tag = m[1].toLowerCase();
    const attrs = parseAttributes(m[2] || '');

    switch (tag) {
      case 'script':
        if (attrs.has('src')) push(tag, 'src', attrs.get('src'), 'asset');
        break;
      case 'link':
        if (attrs.has('href')) push(tag, 'href', attrs.get('href'), 'asset');
        break;
      case 'img':
      case 'source':
      case 'video':
      case 'audio':
      case 'input':
        if (attrs.has('src')) push(tag, 'src', attrs.get('src'), 'asset');
        break;
      case 'iframe':
      case 'embed':
        if (attrs.has('src')) push(tag, 'src', attrs.get('src'), 'asset');
        break;
      case 'object':
        if (attrs.has('data')) push(tag, 'data', attrs.get('data'), 'asset');
        break;
      case 'use':
        if (attrs.has('href')) push(tag, 'href', attrs.get('href'), 'asset');
        if (attrs.has('xlink:href')) push(tag, 'xlink:href', attrs.get('xlink:href'), 'asset');
        break;
      case 'a':
      case 'area':
        if (attrs.has('href')) push(tag, 'href', attrs.get('href'), 'page');
        break;
      case 'meta': {
        const equiv = (attrs.get('http-equiv') || '').toLowerCase();
        if (equiv === 'refresh' && attrs.has('content')) {
          const cm = REFRESH_URL_RE.exec(attrs.get('content'));
          if (cm) push(tag, 'content', cm[1].trim().replace(/^["']|["']$/g, ''), 'page');
        }
        break;
      }
      case 'style':
        // 样式标签内的 url() 在下面统一处理；这里不把标签本身当引用。
        break;
      default:
        // 任意标签上的 style 属性中的 url() 由下方属性扫描补充。
        if (attrs.has('style')) {
          for (const u of extractCssUrls(attrs.get('style'))) push(tag, 'style:url()', u, 'asset');
        }
    }

    // 所有标签的 style 属性都可能含 url()（上面 default 之外的标签也统一补一次，去重由 push 保证）。
    if (attrs.has('style') && tag !== 'style') {
      for (const u of extractCssUrls(attrs.get('style'))) push(tag, 'style:url()', u, 'asset');
    }
  }

  // 内联 <style> 块中的 url(...) 资源。
  let sm;
  STYLE_BLOCK_RE.lastIndex = 0;
  while ((sm = STYLE_BLOCK_RE.exec(withoutComments)) !== null) {
    for (const u of extractCssUrls(sm[1])) push('style', 'url()', u, 'asset', 'inline-style-block');
  }

  return refs;
}

export function extractCssUrls(cssText) {
  const out = [];
  let m;
  URL_IN_CSS_RE.lastIndex = 0;
  while ((m = URL_IN_CSS_RE.exec(String(cssText ?? ''))) !== null) {
    const u = (m[1] ?? m[2] ?? m[3] ?? '').trim();
    if (u) out.push(decodeEntities(u));
  }
  return out;
}

/** 提取页面 <title>，用于报告展示。 */
export function extractTitle(html) {
  const m = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(String(html ?? ''));
  return m ? decodeEntities(m[1]).replace(/\s+/g, ' ').trim() : '';
}

/**
 * 判断一个页面链接是否应作为“可见入口页面”继续展开闭包。
 * 仅跟踪同站、HTML 形态或目录形态的链接，避免把资源当页面递归。
 */
export function looksLikePagePath(pathname) {
  if (!pathname) return false;
  const p = pathname.split('?')[0].split('#')[0];
  if (/\.html?$/i.test(p)) return true;
  if (p.endsWith('/')) return true; // 目录索引
  if (p === '') return true;
  // 无扩展名的站内路由（合成样例不使用，但保留兼容）。
  if (!/\.[a-z0-9]{1,8}$/i.test(p)) return true;
  return false;
}
