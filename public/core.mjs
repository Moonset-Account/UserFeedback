/**
 * Shared core for the offline proof pack.
 *
 * Runs unmodified in the browser (app.js) and in Node (tests, build script).
 * No DOM access, no Node builtins.
 */

export const LOCALES = Object.freeze(['en', 'fr']);

export const MANIFEST_BYTES = 512;
export const COVER_BYTES = 4096;
export const COVER_PATH = '/assets/cover.bin';
export const MANIFEST_PATHS = Object.freeze({
  en: '/data/en.json',
  fr: '/data/fr.json',
});

// NOTE: this module is served to the browser, so it intentionally contains no
// internal marker literals. Marker enforcement lives in lib/contract.mjs
// (Node-only, never served) and in the server/tests.
//
// The manifest schema validator also rejects path traversal and any cover path
// other than the single approved one, so an injected manifest cannot point the
// offline copy at an internal resource.

const DOWNLOAD_NAME = Object.freeze({
  en: 'proof-pack-en.html',
  fr: 'proof-pack-fr.html',
});

const OFFLINE_LABELS = Object.freeze({
  en: {
    kicker: 'Offline proof pack',
    coverAlt: 'Shared cover image for the English proof pack',
    pagesHeading: 'Approved public pages',
    pageNames: { cover: 'Cover', colophon: 'Colophon' },
    note: 'This standalone copy embeds its cover and needs no network.',
    localeName: 'English',
  },
  fr: {
    kicker: 'Pack de preuve hors ligne',
    coverAlt: 'Image de couverture partagée du pack de preuve français',
    pagesHeading: 'Pages publiques approuvées',
    pageNames: { cover: 'Couverture', colophon: 'Colophon' },
    note: 'Cette copie autonome intègre sa couverture et ne nécessite aucun réseau.',
    localeName: 'Français',
  },
});

export class ProofPackError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'ProofPackError';
    this.code = code;
  }
}

export function byteLength(text) {
  return new TextEncoder().encode(text).byteLength;
}

export function bytesToHex(bytes) {
  let hex = '';
  for (const byte of bytes) hex += byte.toString(16).padStart(2, '0');
  return hex;
}

export async function sha256Hex(bytes) {
  const view = new Uint8Array(bytes);
  const digest = await globalThis.crypto.subtle.digest('SHA-256', view);
  return bytesToHex(new Uint8Array(digest));
}

export function bytesToBase64(bytes) {
  const view = new Uint8Array(bytes);
  if (typeof Buffer !== 'undefined' && typeof Buffer.from === 'function') {
    return Buffer.from(view.buffer, view.byteOffset, view.byteLength).toString('base64');
  }
  const chunk = 0x8000;
  let binary = '';
  for (let offset = 0; offset < view.length; offset += chunk) {
    binary += String.fromCharCode(...view.subarray(offset, offset + chunk));
  }
  return btoa(binary);
}

/**
 * Validate a raw manifest payload against the locale that was requested.
 * Returns a frozen manifest object or throws ProofPackError.
 */
