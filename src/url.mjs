// URL normalization, origin comparison and TLS-downgrade detection.
//
// The referrer spec (WHATWG Fetch) only treats http(s) (and ws(s), which share
// the same origin/tuple semantics) as "potentially trustworthy" switching
// pairs. Other schemes are parsed normally but never count as a downgrade.

const DEFAULT_PORTS = new Map([
  ['http:', '80'],
  ['ws:', '80'],
  ['https:', '443'],
  ['wss:', '443'],
  ['ftp:', '21'],
]);

// Schemes for which same-origin comparisons and referrer emission are defined.
export const NAVIGABLE_SCHEMES = new Set(['http:', 'https:', 'ws:', 'wss:', 'ftp:']);

/**
 * Parse a URL string (or URL instance), resolving it against an optional base.
 * Throws TypeError on invalid input or unsupported schemes.
 */
export function parseUrl(value, base) {
  if (value instanceof URL) return new URL(value.href);
  if (typeof value !== 'string') {
    throw new TypeError(`URL must be a string, got ${typeof value}`);
  }
  const url = base ? new URL(value, base instanceof URL ? base.href : base) : new URL(value);
  if (!NAVIGABLE_SCHEMES.has(url.protocol)) {
    throw new TypeError(`unsupported non-navigable scheme: ${url.protocol}`);
  }
  return url;
}

/**
 * Normalize the *start* address of a navigation:
 *   - strip userinfo (username/password)
 *   - strip fragment
 * Host is lowercased/punycode-encoded by the URL parser itself; the effective
 * port collapses default ports so that http://a:80 and http://a are equal.
 */
export function normalizeStartUrl(value) {
  const url = parseUrl(value);
  url.username = '';
  url.password = '';
  url.hash = '';
  return url;
}

/** Effective port as a string, with scheme defaults collapsed. */
export function effectivePort(url) {
  if (url.port) return url.port;
  return DEFAULT_PORTS.get(url.protocol) ?? '';
}

/**
 * Same-origin test based on (scheme, canonical host, effective port).
 * Both inputs must be parsed URL objects.
 */
export function isSameOrigin(a, b) {
  return (
    a.protocol === b.protocol &&
    a.hostname.toLowerCase() === b.hostname.toLowerCase() &&
    effectivePort(a) === effectivePort(b)
  );
}

/**
 * TLS downgrade: an encrypted origin (https/wss) initiating a request toward a
 * plaintext origin (http/ws). Per the task statement this clears the referrer
 * regardless of the policy in force ("从加密地址降到明文时清空").
 */
export function isTlsDowngrade(fromUrl, toUrl) {
  const encrypted = fromUrl.protocol === 'https:' || fromUrl.protocol === 'wss:';
  const plaintext = toUrl.protocol === 'http:' || toUrl.protocol === 'ws:';
  return encrypted && plaintext;
}

/**
 * Sanitize a URL for emission as a referrer value:
 *   - origin level  -> scheme://host[:port] (default ports omitted)
 *   - full level    -> the whole URL minus userinfo and fragment
 * Returns null when the URL cannot represent an origin.
 */
export function serializeForEmission(url, level) {
  const origin = `${url.protocol}//${url.hostname}${url.port ? `:${url.port}` : ''}`;
  if (level === 'origin') return `${origin}/`;
  if (level === 'full') {
    const copy = new URL(url.href);
    copy.username = '';
    copy.password = '';
    copy.hash = '';
    return copy.href;
  }
  return null;
}
