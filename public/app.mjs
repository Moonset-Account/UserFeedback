import { createBatchController } from "./lib/batch-controller.mjs";
import {
  serializeCalendar,
  parseCalendar,
  inspectText,
  unfold,
  octets,
  eventIdentity,
  dateTimeParts,
} from "./lib/ics.mjs";

const els = {
  select: document.querySelector("#batch-select"),
  exportButton: document.querySelector("#export-button"),
  recheckButton: document.querySelector("#recheck-button"),
  status: document.querySelector("#batch-status"),
  meta: document.querySelector("#batch-meta"),
  list: document.querySelector("#event-list"),
  preview: document.querySelector("#export-preview"),
  report: document.querySelector("#octet-report"),
  downloadStatus: document.querySelector("#download-status"),
  canvas: document.querySelector("#fold-canvas"),
};

let lastExport = null;

async function loadBatch(id, token) {
  const url = new URL("./api/batch", location.href);
  url.searchParams.set("id", id);
  url.searchParams.set("view", "public");
  // Deterministic synthetic latency so the race guard is observable:
  // batch A answers slowly, batch B answers immediately.
  url.searchParams.set("delay", id === "batch-2026-12-05" ? "900" : "10");
  const response = await fetch(url, {
    headers: { accept: "application/json" },
    cache: "no-store",
  });
  if (!response.ok) throw new Error(`批次 ${id} 加载失败（HTTP ${response.status}）`);
  return response.json();
}

const controller = createBatchController({ loadBatch });

controller.subscribe((state) => {
  const hasBatch = state.status === "ready" && Boolean(state.batch);
  els.exportButton.disabled = !hasBatch;
  els.recheckButton.disabled = !hasBatch;

  if (state.status === "loading") {
    els.status.textContent = `正在加载 ${state.requestedId} …`;
  } else if (state.status === "error") {
    els.status.textContent = `加载失败：${state.error?.message ?? "未知错误"}`;
  } else if (hasBatch) {
    els.status.textContent = `已选定 ${state.batch.id}（修订 ${state.batch.revision}）`;
  }

  if (hasBatch) {
    els.meta.textContent = `批次标签：${state.batch.label} · 抓取时间 ${state.batch.fetchedAt}`;
    renderEvents(state.batch.events);
  } else {
    els.meta.textContent = "";
    els.list.replaceChildren();
  }
});

function renderEvents(events) {
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const card = document.createElement("article");
    card.className = "event-card";
    const title = document.createElement("h3");
    title.textContent = event.summary;
    const line = document.createElement("p");
    line.className = "event-time";
    line.textContent = `${event.start} → ${event.end}`;
    const uid = document.createElement("p");
    uid.className = "event-uid";
    uid.textContent = event.uid;
    card.append(title, line, uid);
    fragment.append(card);
  }
  els.list.replaceChildren(fragment);
}

async function loadBatchIndex() {
  try {
    const response = await fetch("./api/batches", { cache: "no-store" });
    const data = await response.json();
    const fragment = document.createDocumentFragment();
    for (const batch of data.batches) {
      const option = document.createElement("option");
      option.value = batch.id;
      option.textContent = `${batch.label}（${batch.events.length} 场）`;
      fragment.append(option);
    }
    els.select.replaceChildren(fragment);
    els.select.disabled = false;
  } catch (error) {
    els.status.textContent = `批次列表加载失败：${error.message}`;
  }
}

// Build the exact public bytes for the committed batch and prove, before the
// file leaves the page, that:
//   * every physical line is <= 75 UTF-8 octets
//   * unfolding reproduces the selected batch's uid/start/end/summary exactly
//   * no private marker or dossier fragment appears in the bytes
function buildAndVerify() {
  const events = controller.committedEvents();
  const text = serializeCalendar(events, { calendarName: "公开活动日程（合成）" });
  const inspection = inspectText(text);

  if (inspection.violations.length > 0) {
    throw new Error(`换行检查失败：${inspection.violations.join("；")}`);
  }

  const parsed = parseCalendar(text);
  const byUid = new Map(parsed.events.map((e) => [e.props.UID?.value, e]));
  for (const event of events) {
    const got = byUid.get(event.uid);
    if (!got) throw new Error(`回读缺少场次 ${event.uid}`);
    const identity = eventIdentity(got);
    if (identity.summary !== event.summary) {
      throw new Error(`标题回读不一致：${event.uid}`);
    }
    const expectedStart = dateTimeParts("DTSTART", event.start, "Asia/Shanghai");
    const actualStart = identity.dtstart;
    if (
      !actualStart ||
      actualStart.value !== expectedStart.value ||
      (actualStart.tzid ?? null) !== expectedStart.tzid
    ) {
      throw new Error(`起始时刻回读不一致：${event.uid}`);
    }
    const expectedEnd = dateTimeParts("DTEND", event.end, "Asia/Shanghai");
    const actualEnd = identity.dtend;
    if (
      !actualEnd ||
      actualEnd.value !== expectedEnd.value ||
      (actualEnd.tzid ?? null) !== expectedEnd.tzid
    ) {
      throw new Error(`结束时刻回读不一致：${event.uid}`);
    }
  }

  // Last line of defence: the public bytes must not even resemble internal
  // dossier material (marker prefixes, review notes, notes folded onto their
  // own continuation lines).
  if (/INT-[A-Z]/.test(text)) throw new Error("私有标记出现在导出字节");
  if (text.includes("内审稿")) throw new Error("内审备注出现在导出字节");

  return { text, inspection, parsed, events };
}

