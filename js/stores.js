// Subtitle stores. Every seek must return the sentence before the landing
// point plus the current sentence. A store is bound to one language so the
// Chinese and English caches never share entries.

import { getText } from "./http.js";
import { findSegmentIndex, previousSegmentIndex, clampTime } from "./segments.js";

function segmentUrl(base, scenario, index, language) {
  return `${base}/data/${scenario}/seg${index + 1}/${language}.txt`;
}

function decodeCue(rawText, index, boundaries) {
  return {
    segment: index + 1,
    start: boundaries[index],
    end: boundaries[index + 1],
    text: rawText.replace(/\s+$/g, ""),
  };
}

// Naive store: no cache at all. Every seek re-downloads both required
// segments, so the same language/segment is fetched repeatedly.
export class NaiveSubtitleStore {
  constructor({ base, scenario, language, boundaries }) {
    this.base = base;
    this.scenario = scenario;
    this.language = language;
    this.boundaries = boundaries;
  }

  async fetchSegment(index) {
    const raw = await getText(
      segmentUrl(this.base, this.scenario, index, this.language)
    );
    return decodeCue(raw, index, this.boundaries);
  }

  async seek(rawTime) {
    const time = clampTime(rawTime, this.boundaries);
    const current = findSegmentIndex(time, this.boundaries);
    if (current < 0) {
      return { time, previous: null, current: null };
    }
    const prevIndex = previousSegmentIndex(current);
    const [previous, currentCue] = await Promise.all([
      prevIndex >= 0 ? this.fetchSegment(prevIndex) : Promise.resolve(null),
      this.fetchSegment(current),
    ]);
    return { time, previous, current: currentCue };
  }
}

// Cached store: each language/segment file is downloaded at most once.
// In-flight requests and repeated seeks are both served from memory.
export class CachedSubtitleStore {
  constructor({ base, scenario, language, boundaries }) {
    this.base = base;
    this.scenario = scenario;
    this.language = language;
    this.boundaries = boundaries;
    this.cache = new Map(); // segment index -> cue
  }

  async fetchSegment(index) {
    if (this.cache.has(index)) {
      return this.cache.get(index);
    }
    const promise = (async () => {
      const raw = await getText(
        segmentUrl(this.base, this.scenario, index, this.language)
      );
      const cue = decodeCue(raw, index, this.boundaries);
      this.cache.set(index, cue);
      return cue;
    })();
    this.cache.set(index, promise);
    try {
      return await promise;
    } catch (err) {
      this.cache.delete(index);
      throw err;
    }
  }

  async seek(rawTime) {
    const time = clampTime(rawTime, this.boundaries);
    const current = findSegmentIndex(time, this.boundaries);
    if (current < 0) {
      return { time, previous: null, current: null };
    }
    const prevIndex = previousSegmentIndex(current);
    const [previous, currentCue] = await Promise.all([
      prevIndex >= 0 ? this.fetchSegment(prevIndex) : Promise.resolve(null),
      this.fetchSegment(current),
    ]);
    return { time, previous, current: currentCue };
  }
}
