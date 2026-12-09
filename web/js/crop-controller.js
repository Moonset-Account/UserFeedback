// CropController — the fix under test.
//
// In "fixed" mode every response belongs to a round epoch. A response is
// applied to the shared <img> ONLY when its epoch is still the current one;
// stale column-width responses (the old narrow round arriving after the
// wide switch, or vice versa) are counted and discarded without touching
// src, width or height. Layout boxes are always reserved from the first-screen
// manifest and never rewritten by response intrinsic dimensions.
//
// In "buggy" mode the same timeline runs the naive behaviour: no epoch check
// and response intrinsics overwrite the manifest box. It exists as a negative
// control so the <=1px metric and the assertions are proven to have teeth.

import { delayFor, fetchCropBlob, decodeBlob } from "./net.js";
import { THRESHOLD_PX } from "./metrics.js";

const EPS = 1e-6;

export class CropController {
  constructor({ manifest, records, tracker, impl = "fixed", seed = 20261209,
    initialMode = "narrow", layoutCollector = null, onEvent = null, onSettled = null }) {
    this.manifest = manifest;
    this.records = records;
    this.tracker = tracker;
    this.impl = impl;
    this.seed = seed;
    this.layoutCollector = layoutCollector;
    this.onEvent = onEvent;
    this.onSettled = onSettled;

    this.epoch = 0;
    this.currentMode = initialMode;
    this.pendingJobs = 0;

    this.report = {
      config: { impl, seed, initialMode, recordCount: records.length },
      status: "running",
      startedAt: null,
      settledAt: null,
      currentMode: initialMode,
      epoch: 0,
      thresholdPx: THRESHOLD_PX,
      records: records.map((r) => ({
        index: r.index,
        id: r.id,
        orientation: r.orientation,
        expectedMode: initialMode,
        appliedVariant: null,
        loaded: false,
        natural: null,
        box: null,
        lastOutcome: "pending"
      })),
      events: [],
      cycles: tracker.cycles,
      totals: { requests: 0, applies: 0, staleRejected: 0, staleAppliedBuggy: 0, errors: 0 },
      layoutShiftScore: 0,
      checks: null,
      verdict: null
    };
    // Mirror live record fields onto report.records by index.
    this._reportByIndex = new Map(this.report.records.map((r) => [r.index, r]));
    if (typeof window !== "undefined") window.__REPORT__ = this.report;
  }

  _emit(event) {
    event.at = performance.now();
    this.report.events.push(event);
    if (this.report.events.length > 4000) this.report.events.splice(0, this.report.events.length - 4000);
    if (this.onEvent) {
      try { this.onEvent(event); } catch { /* panel errors must not break loading */ }
    }
  }

  /** Synchronously reserve the exact manifest box for one figure. */
  applyManifestSpec(record, mode) {
    const spec = this.manifest.figures[record.index][mode];
    const img = record.img;
    img.setAttribute("width", String(spec.w));
    img.setAttribute("height", String(spec.h));
    img.style.width = `${spec.w}px`;
    img.style.height = `${spec.h}px`;
    img.dataset.mode = mode;
    img.dataset.spec = `${spec.w}x${spec.h}`;
    if (record.badge) record.badge.textContent = `${mode === "narrow" ? "窄" : "宽"} ${spec.w}×${spec.h}`;
    if (record.cap) {
      const f = this.manifest.figures[record.index];
      record.cap.textContent =
        `图 ${String(record.index + 1).padStart(2, "0")} · ${f.orientation === "landscape" ? "横图" : "竖图"}` +
        ` · 窄版 ${f.narrow.w}×${f.narrow.h} / 宽版 ${f.wide.w}×${f.wide.h}`;
    }
    const rr = this._reportByIndex.get(record.index);
    if (rr) rr.expectedMode = mode;
  }

  /** Boot the first round for the initial column width. */
  startInitial(mode, profile = "boot") {
    this.currentMode = mode;
    this.report.currentMode = mode;
    this.report.startedAt = performance.now();
    document.documentElement.dataset.mode = mode;
    for (const rec of this.records) this.applyManifestSpec(rec, mode);

    this.epoch = 1;
    this.report.epoch = 1;
    this.tracker.beginCycle({ id: 1, from: null, to: mode, epoch: 1, mode });
    this._emit({ type: "switch", reason: "initial", epoch: 1, from: null, to: mode, profile });
    return this._runRound(1, mode, profile);
  }

  /**
   * Switch column width: synchronously apply the new manifest dimensions to
   * every figure, open a fresh measurement baseline, then load the new round.
   */
  switchTo(mode, { profile = "interactive", reason = "manual" } = {}) {
    if (mode !== "narrow" && mode !== "wide") throw new Error(`unknown mode ${mode}`);
    if (mode === this.currentMode) return { skipped: true, reason: "same-mode" };

    const from = this.currentMode;
    const epoch = this.epoch + 1;
    this.epoch = epoch;
    this.currentMode = mode;
    this.report.currentMode = mode;
    this.report.epoch = epoch;
    this.report.status = "running";
    this.report.settledAt = null;

    // The normal reflow ends here: all boxes are updated from the manifest in
    // the same synchronous task, before any new image response can arrive.
    document.documentElement.dataset.mode = mode;
    for (const rec of this.records) this.applyManifestSpec(rec, mode);

    this.tracker.beginCycle({ id: epoch, from, to: mode, epoch, mode });
    this._emit({ type: "switch", reason, epoch, from, to: mode, profile });
    const round = this._runRound(epoch, mode, profile);
    return { skipped: false, epoch, round };
  }

