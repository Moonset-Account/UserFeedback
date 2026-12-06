// Deterministic canonical JSON and SHA-256 fingerprints.
// Object keys are sorted recursively so that semantically equal specs and
// transcripts always hash / serialize identically regardless of key order.

import { createHash } from 'node:crypto';

/** Deeply sort plain objects; arrays keep their order; JSON-safe values only. */
export function canonicalize(value) {
  if (Array.isArray(value)) {
    return value.map(canonicalize);
  }
  if (value !== null && typeof value === 'object') {
    const out = {};
    for (const key of Object.keys(value).sort()) {
      out[key] = canonicalize(value[key]);
    }
    return out;
  }
  return value;
}

/** Stable compact JSON string with sorted object keys. */
export function canonicalStringify(value) {
  return JSON.stringify(canonicalize(value));
}

export function sha256Hex(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

/** SHA-256 hex fingerprint of the canonical form of a JSON-safe value. */
export function hashCanonical(value) {
  return sha256Hex(canonicalStringify(value));
}
