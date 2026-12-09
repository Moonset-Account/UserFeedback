// Local-only network layer.
// Every crop URL is a real file served by a localhost static server. The
// deterministic delivery delay is a test fixture that reproduces the
// "old column-width responses arrive last" ordering without any external
// service, network install, or non-synthetic input.

/** Deterministic PRNG (mulberry32) so race timelines are reproducible. */
export function seededRandom(seed) {
  let a = seed >>> 0;
  return function random() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function hashString(s) {
  let h = 2166136261 >>> 0;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/**
 * Delay (ms) before a delivered response is handed to the loader.
 * Profiles encode the race script:
 *  - slow-old   : the superseded column round, all responses later than the
 *                 switch moment (>=1050ms)
 *  - fast-new  : the new current column round (well under ~300ms)
 *  - mid       : initial round in the rapid stress script
 *  - interactive / boot / instant : manual and normal loads
 */
export function delayFor(profile, figureIndex, seed) {
  const rnd = seededRandom((seed >>> 0) ^ Math.imul(figureIndex + 1, 7919) ^ hashString(profile));
  switch (profile) {
    case "slow-old":
      return 1050 + (figureIndex % 6) * 140 + Math.floor(rnd() * 90);
    case "fast-new":
    case "fast":
      return 70 + (figureIndex % 4) * 35 + Math.floor(rnd() * 70);
    case "mid":
      return 180 + (figureIndex % 5) * 90 + Math.floor(rnd() * 120);
    case "interactive":
      return 40 + Math.floor(rnd() * 180);
    case "boot":
      return 30 + Math.floor(rnd() * 140);
    case "instant":
      return 0;
    default:
      return 60 + Math.floor(rnd() * 120);
  }
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Fetch a real localhost asset and release its blob after `delayMs`.
 * The fetch itself starts immediately; only response delivery is gated,
 * which is exactly the ordering the epoch guard must survive.
 */
export async function fetchCropBlob(src, delayMs) {
  const response = await fetch(src, { cache: "no-cache" });
  if (!response.ok) {
    throw new Error(`crop fetch failed: HTTP ${response.status} ${src}`);
  }
  if (delayMs > 0) {
    await wait(delayMs);
  }
  const raw = await response.blob();
  // All shipped/generated crops are synthetic SVG. Re-wrap with an explicit SVG
  // type so decoding via blob: URLs is independent of the static server's MIME
  // table (e.g. minimal stdlib servers on some platforms).
  if (/\.svg(?:$|\?)/i.test(src) && raw.type !== "image/svg+xml") {
    return new Blob([raw], { type: "image/svg+xml" });
  }
  return raw;
}

/** Decode a blob to an Image and report its intrinsic dimensions. */
export function decodeBlob(blob) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.decoding = "async";
    img.onload = () => resolve({
      url,
      width: img.naturalWidth,
      height: img.naturalHeight
    });
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("crop image decode failed"));
    };
    img.src = url;
  });
}