export function parseManifestText(text, expectedLocale) {
  if (!LOCALES.includes(expectedLocale)) {
    throw new ProofPackError('locale', `unsupported locale: ${expectedLocale}`);
  }
  const bytes = byteLength(text);
  if (bytes !== MANIFEST_BYTES) {
    throw new ProofPackError(
      'bytes',
      `manifest for ${expectedLocale} is ${bytes} bytes, expected ${MANIFEST_BYTES}`,
    );
  }

  let manifest;
  try {
    manifest = JSON.parse(text);
  } catch (error) {
    throw new ProofPackError('json', `manifest for ${expectedLocale} is not valid JSON`);
  }
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
    throw new ProofPackError('schema', 'manifest must be a JSON object');
  }
  if (manifest.schema !== 'proof-pack/1') {
    throw new ProofPackError('schema', 'unexpected manifest schema');
  }
  if (manifest.locale !== expectedLocale) {
    throw new ProofPackError(
      'locale-mismatch',
      `requested ${expectedLocale} but received ${String(manifest.locale)}`,
    );
  }
  if (typeof manifest.title !== 'string' || manifest.title.length === 0 || manifest.title.length > 120) {
    throw new ProofPackError('schema', 'manifest title is invalid');
  }
  const cover = manifest.cover;
  if (!cover || typeof cover !== 'object') {
    throw new ProofPackError('schema', 'manifest cover is missing');
  }
  if (cover.path !== COVER_PATH || cover.type !== 'image/png') {
    throw new ProofPackError('schema', 'manifest cover path/type is not the approved one');
  }
  if (cover.bytes !== COVER_BYTES) {
    throw new ProofPackError('schema', 'manifest cover size is not approved');
  }
  if (!Number.isInteger(cover.width) || !Number.isInteger(cover.height) ||
      cover.width <= 0 || cover.height <= 0) {
    throw new ProofPackError('schema', 'manifest cover dimensions are invalid');
  }
  if (typeof cover.sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(cover.sha256)) {
    throw new ProofPackError('schema', 'manifest cover digest is invalid');
  }
  if (!Array.isArray(manifest.approvedPages) || manifest.approvedPages.length === 0) {
    throw new ProofPackError('schema', 'manifest approvedPages must be a non-empty array');
  }
  const seen = new Set();
  for (const page of manifest.approvedPages) {
    if (!page || typeof page !== 'object') {
      throw new ProofPackError('schema', 'approved page entry is invalid');
    }
    if (typeof page.id !== 'string' || !/^[a-z0-9-]{1,32}$/.test(page.id)) {
      throw new ProofPackError('schema', 'approved page id is invalid');
    }
    if (page.kind !== 'cover' && page.kind !== 'public') {
      throw new ProofPackError('schema', `approved page kind is not public: ${page.kind}`);
    }
    if (seen.has(page.id)) throw new ProofPackError('schema', 'duplicate approved page id');
    seen.add(page.id);
  }
  if (!manifest.download || manifest.download.filename !== DOWNLOAD_NAME[expectedLocale]) {
    throw new ProofPackError('schema', 'manifest download filename is invalid for the locale');
  }
  if (typeof manifest._padding !== 'string' || !/^0*$/.test(manifest._padding)) {
    throw new ProofPackError('schema', 'manifest padding is invalid');
  }
  return Object.freeze(manifest);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/**
 * Build the self-contained offline copy of one locale's public manifest.
 * The cover is embedded as a data URI; nothing external is referenced.
 */
export function buildOfflineDocument(manifest, coverBytes) {
  if (!manifest || !LOCALES.includes(manifest.locale)) {
    throw new ProofPackError('locale', 'cannot build an offline document without a public locale');
  }
  const bytes = new Uint8Array(coverBytes);
  if (bytes.byteLength !== COVER_BYTES) {
    throw new ProofPackError(
      'cover',
      `cover is ${bytes.byteLength} bytes, expected ${COVER_BYTES}`,
    );
  }
  const labels = OFFLINE_LABELS[manifest.locale];
  const coverBase64 = bytesToBase64(bytes);
  const pageItems = manifest.approvedPages
    .map((page) => `<li data-page-id="${escapeHtml(page.id)}">${escapeHtml(
      labels.pageNames[page.id] ?? page.id,
    )}</li>`)
    .join('');

  const html = `<!doctype html>
<html lang="${manifest.locale}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="proof-pack" content="offline-copy">
<meta name="proof-locale" content="${manifest.locale}">
<meta name="proof-cover-sha256" content="${manifest.cover.sha256}">
<meta name="proof-cover-bytes" content="${COVER_BYTES}">
<title>${escapeHtml(manifest.title)}</title>
<style>
:root { color-scheme: light dark; }
body { margin: 0; font: 16px/1.5 ui-sans-serif, system-ui, sans-serif; background: #f6f3ec; color: #17343a; }
main { max-width: 44rem; margin: 0 auto; padding: 2rem 1.25rem 3rem; }
.kicker { text-transform: uppercase; letter-spacing: .08em; font-size: .75rem; color: #4b6b70; margin: 0 0 .25rem; }
h1 { font-size: 1.6rem; margin: 0 0 1rem; }
img { width: 100%; max-width: 256px; height: auto; border-radius: .5rem; border: 1px solid #cdd8d5; image-rendering: pixelated; }
section { margin-top: 1.5rem; }
h2 { font-size: 1rem; margin: 0 0 .5rem; }
ul { margin: 0; padding-left: 1.25rem; }
footer { margin-top: 2rem; font-size: .8rem; color: #587075; }
</style>
</head>
<body data-proof-kind="offline-copy">
<main>
<p class="kicker">${escapeHtml(labels.kicker)} · ${escapeHtml(labels.localeName)}</p>
<h1>${escapeHtml(manifest.title)}</h1>
<img alt="${escapeHtml(labels.coverAlt)}" width="${manifest.cover.width}" height="${manifest.cover.height}" src="data:image/png;base64,${coverBase64}">
<section>
<h2>${escapeHtml(labels.pagesHeading)}</h2>
<ul>${pageItems}</ul>
</section>
<footer>${escapeHtml(labels.note)}<br>locale=${manifest.locale} · cover=${COVER_BYTES} B · sha256=${manifest.cover.sha256}</footer>
</main>
</body>
</html>
`;

  const violations = collectExternalReferences(html);
  if (violations.length !== 0) {
    throw new ProofPackError(
      'external-reference',
      `offline document is not self-contained: ${violations.join('; ')}`,
    );
  }
  return html;
}

