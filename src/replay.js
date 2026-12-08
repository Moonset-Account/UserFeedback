// 通用回放控制器：按顺序把更新帧喂给 IngestTracker，并用 WireMeter 记账。
// 定时器可注入（测试用手动 step；浏览器用 setInterval）。

import { IngestTracker } from './tracker.js';
import { WireMeter } from './meter.js';

export class ReplayController {
  /**
   * @param {object} run  { name, steps: Array<{index,title,frame,expect?}> }
   * @param {object} handlers { onAdvance?, onEnd? }
   * @param {object} timer { setInterval?, clearInterval? }
   */
  constructor(run, handlers = {}, timer = null) {
    this.run = run;
    this.handlers = handlers;
    this.timer = timer || (typeof globalThis !== 'undefined' && globalThis.setInterval
      ? { setInterval: (fn, ms) => globalThis.setInterval(fn, ms), clearInterval: (id) => globalThis.clearInterval(id) }
      : { setInterval: () => 0, clearInterval: () => {} });
    this.baseIntervalMs = 360;
    this.speed = 1;
    this.timerId = null;
    this.reset();
  }

  load(run) {
    this.pause();
    this.run = run;
    this.reset();
  }

  reset() {
    this.pause();
    this.cursor = 0;
    this.tracker = new IngestTracker();
    this.meter = new WireMeter();
    this.entries = [];
    this.finished = false;
    this.lastReport = null;
  }

  get total() {
    return this.run.steps.length;
  }

  get playing() {
    return this.timerId != null;
  }

  setSpeed(multiplier) {
    this.speed = Math.max(0.1, Number(multiplier) || 1);
    if (this.playing) {
      this.pause();
      this.play();
    }
  }

  /** 前进一个更新点；返回该点条目，已到末尾返回 null。 */
  step() {
    if (this.cursor >= this.total) {
      this.finished = true;
      return null;
    }
    const step = this.run.steps[this.cursor];
    this.cursor += 1;

    const frameBytes = this.meter.receive(step.frame, { index: step.index });
    const report = this.tracker.ingestFrame(step.frame, { updateIndex: step.index, title: step.title });
    this.lastReport = report;

    const switched = report.results.find((r) => r.switched) || null;
    const reasons = report.results.map((r) => (r.rejection ? r.rejection.reason : null)).filter(Boolean);
    const expect = step.expect || null;
    const matched = expect
      ? report.acceptedCount === expect.accepted &&
        reasons.length === expect.reasons.length &&
        expect.reasons.every((r, i) => reasons[i] === r) &&
        (expect.frameOk == null || report.frameOk === expect.frameOk)
      : null;

    const entry = {
      n: this.cursor,
      index: step.index,
      title: step.title || `更新 #${step.index}`,
      frameBytes,
      acceptedCount: report.acceptedCount,
      reasons,
      switched: switched ? { from: switched.from, to: switched.to } : null,
      expect,
      matched,
      report,
    };
    this.entries.push(entry);

    const snapshot = this.tracker.getState();
    if (this.handlers.onAdvance) {
      this.handlers.onAdvance({ entry, state: snapshot, meter: this.meter, cursor: this.cursor, total: this.total });
    }

    if (this.cursor >= this.total) {
      this.finished = true;
      this.pause();
      if (this.handlers.onEnd) {
        this.handlers.onEnd({ state: snapshot, meter: this.meter, entries: this.entries });
      }
    }
    return entry;
  }

  play() {
    if (this.playing || this.finished || this.cursor >= this.total) return;
    const interval = Math.max(20, Math.round(this.baseIntervalMs / this.speed));
    this.timerId = this.timer.setInterval(() => {
      const entry = this.step();
      if (!entry) this.pause();
    }, interval);
  }

  pause() {
    if (this.timerId != null) {
      this.timer.clearInterval(this.timerId);
      this.timerId = null;
    }
  }
}
