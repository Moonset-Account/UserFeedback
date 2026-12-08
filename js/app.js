import { getConfig, meter, _resetInflight } from "./http.js";
import { NaiveSubtitleStore, CachedSubtitleStore } from "./stores.js";
import { buildSeekPlan } from "./seekplan.js";

const $ = (id) => document.getElementById(id);
const els = {
  scenario: $("scenario"),
  language: $("language"),
  storeMode: $("storeMode"),
  seek: $("seek"),
  timeLabel: $("timeLabel"),
  runPlan: $("runPlan"),
  resetMeter: $("resetMeter"),
  prevText: $("prevText"),
  prevMeta: $("prevMeta"),
  curText: $("curText"),
  curMeta: $("curMeta"),
  mReq: $("mReq"),
  mBytes: $("mBytes"),
  mUrls: $("mUrls"),
  planLog: $("planLog"),
};

let config = null;
let store = null;

function baseUrl() {
  return new URL(".", window.location.href).href.replace(/\/$/, "");
}

function renderMeter() {
  els.mReq.textContent = String(meter.requests);
  els.mBytes.textContent = `${meter.bytes} B`;
  els.mUrls.textContent = meter.urls.length
    ? meter.urls.map((u) => u.split("/data/")[1]).join(", ")
    : "（暂无）";
}

function renderSeek(result) {
  els.timeLabel.textContent = `t = ${result.time.toFixed(3)}s`;
  if (result.previous) {
    els.prevText.textContent = result.previous.text;
    els.prevMeta.textContent =
      `第 ${result.previous.segment} 段 · ${result.previous.start}s–${result.previous.end}s`;
  } else {
    els.prevText.textContent = "（首段之前没有上一句）";
    els.prevMeta.textContent = "";
  }
  els.curText.textContent = result.current.text;
  els.curMeta.textContent =
    `第 ${result.current.segment} 段 · ${result.current.start}s–${result.current.end}s`;
  renderMeter();
}

async function rebuildStore(resetMeterFlag = true) {
  config = await getConfig(
    `${baseUrl()}/data/${els.scenario.value}/config.json`
  );
  const boundaries = config.boundaries;
  els.seek.max = String(boundaries[boundaries.length - 1]);
  const Store = els.storeMode.value === "naive"
    ? NaiveSubtitleStore
    : CachedSubtitleStore;
  store = new Store({
    base: baseUrl(),
    scenario: config.scenario,
    language: els.language.value,
    boundaries,
  });
  if (resetMeterFlag) {
    meter.reset();
    _resetInflight();
  }
  renderMeter();
  return store;
}
async function doSeek(time) {
  const result = await store.seek(time);
  renderSeek(result);
  return result;
}

els.scenario.addEventListener("change", async () => {
  await rebuildStore();
  await doSeek(config.boundaries[1]);
});
els.language.addEventListener("change", async () => {
  await rebuildStore();
  await doSeek(Number(els.seek.value));
});
els.storeMode.addEventListener("change", async () => {
  await rebuildStore();
  await doSeek(Number(els.seek.value));
});
els.seek.addEventListener("input", async () => {
  await doSeek(Number(els.seek.value));
});
els.resetMeter.addEventListener("click", () => {
  meter.reset();
  _resetInflight();
  renderMeter();
});

els.runPlan.addEventListener("click", async () => {
  els.planLog.textContent = "执行中…";
  await rebuildStore();
  const plan = buildSeekPlan(config.boundaries);
  const lines = [];
  for (const step of plan) {
    const r = await doSeek(step.time);
    const prev = r.previous ? `S${r.previous.segment}` : "无";
    lines.push(
      `#${String(step.order).padStart(2, "0")} t=${step.time.toFixed(3)} ` +
      `前一句=${prev} 当前句=S${r.current.segment}`
    );
  }
  els.planLog.textContent = lines.join("\n");
});

(async function init() {
  await rebuildStore();
  await doSeek(config.boundaries[1]); // 首次即落在段首
})();
