// Group-identifier accounting for the synthesized public page.
//
// The problem's 37-paragraph sample states:
//   - legacy identifiers that carry the volume name occupy 1554 UTF-8 bytes;
//   - the public file's total budget for the group identifiers is 37 bytes.
//
// The legacy shape used by the old synthesizer is a fixed, readable id:
//   collapsible-proof-group-<卷名>-para-<两位段号>-ctl
// For a two-Han-character volume name (6 UTF-8 bytes) every such id is
// 42 bytes, so 37 ids total 37 * 42 = 1554 bytes.
//
// The replacement assigns one short token per paragraph in *interleaved page
// order*. For the 37-paragraph sample every token is a single ASCII byte
// (a-z then A-K), so the identifier payload totals exactly 37 bytes.

export const TOKEN_ALPHABET =
  'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';

export const CANONICAL_PARAGRAPH_COUNT = 37;
export const CANONICAL_LEGACY_BYTES = 1554;
export const CANONICAL_COMPACT_BUDGET_BYTES = 37;

/** UTF-8 byte length of a string (Chinese characters count 3 bytes each). */
export function utf8Bytes(value) {
  return Buffer.byteLength(String(value), 'utf8');
}

/**
 * Shortest unique base-62 token for a zero-based index.
 * Indices 0..61 yield a single ASCII character; the canonical sample (37)
 * therefore gets one byte per group identifier.
 */
export function compactToken(index) {
  if (!Number.isInteger(index) || index < 0) {
    throw new RangeError(`compactToken expects a non-negative integer, got ${index}`);
  }
  let n = index;
  let token = '';
  do {
    token = TOKEN_ALPHABET[n % TOKEN_ALPHABET.length] + token;
    n = Math.floor(n / TOKEN_ALPHABET.length);
  } while (n > 0);
  return token;
}

/**
 * The old volume-name-bearing group identifier. Kept as the documented legacy
 * scheme so the regression/budget checks can measure the 1554-byte baseline
 * on the same synthetic sample instead of quoting the number.
 */
export function legacyGroupId(volumeName, seq) {
  const padded = String(seq).padStart(2, '0');
  return `collapsible-proof-group-${volumeName}-para-${padded}-ctl`;
}

/**
 * Measure both identifier schemes over entries already in display order.
 *
 * @param {Array<{seq:number, volumeKey:string}>} orderedEntries entries in
 *        interleaved page order (each must carry its volume-local seq).
 * @param {(volumeKey:string) => string} volumeNameOf resolves the public
 *        volume display name used by the legacy scheme.
 */
export function measureIdentifiers(orderedEntries, volumeNameOf) {
  const compact = orderedEntries.map((_, i) => compactToken(i));
  const legacy = orderedEntries.map((entry) =>
    legacyGroupId(volumeNameOf(entry.volumeKey), entry.seq),
  );

  const compactBytes = compact.reduce((sum, token) => sum + utf8Bytes(token), 0);
  const legacyBytes = legacy.reduce((sum, id) => sum + utf8Bytes(id), 0);

  return {
    count: orderedEntries.length,
    compact,
    compactBytes,
    compactMaxTokenBytes: Math.max(0, ...compact.map(utf8Bytes)),
    legacy,
    legacyBytes,
    legacyPerIdentifierBytes: legacy.length ? utf8Bytes(legacy[0]) : 0,
  };
}
