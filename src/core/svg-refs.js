// Local SVG reference extraction and rewriting.
// Only same-document fragment references are handled: url(#id) inside any
// attribute value and "#id" values on href / xlink:href attributes.
// External references (http(s)://, data:, //host) are left untouched and
// reported by the caller so the pipeline never silently rewrites them.

const URL_RE = /url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]+))\s*\)/g;
const HREF_ATTRS = new Set(['href', 'xlink:href']);

/**
 * Extract all references from one attribute.
 * @returns {{ kind:'url'|'href', raw:string, target:string|null, external:boolean }[]}
 */
export function extractAttributeRefs(attrName, value) {
  const out = [];
  const text = String(value ?? '');

  URL_RE.lastIndex = 0;
  let m;
  while ((m = URL_RE.exec(text)) !== null) {
    const raw = m[0];
    const inner = (m[1] ?? m[2] ?? m[3] ?? '').trim();
    if (inner.startsWith('#')) {
      out.push({ kind: 'url', raw, target: decodeFragmentId(inner.slice(1)), external: false });
    } else if (inner === '') {
      out.push({ kind: 'url', raw, target: null, external: false });
    } else {
      out.push({ kind: 'url', raw, target: null, external: true, externalRef: inner });
    }
  }

  if (HREF_ATTRS.has(attrName)) {
    const v = text.trim();
    if (v.startsWith('#')) {
      out.push({ kind: 'href', raw: v, target: decodeFragmentId(v.slice(1)), external: false });
    } else if (v !== '') {
      out.push({ kind: 'href', raw: v, target: null, external: true, externalRef: v });
    }
  }

  return out;
}

function decodeFragmentId(id) {
  // Fragment identifiers may be percent-encoded in theory; samples use plain ids.
  try {
    return decodeURIComponent(id);
  } catch {
    return id;
  }
}

/**
 * Rewrite every local reference in an attribute value using an oldId -> newId map.
 * @param {string} value
 * @param {Map<string,string>|Record<string,string>} idMap
 * @returns {{ value:string, rewritten:number }}
 */
export function rewriteAttributeRefs(value, idMap) {
  const map = idMap instanceof Map ? idMap : new Map(Object.entries(idMap ?? {}));
  let rewritten = 0;
  let out = String(value ?? '');

  out = out.replace(URL_RE, (whole, dq, sq, bare) => {
    const inner = (dq ?? sq ?? bare ?? '').trim();
    if (inner.startsWith('#')) {
      const oldId = decodeFragmentId(inner.slice(1));
      const next = map.get(oldId);
      if (next !== undefined) {
        rewritten += 1;
        const quote = dq !== undefined ? '"' : sq !== undefined ? "'" : '';
        return `url(${quote}#${next}${quote})`;
      }
    }
    return whole;
  });

  return { value: out, rewritten };
}

/** Sanitize an id so the namespaced id is a valid XML/SVG NCName-ish token. */
export function namespaceId(fragmentIndex, oldId, duplicateSuffix) {
  const safe = String(oldId)
    .replace(/[^A-Za-z0-9_-]/g, '_')
    .replace(/^([0-9])/, '_$1');
  return `f${fragmentIndex}-${safe}${duplicateSuffix ? `-${duplicateSuffix}` : ''}`;
}