function showExport(result) {
  els.preview.value = result.text;
  els.preview.textContent = result.text; // keeps the serialized DOM identical to the bytes
  renderReport(result.inspection, result.events);
}

function renderReport(inspection, events) {
  const worst = inspection.lines.reduce(
    (acc, line) => (line.octets > acc.octets ? line : acc),
    { octets: 0, index: -1 },
  );
  els.report.replaceChildren();
  const summary = document.createElement("dl");
  const rows = [
    ["物理行数", String(inspection.lines.length)],
    ["最大单行字节", `${worst.octets} / 75`],
    ["场次数", String(events.length)],
    ["标题总字节", String(events.reduce((n, e) => n + octets(e.summary), 0))],
  ];
  for (const [label, value] of rows) {
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    dd.textContent = value;
    dd.className = worst.octets > 75 ? "bad" : "good";
    summary.append(dt, dd);
  }
  els.report.append(summary);
  drawFoldDiagram(inspection.lines);
}

function drawFoldDiagram(lines) {
  const canvas = els.canvas;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const width = canvas.parentElement?.clientWidth || 640;
  const rowHeight = 14;
  const height = Math.max(lines.length * rowHeight + 4, 40);
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, width, height);
  ctx.font = "12px ui-monospace, monospace";
  const scale = (width - 8) / 75;
  ctx.fillStyle = "#e8edf5";
  ctx.fillRect(4, 0, 75 * scale, height);
  ctx.strokeStyle = "#c0392b";
  ctx.beginPath();
  ctx.moveTo(4 + 75 * scale, 0);
  ctx.lineTo(4 + 75 * scale, height);
  ctx.stroke();
  lines.forEach((line, index) => {
    const y = index * rowHeight + 2;
    ctx.fillStyle = line.octets > 75 ? "#c0392b" : "#2c7a4b";
    ctx.fillRect(4, y, line.octets * scale, rowHeight - 3);
  });
}

function download(text) {
  const blob = new Blob([text], { type: "text/calendar;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  const batch = controller.snapshot().batch;
  anchor.href = url;
  anchor.download = `public-${batch?.id ?? "batch"}.ics`;
  anchor.rel = "noopener";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

els.select.addEventListener("change", () => {
  if (els.select.value) controller.select(els.select.value);
});

els.exportButton.addEventListener("click", () => {
  try {
    lastExport = buildAndVerify();
    showExport(lastExport);
    download(lastExport.text);
    els.downloadStatus.textContent = `已导出 ${lastExport.events.length} 个公开场次。`;
  } catch (error) {
    els.downloadStatus.textContent = `导出中止：${error.message}`;
    els.preview.value = "";
  }
});

els.recheckButton.addEventListener("click", () => {
  try {
    lastExport = buildAndVerify();
    showExport(lastExport);
    els.downloadStatus.textContent = "检查通过，未触发下载。";
  } catch (error) {
    els.downloadStatus.textContent = `检查失败：${error.message}`;
  }
});

// Expose a tiny hook for the browser self-test page only (synthetic data).
window.__publicEvents = { controller, buildAndVerify, unfold };

// Headless verification hook: ?autotest=1 runs the same pre-download check the
// export button runs, without triggering a download, and records the verdict
// in the DOM for the e2e harness to read.
const params = new URLSearchParams(location.search);
if (params.get("autotest") === "1") {
  controller.subscribe((state) => {
    if (state.status !== "ready" || !state.batch) return;
    try {
      lastExport = buildAndVerify();
      showExport(lastExport);
      els.downloadStatus.textContent = `AUTOTEST PASS ${lastExport.events.length} events / max ${lastExport.inspection.maxOctets} octets`;
      els.downloadStatus.dataset.autotest = "pass";
    } catch (error) {
      els.downloadStatus.textContent = `AUTOTEST FAIL ${error.message}`;
      els.downloadStatus.dataset.autotest = "fail";
    }
  });
}

// Validate ?batch= against the real batch index before selecting it.
async function applyRequestedBatch() {
  const requested = new URLSearchParams(location.search).get("batch");
  if (!requested) return;
  const response = await fetch("./api/batches", { cache: "no-store" });
  const data = await response.json();
  const valid = data.batches.some((batch) => batch.id === requested);
  if (!valid) return;
  els.select.value = requested;
  controller.select(requested);
}

loadBatchIndex().then(applyRequestedBatch);
