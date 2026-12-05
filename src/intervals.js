// Half-open integer frame intervals [lo, hi).
// `null` for hi means an open-ended interval [lo, +Infinity).

const INFINITY_END = null;

function isNonNegInt(v) {
  return Number.isInteger(v) && v >= 0;
}

function assertFrame(v, label) {
  if (!isNonNegInt(v)) {
    throw new TypeError(`${label} must be a non-negative integer frame number, got ${String(v)}`);
  }
}

// Validate one interval shape and return a normalized copy {lo, hi}.
function normalizeOne(iv) {
  if (iv === null || typeof iv !== 'object') {
    throw new TypeError('interval must be an object {lo, hi}');
  }
  if (!isNonNegInt(iv.lo)) {
    throw new TypeError(`interval.lo must be a non-negative integer, got ${String(iv.lo)}`);
  }
  if (iv.hi !== INFINITY_END && !isNonNegInt(iv.hi)) {
    throw new TypeError(`interval.hi must be a non-negative integer or null, got ${String(iv.hi)}`);
  }
  if (iv.hi !== INFINITY_END && iv.hi < iv.lo) {
    throw new RangeError(`interval [${iv.lo}, ${iv.hi}) has hi < lo`);
  }
  return { lo: iv.lo, hi: iv.hi };
}

// Normalize a list of intervals: drop empty ones, sort, and merge
// touching/overlapping intervals. Never mutates the input.
function normalize(intervals) {
  if (!Array.isArray(intervals)) {
    throw new TypeError('intervals must be an array');
  }
  const valid = [];
  for (const iv of intervals) {
    const n = normalizeOne(iv);
    // Empty half-open intervals carry no frames and are discarded.
    if (n.hi !== INFINITY_END && n.hi === n.lo) continue;
    valid.push(n);
  }
  valid.sort((a, b) => a.lo - b.lo || (a.hi === null ? 1 : b.hi === null ? -1 : a.hi - b.hi));
  const merged = [];
  for (const iv of valid) {
    const last = merged[merged.length - 1];
    if (!last) {
      merged.push({ ...iv });
      continue;
    }
    const lastOpen = last.hi === null;
    if (lastOpen) break; // an open-ended interval absorbs everything after it
    if (iv.hi === null) {
      if (iv.lo <= last.hi) {
        last.hi = null; // last reaches iv.lo, union becomes open-ended
      } else {
        merged.push({ ...iv });
      }
      continue;
    }
    if (iv.lo <= last.hi) {
      if (iv.hi > last.hi) last.hi = iv.hi;
    } else {
      merged.push({ ...iv });
    }
  }
  return merged;
}

// Union of two interval lists (normalized result).
function union(a, b) {
  return normalize([...a, ...b]);
}

// Strict subset check: every frame of a is covered by b.
function isSubset(a, b) {
  const bb = normalize(b);
  for (const iv of normalize(a)) {
    let cursor = iv.lo;
    const end = iv.hi; // null means open
    let covered = false;
    for (const c of bb) {
      if (c.hi !== null && c.hi <= cursor) continue;
      if (c.lo > cursor) break;
      // c covers starting at cursor
      if (end === null) {
        if (c.hi === null) { covered = true; break; }
        cursor = c.hi;
        continue;
      }
      if (c.hi === null || c.hi >= end) { covered = true; break; }
      cursor = c.hi;
    }
    if (!covered) return false;
  }
  return true;
}

// Difference a \\ b: frames covered by a but not by b (normalized result).
function subtract(a, b) {
  const aa = normalize(a);
  const bb = normalize(b);
  const out = [];
  for (const iv of aa) {
    let pieces = [{ ...iv }];
    for (const cut of bb) {
      const next = [];
      for (const p of pieces) {
        const pEnd = p.hi;
        // No overlap cases.
        if (cut.lo >= (pEnd === null ? Infinity : pEnd)) { next.push(p); continue; }
        if (cut.hi !== null && cut.hi <= p.lo) { next.push(p); continue; }
        // Left remainder.
        if (cut.lo > p.lo) next.push({ lo: p.lo, hi: Math.min(cut.lo, pEnd === null ? cut.lo : pEnd) });
        // Right remainder.
        if (cut.hi !== null) {
          if (pEnd === null) {
            if (cut.hi > cut.lo) next.push({ lo: Math.max(cut.hi, p.lo), hi: null });
          } else if (cut.hi < pEnd) {
            next.push({ lo: Math.max(cut.hi, p.lo), hi: pEnd });
          }
        }
      }
      pieces = next;
      if (pieces.length === 0) break;
    }
    out.push(...pieces);
  }
  return normalize(out);
}

// Highest frame index covered, or null when any interval is open-ended / empty.
function maxEnd(intervals) {
  let max = null;
  for (const iv of normalize(intervals)) {
    if (iv.hi === null) return null;
    if (max === null || iv.hi > max) max = iv.hi;
  }
  return max;
}

// First frame from which every frame >= frame is covered by the intervals.
// Returns null if the coverage does not extend to infinity (unknown tail),
// or if the input is empty.
function quietFrom(intervals) {
  const ivs = normalize(intervals);
  if (ivs.length === 0) return null;
  const last = ivs[ivs.length - 1];
  if (last.hi !== null) return null;
  // Verify contiguous coverage from the first interval up to the open end.
  let cursor = ivs[0].lo;
  for (const iv of ivs) {
    if (iv.lo > cursor) return null;
    if (iv.hi === null) return cursor;
    cursor = iv.hi;
  }
  return null;
}

// Clip a normalized interval list to [lo, hi); hi === null means no upper bound.
function clip(intervals, lo, hi) {
  assertFrame(lo, 'clip lo');
  if (hi !== null) assertFrame(hi, 'clip hi');
  const out = [];
  for (const iv of normalize(intervals)) {
    const nlo = Math.max(iv.lo, lo);
    const nhi = iv.hi === null ? hi : (hi === null ? iv.hi : Math.min(iv.hi, hi));
    if (nhi === null) {
      out.push({ lo: nlo, hi: null });
    } else if (nhi > nlo) {
      out.push({ lo: nlo, hi: nhi });
    }
  }
  return normalize(out);
}

export {
  INFINITY_END,
  isNonNegInt,
  assertFrame,
  normalize,
  union,
  isSubset,
  subtract,
  maxEnd,
  quietFrom,
  clip,
};
