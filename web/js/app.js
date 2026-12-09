// Application bootstrap: build the interleaved long article from the first-screen
// manifest, construct the tracker/controller/panel, and run the URL-driven
// scenario scripts (normal / stale-last / rapid) used by both humans and CDP tests.

import { ARTICLE_TITLE, ARTICLE_META, PARAGRAPHS } from "./article-data.js";
import { FirstCharTracker, startLayoutShiftCollector } from "./metrics.js";
import { CropController } from "./crop-controller.js";
import { startDiagnostics } from "./diagnostics.js";

const MANIFEST = window.__CROP_MANIFEST__;
if (!MANIFEST || !Array.isArray(MANIFEST.figures)) {
  throw new Error("crop manifest missing: assets/manifest.js must load before app.js");
}

const params = new URLSearchParams(window.location.search);

function parseCount(value) {
  const n = Number.parseInt(value || "30", 10);
  if (!Number.isFinite(n)) return 30;
  return Math.min(MANIFEST.figureCount, Math.max(1, n));
}

const count = parseCount(params.get("count"));
const initialMode = params.get("mode") === "wide" ? "wide" : "narrow";
const scenarioParam = params.get("scenario") || "normal";
const scenario = ["normal", "stale-last", "rapid"].includes(scenarioParam) ? scenarioParam : "normal";
const impl = params.get("impl") === "buggy" ? "buggy" : "fixed";
const seed = 20261209 + count * 131 + (scenario === "rapid" ? 7 : scenario === "stale-last" ? 3 : 1)
  + (impl === "buggy" ? 17 : 0);

document.title = `${ARTICLE_TITLE} · ${count} 图 · ${initialMode === "wide" ? "宽栏" : "窄栏"}`;
const titleEl = document.getElementById("article-title");
const metaEl = document.getElementById("article-meta");
const metaCountEl = document.getElementById("meta-count");
if (titleEl) titleEl.textContent = ARTICLE_TITLE;
if (metaEl) metaEl.textContent = `${ARTICLE_META} · 本次篇数 ${count}（区间边界 24 / 37 可通过 ?count= 切换）`;
if (metaCountEl) metaCountEl.textContent = String(count);

// ---- Build article DOM -------------------------------------------------------

const body = document.getElementById("article-body");
const records = [];

function makeImg(index, alt) {
  const img = document.createElement("img");
  img.className = "crop-img";
  img.alt = alt;
  img.loading = "eager";
  img.decoding = "async";
  img.dataset.figImg = String(index);
  return img;
}

function buildBlockFigure(index) {
  const f = MANIFEST.figures[index];
  const fig = document.createElement("figure");
  fig.className = "fig";
  fig.dataset.fig = String(index);
  fig.dataset.orientation = f.orientation;

  const frame = document.createElement("div");
  frame.className = "fig-frame";
  const img = makeImg(index, `第 ${index + 1} 张合成裁图，${f.orientation === "landscape" ? "横图" : "竖图"}`);
  const badge = document.createElement("span");
  badge.className = "fig-badge";
  frame.appendChild(img);
  frame.appendChild(badge);

  const cap = document.createElement("figcaption");
  cap.className = "fig-caption";

  fig.appendChild(frame);
  fig.appendChild(cap);
  records.push({ index, id: f.id, orientation: f.orientation, img, badge, cap, el: fig });
  return fig;
}

// Lead paragraph: figure 0 is an inline crop immediately BEFORE the body's
// first character. Its width change therefore moves the measured anchor.
const lead = document.createElement("p");
lead.className = "lead";
const leadCrop = document.createElement("span");
leadCrop.className = "lead-crop";
const leadFig = MANIFEST.figures[0];
const leadImg = makeImg(0, `第 1 张行内合成裁图，${leadFig.orientation === "landscape" ? "横图" : "竖图"}`);
leadCrop.appendChild(leadImg);
lead.appendChild(leadCrop);

const anchor = document.createElement("span");
anchor.id = "body-first-char";
anchor.className = "body-first-char";
anchor.textContent = PARAGRAPHS[0].charAt(0); // 长
lead.appendChild(anchor);
lead.appendChild(document.createTextNode(PARAGRAPHS[0].slice(1)));
body.appendChild(lead);
records.push({ index: 0, id: leadFig.id, orientation: leadFig.orientation, img: leadImg,
  badge: null, cap: null, el: leadCrop });