/**
 * Conservatively report anything that would need a server or network to render.
 * Only data: URIs and same-document fragments are accepted.
 */
export function collectExternalReferences(html) {
  const violations = [];
  if (/<script\b/i.test(html)) violations.push('script tag');
  if (/<link\b/i.test(html)) violations.push('link tag');
  if (/<iframe\b/i.test(html)) violations.push('iframe tag');
  if (/@import/i.test(html)) violations.push('css import');
  if (/\burl\s*\(/i.test(html)) violations.push('css url()');

  const attribute = /\b(?:src|href|poster|action|srcset)\s*=\s*"([^"]*)"/gi;
  const values = [...html.matchAll(attribute)].map((match) => match[1].trim());
  const single = /\b(?:src|href|poster|action|srcset)\s*=\s*'([^']*)'/gi;
  values.push(...[...html.matchAll(single)].map((match) => match[1].trim()));

  for (const value of values) {
    if (value === '') continue;
    const allowed = value.startsWith('data:') || value.startsWith('#');
    if (!allowed) violations.push(`attribute reference: ${value.slice(0, 80)}`);
  }

  // Strip data: URIs and fragment values before looking for absolute URLs so
  // that base64 payloads cannot produce false positives.
  let text = html;
  for (const match of [...html.matchAll(attribute)]) {
    text = text.replace(match[0], '');
  }
  const scheme = /(?:https?:)?\/\/[a-z0-9.-]+/i;
  if (scheme.test(text)) violations.push('absolute URL in markup');
  return violations;
}

/**
 * Fetch, validate, cache and account for the two public manifests and the
 * shared cover. Cache hits and in-flight deduplication transfer zero bytes.
 */
export class ManifestLoader {
  #fetch;
  #delayMs;
  #manifests = new Map();
  #manifestInflight = new Map();
  #cover = null;
  #coverInflight = null;
  #usage = new Map();

  constructor({ fetchImpl, delayMs = 0 } = {}) {
    // Bind the receiver explicitly: browsers throw "Illegal invocation" when
    // the global fetch is destructured and called bare.
    this.#fetch = fetchImpl
      ? (input, init) => fetchImpl(input, init)
      : (input, init) => globalThis.fetch(input, init);
    if (typeof fetchImpl !== 'function' && typeof globalThis.fetch !== 'function') {
      throw new ProofPackError('config', 'fetch implementation is required');
    }
    this.#delayMs = clampDelay(delayMs);
  }

  usage() {
    const entries = [...this.#usage.entries()].map(([key, value]) => ({
      key,
      url: value.url,
      bytes: value.bytes,
    }));
    const totalBytes = entries.reduce((sum, entry) => sum + entry.bytes, 0);
    return { entries, totalBytes };
  }

  getCachedManifest(locale) {
    return this.#manifests.get(locale) ?? null;
  }

  async loadManifest(locale, { delayMs = this.#delayMs } = {}) {
    if (!LOCALES.includes(locale)) {
      throw new ProofPackError('locale', `unsupported locale: ${locale}`);
    }
    const cached = this.#manifests.get(locale);
    if (cached) return cached;
    const inflight = this.#manifestInflight.get(locale);
    if (inflight) return inflight;

    const base = MANIFEST_PATHS[locale];
    const effectiveDelay = clampDelay(delayMs);
    const url = effectiveDelay > 0 ? `${base}?delay=${effectiveDelay}` : base;
    const task = (async () => {
      const response = await this.#fetch(url, {
        cache: 'no-store',
        headers: { accept: 'application/json' },
        credentials: 'omit',
        redirect: 'error',
        referrerPolicy: 'no-referrer',
      });
      if (!response.ok) {
        throw new ProofPackError('http', `manifest ${locale} returned HTTP ${response.status}`);
      }
      const buffer = await response.arrayBuffer();
      const text = new TextDecoder('utf-8', { fatal: true }).decode(buffer);
      const manifest = parseManifestText(text, locale);
      this.#manifests.set(locale, manifest);
      this.#record(`manifest:${locale}`, base, buffer.byteLength);
      return manifest;
    })();

    this.#manifestInflight.set(locale, task);
    try {
      return await task;
    } finally {
      this.#manifestInflight.delete(locale);
    }
  }

  async loadCover(manifest) {
    if (!manifest || manifest.cover.path !== COVER_PATH) {
      throw new ProofPackError('cover', 'cover path is not the approved one');
    }
    if (this.#cover) return this.#cover;
    if (this.#coverInflight) return this.#coverInflight;

    const task = (async () => {
      const response = await this.#fetch(COVER_PATH, {
        cache: 'no-store',
        headers: { accept: 'image/png' },
        credentials: 'omit',
        redirect: 'error',
        referrerPolicy: 'no-referrer',
      });
      if (!response.ok) {
        throw new ProofPackError('http', `cover returned HTTP ${response.status}`);
      }
      const buffer = await response.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      if (bytes.byteLength !== COVER_BYTES) {
        throw new ProofPackError(
          'cover',
          `cover is ${bytes.byteLength} bytes, expected ${COVER_BYTES}`,
        );
      }
      const digest = await sha256Hex(bytes);
      if (digest !== manifest.cover.sha256) {
        throw new ProofPackError('cover', 'cover digest does not match the manifest');
      }
      this.#record('cover', COVER_PATH, bytes.byteLength);
      const cover = Object.freeze({ bytes, sha256: digest });
      this.#cover = cover;
      return cover;
    })();

    this.#coverInflight = task;
    try {
      return await task;
    } finally {
      this.#coverInflight = null;
    }
  }

  #record(key, url, bytes) {
    const previous = this.#usage.get(key);
    if (previous) {
      previous.bytes += bytes;
    } else {
      this.#usage.set(key, { url, bytes });
    }
  }
}

