// Precision tracker for the "extra displacement of the body's first character"
// metric. The baseline of a cycle is captured AFTER the column-width reflow and
// the synchronous manifest-driven box update; every later movement counts.

const THRESHOLD_PX = 1;
const EPS = 1e-6;

export class FirstCharTracker {
  /**
   * @param {HTMLElement} anchor element containing exactly the first body char
   */
  constructor(anchor) {
    this.anchor = anchor;
    this.range = document.createRange();
    this.range.selectNodeContents(anchor);
    this.cycles = [];
    this.active = null;
    this._rafId = 0;
    this._loopRunning = false;
    this._tick = this._tick.bind(this);
  }

  /** Glyph rect of the first character (Range rect is tighter than inline box). */
  measure() {
    const rect = this.range.getBoundingClientRect();
    return { x: rect.left, y: rect.top, w: rect.width, h: rect.height };
  }

  /**
   * Open a new measurement cycle at the current (post-reflow) layout.
   * Sampling targets this new active cycle; the previous window closes at the
   * reflow because its baseline belongs to the previous column width.
   */
  beginCycle({ id, from, to, epoch, mode }) {
    // Force a synchronous layout so the baseline reflects the new column width
    // and the manifest-sized boxes, not a stale frame.
    void this.anchor.getBoundingClientRect();
    const baseline = this.measure();
    const cycle = {
      id,
      from,
      to,
      mode,
      epoch,
      startedAt: performance.now(),
      baseline,
      maxDx: 0,
      maxDy: 0,
      maxDeltaPx: 0,
      samples: 0,
      endedAt: null,
      pass: null
    };
    this.cycles.push(cycle);
    this.active = cycle;
    this.sample();
    this._startLoop();
    return cycle;
  }

  /**
   * Sample the anchor against the ACTIVE cycle baseline. Each switch opens a
   * new window; the previous cycle's window ends at that reflow (its baseline
   * belongs to the previous column width and must not absorb the new reflow).
   */
  sample(cycle = this.active) {
    if (!cycle) return;
    const r = this.measure();
    const dx = Math.abs(r.x - cycle.baseline.x);
    const dy = Math.abs(r.y - cycle.baseline.y);
    cycle.maxDx = Math.max(cycle.maxDx, dx);
    cycle.maxDy = Math.max(cycle.maxDy, dy);
    cycle.maxDeltaPx = Math.max(cycle.maxDx, cycle.maxDy);
    cycle.samples += 1;
  }

  _startLoop() {
    if (this._loopRunning) return;
    this._loopRunning = true;
    this._rafId = requestAnimationFrame(this._tick);
  }

  _tick() {
    this.sample();
    this._rafId = requestAnimationFrame(this._tick);
  }

  /** Stop sampling and finalize pass/fail for every cycle. */
  finish() {
    if (this._loopRunning) {
      cancelAnimationFrame(this._rafId);
      this._loopRunning = false;
    }
    this.sample();
    const now = performance.now();
    for (const c of this.cycles) {
      if (c.endedAt === null) c.endedAt = now;
      c.pass = c.maxDeltaPx <= THRESHOLD_PX + EPS;
    }
  }

  get overallMaxDeltaPx() {
    return this.cycles.reduce((m, c) => Math.max(m, c.maxDeltaPx), 0);
  }
}

/** Auxiliary CLS-style observation (should stay 0 because boxes are reserved). */
export function startLayoutShiftCollector() {
  const entries = [];
  let observer = null;
  try {
    observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        entries.push({
          value: entry.value,
          hadRecentInput: entry.hadRecentInput,
          startTime: entry.startTime
        });
      }
    });
    observer.observe({ type: "layout-shift", buffered: true });
  } catch {
    observer = null;
  }
  return {
    entries,
    get score() {
      return entries.reduce((sum, e) => sum + e.value, 0);
    },
    stop() {
      if (observer) observer.disconnect();
    }
  };
}

export { THRESHOLD_PX };
