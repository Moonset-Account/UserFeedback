// 一个最小但语义忠实的 Performance 替身，供 Node / 浏览器测试确定性验证
// “按确切名称精确清理、other/window 不受影响”的策略。
// 只实现 recorder 实际使用的表面；条目以普通对象表示，便于断言。

export class FakePerformance {
  constructor({ now = 5000 } = {}) {
    this._entries = [];
    this._now = now;
    /** @type {Array<{api:string, name?:string}>} 清理调用记录，用于断言没有无参全清 */
    this.clearCalls = [];
  }

  now() {
    return this._now;
  }

  mark(name, options) {
    let startTime = this._now;
    if (options && Number.isFinite(Number(options.startTime))) {
      startTime = Number(options.startTime);
    }
    const entry = {
      entryType: 'mark',
      name: String(name),
      startTime,
      duration: 0,
      detail: options?.detail ?? null,
    };
    this._entries.push(entry);
    return entry;
  }

  measure(name, startMarkOrOptions, endMark) {
    let startTime;
    let duration;
    let detail = null;

    if (startMarkOrOptions !== null && typeof startMarkOrOptions === 'object') {
      const o = startMarkOrOptions;
      detail = o.detail ?? null;
      if (Number.isFinite(Number(o.start)) && Number.isFinite(Number(o.end))) {
        startTime = Number(o.start);
        duration = Number(o.end) - Number(o.start);
      } else if (Number.isFinite(Number(o.duration))) {
        startTime = Number.isFinite(Number(o.start)) ? Number(o.start) : this._now;
        duration = Number(o.duration);
      } else {
        startTime = this._now;
        duration = 0;
      }
    } else {
      const startEntry = this._lastEntry('mark', String(startMarkOrOptions));
      const endEntry = this._lastEntry('mark', String(endMark));
      startTime = startEntry ? startEntry.startTime : 0;
      const endTime = endEntry ? endEntry.startTime : this._now;
      duration = endTime - startTime;
      detail = null;
    }

    const entry = {
      entryType: 'measure',
      name: String(name),
      startTime,
      duration,
      detail,
    };
    this._entries.push(entry);
    return entry;
  }

  _lastEntry(entryType, name) {
    for (let i = this._entries.length - 1; i >= 0; i -= 1) {
      const e = this._entries[i];
      if (e.entryType === entryType && e.name === name) return e;
    }
    return null;
  }

  getEntriesByType(type) {
    return this._entries.filter((e) => e.entryType === type).map((e) => ({ ...e }));
  }

  getEntriesByName(name, type) {
    return this._entries
      .filter((e) => e.name === String(name) && (type === undefined || type === null || e.entryType === type))
      .map((e) => ({ ...e }));
  }

  clearMarks(name) {
    this.clearCalls.push({ api: 'clearMarks', name });
    if (name === undefined) {
      this._entries = this._entries.filter((e) => e.entryType !== 'mark');
    } else {
      this._entries = this._entries.filter((e) => !(e.entryType === 'mark' && e.name === String(name)));
    }
  }

  clearMeasures(name) {
    this.clearCalls.push({ api: 'clearMeasures', name });
    if (name === undefined) {
      this._entries = this._entries.filter((e) => e.entryType !== 'measure');
    } else {
      this._entries = this._entries.filter((e) => !(e.entryType === 'measure' && e.name === String(name)));
    }
  }

  /** 测试辅助：当前全部条目名（含类型）。 */
  snapshotNames() {
    return this._entries.map((e) => `${e.entryType}:${e.name}`);
  }
}

export function createFakePerformance(options) {
  return new FakePerformance(options);
}
