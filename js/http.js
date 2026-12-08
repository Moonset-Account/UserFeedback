// Byte-metered subtitle file loader.
// - Only subtitle segment files (/data/.../*.txt) count toward the external
//   read budget; config.json is fetched through a separate, unmetered call.
// - In-flight GETs for the same URL are de-duplicated.
// Works in the browser (fetch + TextEncoder) and under Node 16 (http shim).

const meter = {
  requests: 0,
  bytes: 0,
  urls: [],
  reset() {
    this.requests = 0;
    this.bytes = 0;
    this.urls = [];
  },
};

function isSegmentFile(url) {
  return url.includes("/data/") && url.endsWith(".txt");
}

function byteLength(text) {
  if (typeof TextEncoder !== "undefined") {
    return new TextEncoder().encode(text).length;
  }
  // Node fallback (the shim already returns exact served bytes).
  return Buffer.byteLength(text, "utf8");
}

const inflight = new Map();

async function fetchText(url) {
  if (typeof fetch === "function") {
    const res = await fetch(url);
    if (!res.ok) {
      throw new Error(`GET ${url} failed: HTTP ${res.status}`);
    }
    const text = await res.text();
    return { text, bytes: byteLength(text) };
  }
  // Node 16 without global fetch: use the provided http shim.
  if (typeof globalThis.__nodeHttpGet === "function") {
    return globalThis.__nodeHttpGet(url);
  }
  throw new Error("No HTTP client available (fetch missing).");
}

async function getText(url) {
  if (inflight.has(url)) {
    return inflight.get(url);
  }
  const promise = (async () => {
    const { text, bytes } = await fetchText(url);
    if (isSegmentFile(url)) {
      meter.requests += 1;
      meter.bytes += bytes;
      meter.urls.push(url);
    }
    return text;
  })();
  inflight.set(url, promise);
  try {
    return await promise;
  } finally {
    inflight.delete(url);
  }
}

async function getConfig(url) {
  const text = await getText(url);
  return JSON.parse(text);
}

// Test-only hook: forget every in-flight/network memoization state.
function _resetInflight() {
  inflight.clear();
}

export { getText, getConfig, meter, byteLength, _resetInflight };
