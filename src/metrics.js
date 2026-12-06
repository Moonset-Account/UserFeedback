// Simplified font metrics + contextual shaping.
//
// The metric table is deliberately small and fully deterministic so that every
// line width can be recomputed offline from the published table:
//
//   width(stream) = sum(charWidth(c))
//                 + sum(kerning(c_i, c_{i+1}) for every adjacent pair)
//                 + sum(ligatureAdjustment(match))
//
// where ligatureAdjustment = ligature.width - sum(charWidth of pattern chars).
//
// Ligature rules are matched at every scan position against the whole character
// stream (so a match may cross a token boundary when the composed line stream
// places the two pseudonyms directly adjacent). At one position the rule with
// the highest `priority` wins; ties are resolved by longer pattern first and
// then by declaration order.

import { createHash } from 'node:crypto';

export const METRIC_SCHEMA_VERSION = 1;

/** Round away floating point noise while keeping integer-like values exact. */
export function canonNumber(n) {
  const v = Number(n);
  if (!Number.isFinite(v)) throw new TypeError(`metric value must be finite, got ${n}`);
  return Math.round(v * 1e9) / 1e9;
}

export function codePoints(text) {
  return Array.from(String(text ?? ''));
}

/**
 * Stable JSON serialization with sorted object keys. Used for metric
 * fingerprints and width credentials so digests are reproducible.
 */
export function stableStringify(value) {
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map(stableStringify).join(',')}]`;
  }
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${stableStringify(value[k])}`).join(',')}}`;
}

function pairKey(a, b) {
  return `${a}\u0001${b}`;
}

function normalizePairKey(rawKey) {
  let s = String(rawKey);
  // Accept pair keys written as "av", "a|v" or "a:v".
  if (s.includes('|')) s = s.replaceAll('|', '');
  else if (s.includes(':')) s = s.replaceAll(':', '');
  const cps = codePoints(s);
  if (cps.length !== 2) {
    throw new Error(
      `kerning key ${JSON.stringify(rawKey)} must name exactly two adjacent characters`,
    );
  }
  return pairKey(cps[0], cps[1]);
}

function toKerningEntries(kerning) {
  if (kerning == null) return [];
  if (Array.isArray(kerning)) {
    return kerning.map((entry) => {
      if (typeof entry === 'string') {
        // "av=-40" style is not supported; entries must be objects.
        throw new Error('kerning array entries must be { pair, amount } objects');
      }
      const pair = entry.pair ?? entry.key ?? entry.glyphs;
      if (pair == null) throw new Error('kerning entry missing `pair`');
      const amount = entry.amount ?? entry.value ?? entry.adjustment;
      if (amount == null) throw new Error(`kerning entry ${JSON.stringify(entry)} missing amount`);
      return { key: normalizePairKey(pair), amount: canonNumber(amount), rawPair: pair };
    });
  }
  if (typeof kerning === 'object') {
    return Object.entries(kerning).map(([rawKey, amount]) => ({
      key: normalizePairKey(rawKey),
      amount: canonNumber(amount),
      rawPair: rawKey,
    }));
  }
  throw new TypeError('metrics.kerning must be an object or an array of { pair, amount }');
}

function toLigatureEntries(ligatures) {
  if (ligatures == null) return [];
  if (!Array.isArray(ligatures)) {
    throw new TypeError('metrics.ligatures must be an array of rules');
  }
  return ligatures.map((rule, index) => {
    const r = typeof rule === 'string' ? { pattern: rule } : rule;
    const pattern = String(r.pattern ?? r.from ?? r.text ?? '');
    const patternChars = codePoints(pattern);
    if (patternChars.length === 0) {
      throw new Error(`ligature rule #${index} has an empty pattern`);
    }
    const hasWidth = r.width != null;
    const width = hasWidth ? canonNumber(r.width) : null;
    if (hasWidth && width < 0) {
      throw new Error(`ligature ${JSON.stringify(pattern)} width must be non-negative`);
    }
    const priority = r.priority == null ? 0 : canonNumber(r.priority);
    const id = r.id ?? r.name ?? `lig-${index}`;
    return {
      id: String(id),
      index,
      pattern,
      patternChars,
      width, // null => advance equals sum of constituent char widths
      priority,
    };
  });
}

/**
 * Normalize and validate a metric table. The returned object is safe to pass
 * back into every measurement function (normalization is idempotent via the
 * `__normalized` marker).
 */
