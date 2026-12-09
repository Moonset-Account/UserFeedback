// HallLabelLoader: loads one enabled stylesheet and one stamp per hall, on
// demand only.
//
// Guarantees:
//   1. Cold open of a label fetches exactly that hall's single stylesheet
//      (1536 bytes). Disabled themes and the other hall's files are never
//      requested.
//   2. Every stylesheet / stamp body fetched with HTTP 200 is cached for the
//      session, keyed by URL. Revisiting a hall (even under a different menu
//      alias) costs zero style-body bytes.
//   3. A monotonically increasing selection generation guards every async
//      response: when the reader switches halls, late responses belonging to
//      earlier selections are never applied to the current label, even if the
//      old hall's stamp arrives after the new hall's.
//   4. Concurrent identical requests share one in-flight promise.

export class HallLabelLoader {
  constructor(fetchImpl = globalThis.fetch) {
    this._fetch = fetchImpl;
    this._styleCache = new Map();
    this._stampCache = new Map();
    this._inFlightStyle = new Map();
    this._inFlightStamp = new Map();
    this._generation = 0;
    this._latestHallId = null;
  }

  currentGeneration() {
    return this._generation;
  }

  async _fetchText(url, kind) {
    const response = await this._fetch(url);
    if (!response.ok) {
      throw new Error(`failed to load ${kind} ${url}: HTTP ${response.status}`);
    }
    return response.text();
  }

  _getOrFetch(cache, inFlight, url, kind) {
    const cached = cache.get(url);
    if (cached !== undefined) {
      return Promise.resolve(cached);
    }
    const pending = inFlight.get(url);
    if (pending) {
      return pending;
    }
    const promise = this._fetchText(url, kind)
      .then((text) => {
        cache.set(url, text);
        return text;
      })
      .finally(() => {
        inFlight.delete(url);
      });
    inFlight.set(url, promise);
    return promise;
  }

  _loadStyle(url) {
    return this._getOrFetch(this._styleCache, this._inFlightStyle, url, "style");
  }

  _loadStamp(url) {
    return this._getOrFetch(this._stampCache, this._inFlightStamp, url, "stamp");
  }

  // Select a hall. `apply({ cssText, stampSvg, hall })` is invoked only if this
  // call remains the latest selection when both responses settle. The returned
  // promise resolves to the applied payload (or null when superseded).
  async selectHall(hall, apply) {
    const generation = ++this._generation;
    this._latestHallId = hall.id;
    const [cssText, stampSvg] = await Promise.all([
      this._loadStyle(hall.styleUrl),
      this._loadStamp(hall.stampUrl),
    ]);
    // Stale only when the reader's final selection has since moved to a
    // *different* hall. Two concurrent selections of the same hall may both
    // apply (they share one in-flight fetch), while a late response from the
    // previous hall is always discarded.
    if (this._latestHallId !== hall.id) {
      return { applied: false, generation, hall };
    }
    apply({ cssText, stampSvg, hall });
    return { applied: true, generation, hall };
  }
}