  _runRound(epoch, mode, profile) {
    const jobs = this.records.map((rec) => this._runOne(rec, epoch, mode, profile));
    return Promise.allSettled(jobs).then((results) => {
      const cycle = this.tracker.cycles.find((c) => c.epoch === epoch);
      if (cycle) cycle.roundCompleteAt = performance.now();
      this._emit({
        type: "round-complete", epoch, mode, profile,
        fulfilled: results.filter((r) => r.status === "fulfilled").length,
        total: results.length
      });
      return results;
    });
  }

  async _runOne(rec, epoch, mode, profile) {
    this.pendingJobs += 1;
    const spec = this.manifest.figures[rec.index][mode];
    const delayMs = delayFor(profile, rec.index, this.seed);
    const rr = this._reportByIndex.get(rec.index);
    this.report.totals.requests += 1;
    this._emit({
      type: "request", id: rec.id, index: rec.index, mode, epoch, profile, delayMs
    });

    try {
      const blob = await fetchCropBlob(spec.src, delayMs);

      // Guard point 1: response delivered.
      if (this.impl === "fixed" && epoch !== this.epoch) {
        this.report.totals.staleRejected += 1;
        if (rr) rr.lastOutcome = "stale-rejected";
        this._emit({ type: "stale-reject", id: rec.id, index: rec.index, mode, epoch,
          currentEpoch: this.epoch, phase: "response" });
        this.tracker.sample();
        return;
      }

      const decoded = await decodeBlob(blob);

      // Guard point 2: decoded; a newer switch may have happened meanwhile.
      if (this.impl === "fixed" && epoch !== this.epoch) {
        URL.revokeObjectURL(decoded.url);
        this.report.totals.staleRejected += 1;
        if (rr) rr.lastOutcome = "stale-rejected";
        this._emit({ type: "stale-reject", id: rec.id, index: rec.index, mode, epoch,
          currentEpoch: this.epoch, phase: "decode" });
        this.tracker.sample();
        return;
      }

      const img = rec.img;
      if (this.impl === "buggy") {
        // Reproduced naive path: whatever response arrived wins, and its
        // intrinsic dimensions overwrite the manifest-reserved box.
        img.src = decoded.url;
        img.setAttribute("width", String(decoded.width));
        img.setAttribute("height", String(decoded.height));
        img.style.width = `${decoded.width}px`;
        img.style.height = `${decoded.height}px`;
        if (epoch !== this.epoch) this.report.totals.staleAppliedBuggy += 1;
        this._emit({ type: "apply", id: rec.id, index: rec.index, mode, epoch,
          stale: epoch !== this.epoch, impl: "buggy",
          natural: { w: decoded.width, h: decoded.height } });
      } else {
        // Correct path: only the src is assigned. The box stays exactly at the
        // manifest dimensions applied synchronously at switch time.
        img.src = decoded.url;
        this._emit({ type: "apply", id: rec.id, index: rec.index, mode, epoch,
          stale: false, impl: "fixed",
          natural: { w: decoded.width, h: decoded.height },
          manifest: { w: spec.w, h: spec.h } });
      }

      if (rr) {
        rr.appliedVariant = mode;
        rr.loaded = true;
        rr.natural = { w: decoded.width, h: decoded.height };
        rr.box = this._rectBox(img);
        rr.lastOutcome = "applied";
      }
      this.report.totals.applies += 1;
      this.tracker.sample();
    } catch (err) {
      this.report.totals.errors += 1;
      if (rr) rr.lastOutcome = "error";
      this._emit({ type: "error", id: rec.id, index: rec.index,
        message: err && err.message ? String(err.message) : String(err) });
    } finally {
      this.pendingJobs -= 1;
      if (this.pendingJobs === 0) this._finishAll();
    }
  }

  _rectBox(img) {
    const r = img.getBoundingClientRect();
    return { w: Math.round(r.width * 100) / 100, h: Math.round(r.height * 100) / 100 };
  }

  _finishAll() {
    if (this.report.status === "settled") return;
    this.tracker.finish();
    if (this.layoutCollector) this.report.layoutShiftScore = this.layoutCollector.score;
    this.report.status = "settled";
    this.report.settledAt = performance.now();
    this._computeVerdict();
    this._emit({ type: "settled", totals: { ...this.report.totals },
      overallMaxDeltaPx: this.tracker.overallMaxDeltaPx });
    if (this.onSettled) {
      try { this.onSettled(); } catch { /* panel */ }
    }
  }

  _computeVerdict() {
    const mode = this.currentMode;
    const m = this.manifest;
    const records = this.report.records;
    const near = (a, b) => Math.abs(a - b) <= 0.6;

    const checks = {
      noErrors: this.report.totals.errors === 0,
      allVariantsCurrent: records.every((r) => r.appliedVariant === mode),
      allNaturalMatchManifest: records.every((r) => {
        const spec = m.figures[r.index][mode];
        return r.natural && r.natural.w === spec.w && r.natural.h === spec.h;
      }),
      allBoxesMatchManifest: records.every((r) => {
        const spec = m.figures[r.index][mode];
        return r.box && near(r.box.w, spec.w) && near(r.box.h, spec.h);
      }),
      allCyclesWithinOnePx: this.tracker.cycles.every(
        (c) => c.maxDeltaPx <= THRESHOLD_PX + EPS
      )
    };
    // Stale-response rejection counts are asserted explicitly per scenario by
    // the automated suite (standard race expects exactly N rejections).
    this.report.checks = checks;
    this.report.verdict = {
      pass: Object.values(checks).every(Boolean),
      overallMaxDeltaPx: Math.round(this.tracker.overallMaxDeltaPx * 1000) / 1000,
      thresholdPx: THRESHOLD_PX
    };
  }
}