export function normalizeMetrics(input) {
  if (input && input.__normalized === true) return input;
  if (input == null || typeof input !== 'object') {
    throw new TypeError('metrics table must be an object');
  }

  const charWidths = new Map();
  const rawCharWidths = input.charWidths ?? input.widths ?? {};
  if (typeof rawCharWidths !== 'object' || Array.isArray(rawCharWidths)) {
    throw new TypeError('metrics.charWidths must be an object mapping one-character keys to widths');
  }
  for (const [ch, w] of Object.entries(rawCharWidths)) {
    const cps = codePoints(ch);
    if (cps.length !== 1) {
      throw new Error(
        `charWidths key ${JSON.stringify(ch)} must be a single character (got ${cps.length} code points)`,
      );
    }
    const width = canonNumber(w);
    if (width < 0) throw new Error(`char width for ${JSON.stringify(ch)} must be non-negative`);
    charWidths.set(cps[0], width);
  }

  const defaultCharWidth = canonNumber(input.defaultCharWidth ?? input.fallbackWidth ?? 0);
  const strictMissing = input.missingCharPolicy === 'throw' || input.strict === true;

  // Space width: explicit spaceWidth wins, otherwise the ' ' char width.
  let spaceWidth;
  if (input.spaceWidth != null) spaceWidth = canonNumber(input.spaceWidth);
  else if (charWidths.has(' ')) spaceWidth = charWidths.get(' ');
  else spaceWidth = defaultCharWidth;
  charWidths.set(' ', spaceWidth);

  const kerning = new Map();
  for (const k of toKerningEntries(input.kerning)) {
    if (kerning.has(k.key)) {
      throw new Error(`duplicate kerning pair ${JSON.stringify(k.rawPair)}`);
    }
    kerning.set(k.key, k.amount);
  }

  const ligatures = toLigatureEntries(input.ligatures)
    .sort((a, b) => {
      if (b.priority !== a.priority) return b.priority - a.priority;
      if (b.patternChars.length !== a.patternChars.length) {
        return b.patternChars.length - a.patternChars.length;
      }
      return a.index - b.index;
    });

  const normalized = {
    __normalized: true,
    schemaVersion: METRIC_SCHEMA_VERSION,
    unitsPerEm: input.unitsPerEm ?? null,
    charWidths,
    defaultCharWidth,
    strictMissing,
    spaceWidth,
    kerning,
    ligatures,
    raw: input,
  };
  return normalized;
}

export function charAdvance(metrics, ch) {
  const m = normalizeMetrics(metrics);
  if (m.charWidths.has(ch)) return m.charWidths.get(ch);
  if (m.strictMissing) {
    throw new Error(`no width for character ${JSON.stringify(ch)} in metrics table`);
  }
  return m.defaultCharWidth;
}

function matchLigatureAt(chars, pos, rules) {
  for (const rule of rules) {
    const len = rule.patternChars.length;
    if (pos + len > chars.length) continue;
    let ok = true;
    for (let k = 0; k < len; k += 1) {
      if (chars[pos + k] !== rule.patternChars[k]) {
        ok = false;
        break;
      }
    }
    if (ok) return rule;
  }
  return null;
}

/**
 * Shape a plain string and return a fully decomposed measurement.
 *
 * The result contains every component needed for a width credential:
 * per-character advances, every applied kerning adjustment and every matched
 * ligature (with priority rule id and its width adjustment).
 */
export function measureText(text, metricsInput) {
  const m = normalizeMetrics(metricsInput);
  const str = String(text ?? '');
  const chars = codePoints(str);

  const charEvents = chars.map((ch, index) => ({
    index,
    char: ch,
    width: charAdvance(m, ch),
  }));

  const baseWidth = charEvents.reduce((sum, c) => sum + c.width, 0);

  const kernings = [];
  let kerningTotal = 0;
  for (let i = 0; i + 1 < chars.length; i += 1) {
    const amount = m.kerning.get(pairKey(chars[i], chars[i + 1]));
    if (amount !== undefined) {
      kernings.push({
        at: i,
        from: chars[i],
        to: chars[i + 1],
        pair: `${chars[i]}${chars[i + 1]}`,
        amount,
      });
      kerningTotal += amount;
    }
  }

  const ligatureMatches = [];
  let ligatureAdjustmentTotal = 0;
  let pos = 0;
  while (pos < chars.length) {
    const rule = matchLigatureAt(chars, pos, m.ligatures);
    if (!rule) {
      pos += 1;
      continue;
    }
    const len = rule.patternChars.length;
    const patternBaseWidth = chars
      .slice(pos, pos + len)
      .reduce((sum, ch) => sum + charAdvance(m, ch), 0);
    const absoluteWidth = rule.width == null ? patternBaseWidth : rule.width;
    const adjustment = canonNumber(absoluteWidth - patternBaseWidth);
    ligatureMatches.push({
      ruleId: rule.id,
      priority: rule.priority,
      pattern: rule.pattern,
      at: pos,
      length: len,
      width: absoluteWidth,
      baseWidth: canonNumber(patternBaseWidth),
      adjustment,
    });
    ligatureAdjustmentTotal += adjustment;
    pos += len;
  }

  const width = canonNumber(baseWidth + kerningTotal + ligatureAdjustmentTotal);

  return {
    text: str,
    width,
    baseWidth: canonNumber(baseWidth),
    kerningTotal: canonNumber(kerningTotal),
    ligatureAdjustmentTotal: canonNumber(ligatureAdjustmentTotal),
    chars: charEvents,
    kernings,
    ligatures: ligatureMatches,
  };
}

/**
 * Fingerprint the metric table itself so a line credential can prove which
 * table produced its width.
 */
export function metricsFingerprint(metricsInput) {
  const m = normalizeMetrics(metricsInput);
  const payload = {
    schemaVersion: m.schemaVersion,
    unitsPerEm: m.unitsPerEm,
    charWidths: [...m.charWidths.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)),
    kerning: [...m.kerning.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)),
    ligatures: m.ligatures.map((l) => ({
      id: l.id,
      pattern: l.pattern,
      width: l.width,
      priority: l.priority,
    })),
    spaceWidth: m.spaceWidth,
    defaultCharWidth: m.defaultCharWidth,
  };
  return createHash('sha256').update(stableStringify(payload), 'utf8').digest('hex');
}
