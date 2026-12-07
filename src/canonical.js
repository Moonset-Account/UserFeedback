import crypto from 'node:crypto';

/**
 * Deterministic canonicalization for values that may contain BigInt integers.
 * BigInts are tagged as strings so two equal integers always hash identically.
 */
export function canonicalize(value) {
  if (typeof value === 'bigint') {
    return { $bigint: value.toString(10) };
  }
  if (value === null || typeof value !== 'object') {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map(canonicalize);
  }

  const result = {};
  for (const key of Object.keys(value).sort()) {
    const item = value[key];
    if (item === undefined) continue;
    result[key] = canonicalize(item);
  }
  return result;
}

export function canonicalJSON(value) {
  return JSON.stringify(canonicalize(value));
}

export function sha256Canonical(value) {
  return crypto.createHash('sha256').update(canonicalJSON(value), 'utf8').digest('hex');
}

export function sha256Text(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

export function randomId(prefix) {
  return `${prefix}_${crypto.randomBytes(10).toString('hex')}`;
}
