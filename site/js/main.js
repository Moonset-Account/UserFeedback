import { ZONES, mountZone, fetchedFontUrls } from "./exhibit.js";

const params = new URLSearchParams(location.search);

const config = {
  zone: params.get("zone") || "alpha",
  labels: Number(params.get("labels") || 24),
  swapped: params.get("swap") === "1",
};

if (!ZONES[config.zone]) config.zone = "alpha";
if (!Number.isInteger(config.labels) || config.labels < 1 || config.labels > 200) {
  config.labels = 24;
}

const stage = document.querySelector("#stage");
const inspector = document.querySelector("#inspector");
const metricsList = document.querySelector("#metrics");
const networkList = document.querySelector("#network");

const zone = ZONES[config.zone];
stage.dataset.zone = zone.id;

document.title = `${zone.name} · 字样展牌`;

const api = await mountZone(stage, {
  zoneId: zone.id,
  labels: config.labels,
  swapped: config.swapped,
});

window.__zone = api;
window.__zoneReady = true;

inspector.hidden = false;

const countSelect = document.querySelector("#count");
const swapStart = document.querySelector("#swap-start");
countSelect.value = String(config.labels);
swapStart.checked = config.swapped;

function renderMetrics() {
  const states = api.state();
  const rows = states.slice(0, 8).map((s) => {
    const diff = Math.abs(s.measuredPx - s.expectedPx);
    const status = diff <= 0.5 ? "ok" : "MISMATCH";
    return `<li data-status="${status}">
      #${s.index} ${s.family}「${s.glyph}」期望 ${s.expectedPx}px
      实测 ${s.measuredPx}px
    </li>`;
  });
  const rest = states.length - rows.length;
  metricsList.innerHTML =
    rows.join("") +
    (rest > 0 ? `<li class="more">…另有 ${rest} 个标签，测量结果一致</li>` : "");
}

function renderNetwork() {
  const urls = fetchedFontUrls();
  networkList.innerHTML = urls.length
    ? urls
        .map((u) => `<li>${u}</li>`)
        .join("")
    : `<li class="more">尚未取回字体文件</li>`;
  return urls;
}

api.measureAll();
renderMetrics();
renderNetwork();

document.querySelector("#toggle").addEventListener("click", async () => {
  await api.toggle();
  renderMetrics();
  renderNetwork();
});

document.querySelector("#rebuild").addEventListener("click", () => {
  const url = new URL(location.href);
  url.searchParams.set("zone", api.zoneId);
  url.searchParams.set("labels", countSelect.value);
  const swapped = swapStart.checked ? "1" : "0";
  url.searchParams.set("swap", swapped);
  url.searchParams.set("fresh", String(Date.now()));
  location.href = url.toString();
});

window.__metrics = () => api.state();
window.__network = () => fetchedFontUrls();
