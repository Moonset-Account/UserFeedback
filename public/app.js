// app.js — 浏览器端：与 Node 核验共用 src/ 下的同一份核心逻辑。
import { checkBundle } from "../src/checker.js";
import { crossCheck } from "../src/locator.js";
import { createTableLoader, resolveDiagnostics } from "../src/loader.js";

const $ = function (id) { return document.getElementById(id); };
let current = null; // { base, bundleText, manifest }

async function fetchJson(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error("GET " + url + " -> " + r.status);
  return r.json();
}
async function fetchText(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error("GET " + url + " -> " + r.status);
  return r.text();
}

async function loadVariant(name) {
  const base = "public/bundles/" + name;
  const results = await Promise.all([
    fetchText(base + "/bundle.js"),
    fetchJson(base + "/bundle.manifest.json")
  ]);
  current = { base: base, bundleText: results[0].replace(/\n+$/, ""), manifest: results[1] };
}

async function runDiagnostics() {
  const variant = $("variant").value;
  await loadVariant(variant);
  const diagnostics = checkBundle(current.bundleText);
  const loader = createTableLoader(function (url) {
    return fetchJson(current.base + "/" + url);
  });
  const results = await resolveDiagnostics(current.manifest, diagnostics, loader);

  const tbody = document.querySelector("#diags tbody");
  tbody.textContent = "";
  results.forEach(function (r) {
    const tr = document.createElement("tr");
    const cells = [
      r.diagnostic.line + ":" + r.diagnostic.column,
      r.diagnostic.message,
      r.status === "ok" ? r.unit : "（" + (r.status === "gap" ? "段间空行" : "非法位置") + "）",
      r.status === "ok" ? r.line + ":" + r.column : "—",
      r.status === "ok" ? r.sourceText.trim() : "—"
    ];
    cells.forEach(function (text, i) {
      const td = document.createElement("td");
      td.textContent = text;
      if (i === 4) td.className = "code";
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  $("empty").hidden = results.length > 0;

  const summary = $("summary");
  summary.hidden = false;
  summary.textContent =
    "诊断 " + results.length + " 条；本次访问打开的单元定位表 " + loader.openCount() +
    " 份（" + (loader.openedUrls().join("、") || "无") + "）。" +
    "约束：仅为报错单元打开定位表，单段报错时不得超过 1 份。";
}

async function runSelfCheck() {
  const variant = $("variant").value;
  await loadVariant(variant);
  // 不打开任何定位表：仅用 manifest 索引与独立扫描真值逐行交叉核对
  const mismatches = crossCheck(current.manifest, current.bundleText);
  const total = current.bundleText.split("\n").length;
  $("checklog").textContent = mismatches.length === 0
    ? "通过：变体 " + variant + " 共 " + total + " 行，manifest 映射与扫描真值逐行一致" +
      "（含每段首行/末行与全部段间空行）。"
    : "失败：" + mismatches.length + " 处不一致\n" +
      mismatches.slice(0, 20).map(function (m) {
        return "  行 " + m.line + "：期望 " + m.expected + "，实际 " + m.actual;
      }).join("\n");
  $("checklog").classList.toggle("bad", mismatches.length > 0);
}

async function init() {
  const index = await fetchJson("public/bundles/index.json");
  const select = $("variant");
  index.variants.forEach(function (name) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    select.appendChild(opt);
  });
  $("run").addEventListener("click", function () {
    runDiagnostics().catch(function (e) { $("checklog").textContent = String(e); });
  });
  $("selfcheck").addEventListener("click", function () {
    runSelfCheck().catch(function (e) { $("checklog").textContent = String(e); });
  });
  await runDiagnostics();
}

init().catch(function (e) { $("checklog").textContent = String(e); });
