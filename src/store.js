// Rendering store for the two-column level meter.
//
// Responsibilities:
//  * Only complete frames are ever admitted to the display.
//  * When the background writes while rendering is suspended (page hidden,
//    tab throttled), frames are backlogged in arrival order. On resume the
//    first painting must belong to the newest complete frame: older backlog
//    entries are dropped, never painted first.
//  * Each column remembers the newest summary so the collapsed view keeps
//    showing the last frame's peak after the panel is reopened.

import { summarizeFrame } from './frames.js';

export const DEFAULT_HISTORY = 3;

export class MeterStore {
  constructor({ historyLimit = DEFAULT_HISTORY } = {}) {
    this.historyLimit = historyLimit;
    this.visible = null; // newest summary actually painted
    this.history = []; // painted summaries, newest first
    this.pending = []; // complete frames received while suspended
    this.suspended = false;
    this.droppedBacklog = 0;
    this.listeners = new Set();
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  notify() {
    for (const listener of this.listeners) listener(this.snapshot());
  }

  snapshot() {
    const newest = this.history[0] ?? null;
    return {
      visible: this.visible,
      newest,
      history: this.history.slice(),
      suspended: this.suspended,
      pendingCount: this.pending.length,
      droppedBacklog: this.droppedBacklog,
      // The collapsed panel keeps showing the newest frame's peak.
      collapsed: newest
        ? {
            left: newest.left,
            right: newest.right,
            seq: newest.seq,
          }
        : null,
    };
  }

  suspend() {
    if (!this.suspended) {
      this.suspended = true;
      this.notify();
    }
  }

  /**
   * Receive one raw frame. Frames are validated and summarized immediately;
   * incomplete frames are rejected here and never reach the display or backlog.
   * Returns the summary that was accepted, or null when rejected.
   */
  receive(frame) {
    let summary;
    try {
      summary = summarizeFrame(frame);
    } catch {
      return null;
    }
    if (this.suspended) {
      this.pending.push(summary);
      this.notify();
      return summary;
    }
    this.paint(summary);
    return summary;
  }

  paint(summary) {
    this.visible = summary;
    this.history.unshift(summary);
    if (this.history.length > this.historyLimit) {
      this.history.length = this.historyLimit;
    }
    this.notify();
  }

  /**
   * Resume after a suspension. Exactly one painting happens here, and it uses
   * the newest complete frame from the backlog (highest seq). All older
   * backlog frames are discarded without being painted.
   */
  resume() {
    if (!this.suspended) return this.visible;
    this.suspended = false;

    if (this.pending.length === 0) {
      this.notify();
      return this.visible;
    }

    let newest = this.pending[0];
    for (let i = 1; i < this.pending.length; i += 1) {
      if (this.pending[i].seq > newest.seq) newest = this.pending[i];
    }
    this.droppedBacklog += this.pending.length - 1;
    this.pending = [];
    this.paint(newest);
    return this.visible;
  }
}
