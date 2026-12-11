// 收件页交互逻辑：纯前端、无任何网络请求，所有数据只留在本页内存。

import { LocationStore } from "./store.js";
import { auditMinimization } from "./minimizer.js";
import { SAMPLE_ENTRIES, SENSITIVE_TOKENS } from "./data/samples.js";

const store = new LocationStore();
let showInternal = false;

const $ = (sel) => document.querySelector(sel);

const entryForm = $("#entry-form");
const entryMessage = $("#entry-message");
const lookupForm = $("#lookup-form");
const lookupResult = $("#lookup-result");
const indexView = $("#index-view");
const viewLabel = $("#view-label");
const auditResult = $("#audit-result");
const perfResult = $("#perf-result");
const volumeList = $("#volume-list");
const publicIdList = $("#publicid-list");

function setMessage(el, text, kind) {
  el.textContent = text;
  el.className = `message ${kind ?? ""}`.trim();
}

function escapeHtml(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function refreshLists() {
  volumeList.replaceChildren(
    ...store.volumes().map((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      return opt;
    }),
  );
  publicIdList.replaceChildren(
    ...store.publicIds().map((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      return opt;
    }),
  );
}

function refreshIndexView() {
  indexView.textContent = showInternal
    ? store.toInternalJSON()
    : store.toPublicJSON();
  viewLabel.textContent = showInternal
    ? "内部缓存（含完整原始地址，严禁外发）"
    : "外发索引（最小化，可对外）";
  refreshLists();
}

function downloadText(filename, text, mime = "application/json") {
  const blob = new Blob([text], { type: `${mime};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

$("#load-samples").addEventListener("click", () => {
  let added = 0;
  const skipped = [];
  for (const entry of SAMPLE_ENTRIES) {
    try {
      store.add(entry);
      added++;
    } catch (err) {
      skipped.push(`${entry.volume}/${entry.sourceUrl.slice(-20)}：${err.message}`);
    }
  }
  refreshIndexView();
  setMessage(
    entryMessage,
    `已载入 ${added} 条合成样例。` +
      (skipped.length ? ` 跳过 ${skipped.length} 条：${skipped.join("；")}` : ""),
    "ok",
  );
});

$("#clear-all").addEventListener("click", () => {
  // LocationStore 内部字段为私有，重新构造等效清空
  location.reload();
});

entryForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const data = new FormData(entryForm);
  try {
    const record = store.add({
      volume: data.get("volume"),
      sourceUrl: data.get("sourceUrl"),
      row: data.get("row"),
      column: data.get("column"),
    });
    entryForm.reset();
    refreshIndexView();
    setMessage(
      entryMessage,
      `已收入：${record.volume} / ${record.publicId} / 行${record.row} 列${record.column}`,
      "ok",
    );
  } catch (err) {
    setMessage(entryMessage, `收入失败：${err.message}`, "err");
  }
});

lookupForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const data = new FormData(lookupForm);
  let found = null;
  let error = "";
  try {
    found = store.find(
      data.get("volume"),
      data.get("publicId"),
      data.get("row"),
      data.get("column"),
    );
  } catch (err) {
    error = err.message;
  }

  if (error) {
    lookupResult.innerHTML = `<p class="not-found">查询无效：${escapeHtml(error)}</p>`;
    return;
  }
  if (!found) {
    lookupResult.innerHTML = `<p class="not-found">未找到匹配定位（卷别 + 公开稿号 + 行列）。</p>`;
    return;
  }

  lookupResult.innerHTML = `
    <div class="record-box">
      <p class="muted">唯一命中：</p>
      <dl>
        <dt>卷别</dt><dd>${escapeHtml(found.volume)}</dd>
        <dt>公开稿号</dt><dd>${escapeHtml(found.publicId)}</dd>
        <dt>行 / 列</dt><dd>${found.row} / ${found.column}</dd>
        <dt>内部原始 URL</dt><dd>${escapeHtml(found.sourceUrl)}</dd>
      </dl>
      <p class="internal-note">
        完整原始 URL 仅在内部缓存中按命中结果展示；外发索引不含该字段。
      </p>
    </div>`;
});

$("#export-public").addEventListener("click", () => {
  if (store.size === 0) {
    setMessage(entryMessage, "暂无条目可导出。", "err");
    return;
  }
  downloadText("public-location-index.json", store.toPublicJSON());
  setMessage(entryMessage, "外发索引已下载（仅含卷别/公开稿号/行/列）。", "ok");
});

$("#toggle-view").addEventListener("click", () => {
  showInternal = !showInternal;
  refreshIndexView();
});

$("#audit-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const extra = new FormData($("#audit-form"))
    .get("extraTokens")
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  const tokens = [...SENSITIVE_TOKENS, ...extra];
  const result = auditMinimization(store.toPublicJSON(), tokens);

  const rows = tokens
    .map((token) => {
      const count = result.findings.find((f) => f.token === token)?.count ?? 0;
      return `<tr>
        <td>${escapeHtml(token)}</td>
        <td class="${count === 0 ? "audit-pass" : "audit-fail"}">${count}</td>
      </tr>`;
    })
    .join("");

  auditResult.innerHTML = `
    <p class="${result.pass ? "audit-pass" : "audit-fail"}">
      ${result.pass ? "通过：全部敏感 token 出现次数为 0" : "失败：外发索引仍含敏感内容"}
    </p>
    <table>
      <thead><tr><th>敏感 token</th><th>外发索引中出现次数</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
});

$("#perf-run").addEventListener("click", () => {
  const perfStore = new LocationStore(); // 独立存储，不污染页面数据
  const t0 = performance.now();
  for (let i = 0; i < 10000; i++) {
    const vol = i % 2 === 0 ? "卷A" : "卷B";
    const id = `稿件${i + 1}.pdf`;
    perfStore.add({
      volume: vol,
      sourceUrl: `http://localhost:8090/typeset/internal/q${i % 40}/${encodeURIComponent(id)}?station=3&trace=${i}`,
      row: (i % 200) + 1,
      column: (i % 50) + 1,
    });
  }
  const buildMs = performance.now() - t0;

  const t1 = performance.now();
  let hits = 0;
  for (let k = 0; k < 1000; k++) {
    const i = (k * 977) % 10000;
    const found = perfStore.find(
      i % 2 === 0 ? "卷A" : "卷B",
      `稿件${i + 1}.pdf`,
      (i % 200) + 1,
      (i % 50) + 1,
    );
    if (found) hits++;
  }
  const findMs = performance.now() - t1;

  const audit = auditMinimization(perfStore.toPublicJSON(), [
    "typeset/internal",
    "station=3",
    "trace=",
    "localhost:8090",
  ]);

  const buildOk = buildMs < 1000;
  const findOk = findMs < 200;
  perfResult.innerHTML = `
    <table>
      <tbody>
        <tr><td>条目数</td><td>${perfStore.size.toLocaleString()}</td></tr>
        <tr><td>构建耗时（阈值 &lt;1000ms）</td>
            <td class="${buildOk ? "audit-pass" : "audit-fail"}">${buildMs.toFixed(1)} ms</td></tr>
        <tr><td>1000 次找回耗时（阈值 &lt;200ms），命中</td>
            <td class="${findOk ? "audit-pass" : "audit-fail"}">${findMs.toFixed(1)} ms（${hits}/1000）</td></tr>
        <tr><td>外发索引最小化审计</td>
            <td class="${audit.pass ? "audit-pass" : "audit-fail"}">
              ${audit.pass ? "通过（敏感 token 计数为 0）" : "失败"}
            </td></tr>
      </tbody>
    </table>`;
});

refreshIndexView();
