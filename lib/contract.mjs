/**
 * Node-only publication contract. This file is NOT in the server allow-list,
 * so the forbidden marker literals never appear in any public response.
 *
 * The asset builder, the server wrapper and the tests import from here.
 */
import { MANIFEST_BYTES, COVER_BYTES } from '../public/core.mjs';

export { MANIFEST_BYTES, COVER_BYTES };

export const PUBLIC_BUDGET_BYTES = MANIFEST_BYTES * 2 + COVER_BYTES;
export const COVER_PATH = '/assets/cover.bin';
export const MANIFEST_PATHS = Object.freeze({
  en: '/data/en.json',
  fr: '/data/fr.json',
});
export const DOWNLOAD_NAMES = Object.freeze({
  en: 'proof-pack-en.html',
  fr: 'proof-pack-fr.html',
});
export const FIXED_BYTES = Object.freeze({
  '/data/en.json': MANIFEST_BYTES,
  '/data/fr.json': MANIFEST_BYTES,
  '/assets/cover.bin': COVER_BYTES,
});

/** Literals that may only ever occur inside the never-published staff fixture. */
export const FORBIDDEN_MARKERS = Object.freeze([
  'INTERNAL-STAFF-ONLY',
  'data-staff-only',
  'staff-inner-page',
]);

/**
 * Audit tokens used to prove that publishing machinery itself does not leak
 * the internal namespace either (e.g. "staff/" or "/staff").
 */
export const FORBIDDEN_NAMESPACES = Object.freeze(['staff/', '/staff', 'staff-only']);

export const INTERNAL_FIXTURE_DIR = 'fixtures/internal-staff';
export const INTERNAL_FIXTURE_FILES = Object.freeze([
  `${INTERNAL_FIXTURE_DIR}/cover.bin`,
  `${INTERNAL_FIXTURE_DIR}/page.html`,
  `${INTERNAL_FIXTURE_DIR}/staff.json`,
]);

function countOccurrences(text, token) {
  let count = 0;
  let index = text.indexOf(token);
  while (index !== -1) {
    count += 1;
    index = text.indexOf(token, index + token.length);
  }
  return count;
}

export function countForbiddenMarkers(text, tokens = FORBIDDEN_MARKERS) {
  let count = 0;
  for (const token of tokens) count += countOccurrences(text, token);
  return count;
}

export function findForbidden(text, tokens = FORBIDDEN_MARKERS) {
  return tokens.filter((token) => text.includes(token));
}

export function assertMarkerFree(label, text) {
  const hits = findForbidden(text);
  if (hits.length !== 0) {
    throw new Error(`${label} contains forbidden internal marker(s): ${hits.join(', ')}`);
  }
}