// Evenly interleave the remaining figures after paragraphs 1..P-1 so that
// every pair of block figures has text between them for count 24..37.
const P = PARAGRAPHS.length;
const blockCount = count - 1;
const afterParagraph = new Map();
for (let k = 0; k < blockCount; k += 1) {
  const figIndex = k + 1;
  const slot = Math.floor(((k + 0.5) * (P - 1)) / blockCount);
  const paraIndex = slot + 1;
  if (!afterParagraph.has(paraIndex)) afterParagraph.set(paraIndex, []);
  afterParagraph.get(paraIndex).push(figIndex);
}
for (let p = 1; p < P; p += 1) {
  const para = document.createElement("p");
  para.className = "body-paragraph";
  para.textContent = PARAGRAPHS[p];
  body.appendChild(para);
  const figs = afterParagraph.get(p);
  if (figs) for (const figIndex of figs) body.appendChild(buildBlockFigure(figIndex));
}

records.sort((a, b) => a.index - b.index);

// ---- Observation + controller ------------------------------------------------

const tracker = new FirstCharTracker(anchor);
const layoutShifts = startLayoutShiftCollector();
window.__LAYOUT_SHIFTS__ = layoutShifts;

const diagnostics = startDiagnostics();

const controller = new CropController({
  manifest: MANIFEST,
  records,
  tracker,
  impl,
  seed,
  initialMode,
  layoutCollector: layoutShifts,
  onEvent: () => diagnostics.schedule(),
  onSettled: () => diagnostics.schedule()
});
window.__CONTROLLER__ = controller;
window.__APP__ = { controller, tracker, diagnostics, params: Object.fromEntries(params) };
diagnostics.render();

// Initial round profile depends on the script: stale-last boots the SLOW old
// column so the later switch creates the out-of-order arrival race.
const initialProfile = scenario === "stale-last" ? "slow-old"
  : scenario === "rapid" ? "mid"
    : "boot";
controller.startInitial(initialMode, initialProfile);

// ---- URL-driven scenario timeline -------------------------------------------

const otherMode = (m) => (m === "narrow" ? "wide" : "narrow");

if (scenario === "stale-last") {
  // Old (current at boot) round is slow; the switch at 350ms starts the fast
  // new round. Old responses are scheduled to deliver far later.
  window.setTimeout(() => {
    controller.switchTo(otherMode(initialMode), { profile: "fast-new", reason: "script-stale-last" });
    diagnostics.schedule();
  }, 350);
} else if (scenario === "rapid") {
  const steps = [
    { at: 250, to: "wide", profile: "fast" },
    { at: 500, to: "narrow", profile: "fast" },
    { at: 750, to: "wide", profile: "fast" }
  ];
  for (const step of steps) {
    window.setTimeout(() => {
      controller.switchTo(step.to, { profile: step.profile, reason: "script-rapid" });
      diagnostics.schedule();
    }, step.at);
  }
}

// ---- Controls ----------------------------------------------------------------

function buildUrl(overrides = {}) {
  const q = new URLSearchParams();
  const pick = (key, fallback) => {
    if (Object.prototype.hasOwnProperty.call(overrides, key) && overrides[key] !== undefined) {
      return String(overrides[key]);
    }
    return String(params.get(key) ?? fallback);
  };
  q.set("count", pick("count", count));
  q.set("mode", pick("mode", initialMode));
  q.set("scenario", pick("scenario", scenario));
  q.set("impl", pick("impl", impl));
  return `?${q.toString()}`;
}

const countSelect = document.getElementById("count-select");
if (countSelect) {
  countSelect.value = String(count);
  countSelect.addEventListener("change", () => {
    window.location.href = buildUrl({ count: countSelect.value });
  });
}

const buggyCheck = document.getElementById("impl-buggy");
if (buggyCheck) {
  buggyCheck.checked = impl === "buggy";
  buggyCheck.addEventListener("change", () => {
    window.location.href = buildUrl({ impl: buggyCheck.checked ? "buggy" : "fixed" });
  });
}

document.querySelectorAll("[data-mode-btn]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const mode = btn.dataset.modeBtn;
    controller.switchTo(mode, { profile: "interactive", reason: "manual-click" });
    try {
      window.history.replaceState(null, "", buildUrl({ mode }));
    } catch { /* file/origin edge cases: URL update is optional */ }
    diagnostics.schedule();
  });
});

document.querySelectorAll("[data-scenario]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const scenarioName = btn.dataset.scenario;
    const modeFor = btn.dataset.modeFor;
    window.location.href = buildUrl({ scenario: scenarioName, mode: modeFor || undefined });
  });
});

// Expose a tiny promise that resolves once the first report settles (useful for
// ad-hoc console verification; the CDP suite polls window.__REPORT__ directly).
window.__whenSettled = () => new Promise((resolve) => {
  if (window.__REPORT__.status === "settled") return resolve(window.__REPORT__);
  const timer = window.setInterval(() => {
    if (window.__REPORT__.status === "settled") {
      window.clearInterval(timer);
      resolve(window.__REPORT__);
    }
  }, 50);
});
