// Locate the segment containing a playback position.
// boundaries[] has length N+1 and is strictly increasing; segments cover
// [boundaries[i], boundaries[i+1]). The final segment is inclusive at its end.

export function findSegmentIndex(time, boundaries) {
  const n = boundaries.length - 1;
  if (time < boundaries[0] || time > boundaries[n]) {
    return -1;
  }
  // Binary search: largest i whose start boundary is <= time.
  let lo = 0;
  let hi = n;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (boundaries[mid] <= time) {
      lo = mid;
    } else {
      hi = mid - 1;
    }
  }
  return lo;
}

// Given the current segment, return the index holding the previous sentence.
// Landing exactly on a segment start must reach the tail sentence of the
// previous segment; before the very first segment there is no previous cue.
export function previousSegmentIndex(currentIndex) {
  return currentIndex > 0 ? currentIndex - 1 : -1;
}

export function clampTime(time, boundaries) {
  const n = boundaries.length - 1;
  if (time < boundaries[0]) return boundaries[0];
  if (time > boundaries[n]) return boundaries[n];
  return time;
}
