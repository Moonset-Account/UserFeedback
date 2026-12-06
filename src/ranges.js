/**
 * Half-open interval helpers. Every interval is [start, end) over unsigned
 * 64-bit addresses; `start < end` is guaranteed by callers before these
 * predicates run.
 */

export function contains(interval, address) {
  return interval.start <= address && address < interval.end;
}

export function findContaining(intervals, address) {
  for (const interval of intervals) {
    if (contains(interval, address)) {
      return interval;
    }
  }
  return null;
}

export function containedIn(child, parents) {
  return parents.some((parent) => parent.start <= child.start && child.end <= parent.end);
}

export function intervalsOverlap(a, b) {
  return a.start < b.end && b.start < a.end;
}

export function intervalToJson(interval) {
  return {
    start: `0x${interval.start.toString(16)}`,
    end: `0x${interval.end.toString(16)}`,
  };
}