function clampDelay(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return 0;
  return Math.min(Math.floor(number), 3000);
}

/**
 * Locale selection with a monotonically increasing token. A response is only
 * applied if it belongs to the most recent request *and* carries that locale.
 * This is what stops a late French manifest from overwriting the English
 * download link after the user has switched back.
 */
export class LocaleSelection {
  #loader;
  #seq = 0;
  #listeners = new Set();
  #state;

  constructor({ loader }) {
    if (!loader) throw new ProofPackError('config', 'loader is required');
    this.#loader = loader;
    this.#state = {
      locale: null,
      requestedLocale: null,
      seq: 0,
      pending: false,
      staleIgnored: 0,
      appliedCount: 0,
      error: null,
      title: '',
      downloadFilename: '',
      downloadHtml: '',
      coverSha256: '',
      coverBytes: 0,
      manifestBytes: 0,
      approvedPages: [],
    };
  }

  get state() {
    return { ...this.#state, approvedPages: [...this.#state.approvedPages] };
  }

  subscribe(listener) {
    this.#listeners.add(listener);
    return () => this.#listeners.delete(listener);
  }

  /** Request a locale. Out-of-order responses are ignored, never applied. */
  async select(locale, options = {}) {
    if (!LOCALES.includes(locale)) {
      throw new ProofPackError('locale', `unsupported locale: ${locale}`);
    }
    const seq = ++this.#seq;
    this.#patch({ requestedLocale: locale, seq, pending: true, error: null });

    const isCurrent = () => seq === this.#seq && this.#state.requestedLocale === locale;

    try {
      const manifest = await this.#loader.loadManifest(locale, options);
      if (!isCurrent()) return this.#discard('stale');

      const cover = await this.#loader.loadCover(manifest);
      if (!isCurrent()) return this.#discard('stale');

      const html = buildOfflineDocument(manifest, cover.bytes);
      if (!isCurrent()) return this.#discard('stale');

      this.#patch({
        locale,
        pending: false,
        error: null,
        title: manifest.title,
        downloadFilename: manifest.download.filename,
        downloadHtml: html,
        coverSha256: manifest.cover.sha256,
        coverBytes: cover.bytes.byteLength,
        manifestBytes: MANIFEST_BYTES,
        approvedPages: manifest.approvedPages.map((page) => page.id),
        appliedCount: this.#state.appliedCount + 1,
      });
      return { applied: true, locale, seq };
    } catch (error) {
      if (!isCurrent()) return this.#discard('stale-error');
      this.#patch({
        pending: false,
        error: {
          code: error instanceof ProofPackError ? error.code : 'unknown',
          message: error instanceof Error ? error.message : 'unknown error',
        },
      });
      return { applied: false, reason: 'error', error };
    }
  }

  #discard(reason) {
    this.#patch({ staleIgnored: this.#state.staleIgnored + 1 });
    return { applied: false, reason };
  }

  #patch(patch) {
    this.#state = { ...this.#state, ...patch };
    for (const listener of this.#listeners) {
      try {
        listener(this.state);
      } catch {
        // A broken listener must not break selection.
      }
    }
  }
}

export { DOWNLOAD_NAME, OFFLINE_LABELS };
