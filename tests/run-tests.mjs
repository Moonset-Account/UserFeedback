#!/usr/bin/env node
/**
 * Real-browser verification suite for the column-width / crop-race workspace.
 *
 * Uses the system Google Chrome (or Chromium via CHROME_BIN) driven over CDP
 * with zero dependencies. It starts the SAME stdlib static server documented in
 * README:  python3 -m http.server <port> --bind 127.0.0.1 --directory web
 *
 * Run:  node tests/run-tests.mjs   (or `npm test`)
 * Output: console TAP-like summary + tests/results/report.json + screenshots.
 *
 * All inputs are synthetic and all traffic stays on localhost.
 */

import fs from "node:fs";
import path from "node:path";
import {
  REPO_ROOT, WEB_DIR, RESULTS_DIR, SHOT_DIR, sleep, pickFreePort, findChrome,
  waitForHttp, startStaticServer, launchChrome, listPageTargets,
  makeTempProfileDir, CDP
} from "./cdp.mjs";

fs.mkdirSync(SHOT_DIR, { recursive: true });

const startedAt = new Date();
const results = [];
const pageErrors = [];
const consoleErrors = [];
let cdp = null;
let chrome = null;
let server = null;
let profileDir = null;
let baseUrl = null;

function assert(condition, message) {
  if (!condition) throw new Error(`assertion failed: ${message}`);
}

async function test(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    const ms = Date.now() - t0;
    results.push({ name, ok: true, ms });
    console.log(`  \x1b[32m✓\x1b[0m ${name}  (${ms}ms)`);
  } catch (error) {
    const ms = Date.now() - t0;
    const detail = error && error.stack ? error.stack.split("\n").slice(0, 4).join("\n") : String(error);
    results.push({ name, ok: false, ms, error: detail });
    console.log(`  \x1b[31m✗\x1b[0m ${name}  (${ms}ms)\n${detail.split("\n").map((l) => `      ${l}`).join("\n")}`);
  }
}

async function evalJs(expression) {
  const response = await cdp.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true
  });
  if (response.exceptionDetails) {
    const ed = response.exceptionDetails;
    throw new Error(`page evaluate exception: ${ed.exception?.description || ed.text || JSON.stringify(ed)}`);
  }
  return response.result.value;
}

async function waitFor(expression, { timeout = 25000, interval = 100, label = expression.slice(0, 80) } = {}) {
  const deadline = Date.now() + timeout;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const value = await evalJs(`(function(){ return Boolean(${expression}); })()`);
      if (value) return;
    } catch (error) {
      lastError = error;
    }
    await sleep(interval);
  }
  throw new Error(`waitFor timeout after ${timeout}ms: ${label}${lastError ? ` (${lastError.message})` : ""}`);
}

async function gotoScenario(query) {
  const url = `${baseUrl}/index.html?${query}`;
  await cdp.send("Page.navigate", { url });
  await waitFor(`document.readyState === "complete" && window.__REPORT__`, {
    timeout: 15000, label: `navigate ${query}`
  });
  // Let the synchronous boot round issue its requests and the tracker start.
  await sleep(120);
}

async function waitSettled(timeout = 30000) {
  await waitFor(`window.__REPORT__ && window.__REPORT__.status === "settled"`, {
    timeout, label: "report settled"
  });
  await sleep(60); // final rAF / DOM sampling flush
}

async function screenshot(name, { fullPage = false } = {}) {
  const shot = await cdp.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: fullPage
  });
  const file = path.join(SHOT_DIR, `${name}.png`);
  fs.writeFileSync(file, Buffer.from(shot.data, "base64"));
  return file;
}

// Independent sampler injected BEFORE every page script on every navigation.
// It measures the same first-character Range with its own rAF + interval loop;
// the suite recomputes displacement from these raw samples, not from the page's
// own tracker numbers.
const SAMPLER_SOURCE = `
window.__CDP_SAMPLES__ = [];
(function () {
  function measure() {
    try {
      var el = document.getElementById("body-first-char");
      if (!el) return;
      var range = document.createRange();
      range.selectNodeContents(el);
      var rect = range.getBoundingClientRect();
      window.__CDP_SAMPLES__.push({ t: performance.now(), x: rect.left, y: rect.top });
      if (window.__CDP_SAMPLES__.length > 30000) window.__CDP_SAMPLES__.shift();
    } catch (e) { /* sampler never breaks the page */ }
  }
  setInterval(measure, 16);
  requestAnimationFrame(function loop() { measure(); requestAnimationFrame(loop); });
})();
`;

const SUMMARY_EXPR = `(() => {
  const r = window.__REPORT__;
  const m = window.__CROP_MANIFEST__;
  const mode = r.currentMode;
  return {
    status: r.status, currentMode: r.currentMode, impl: r.config.impl, count: r.records.length,
    totals: r.totals, checks: r.checks, verdict: r.verdict,
    cycles: r.cycles.map((c) => ({
      epoch: c.epoch, from: c.from, to: c.to, startedAt: c.startedAt, endedAt: c.endedAt,
      baseline: c.baseline, maxDx: c.maxDx, maxDy: c.maxDy, maxDeltaPx: c.maxDeltaPx, pass: c.pass, samples: c.samples
    })),
    records: r.records.map((x) => ({
      index: x.index, id: x.id, orientation: x.orientation, expected: x.expectedMode,
      applied: x.appliedVariant, loaded: x.loaded, natural: x.natural, box: x.box, outcome: x.lastOutcome
    })),
    allVariant: r.records.every((x) => x.appliedVariant === mode),
    allNatural: r.records.every((x) => {
      const s = m.figures[x.index][mode];
      return x.natural && x.natural.w === s.w && x.natural.h === s.h;
    }),
    allBox: r.records.every((x) => {
      const s = m.figures[x.index][mode];
      return x.box && Math.abs(x.box.w - s.w) <= 0.6 && Math.abs(x.box.h - s.h) <= 0.6;
    })
  };
})()`;

function samplerMaxExpr(cycleIndex) {
  return `(() => {
    const cs = window.__REPORT__.cycles;
    const c = cs[${cycleIndex}];
    if (!c) return null;
    const end = cs[${cycleIndex} + 1] ? cs[${cycleIndex} + 1].startedAt : Infinity;
    let max = 0;
    for (const s of (window.__CDP_SAMPLES__ || [])) {
      if (s.t >= c.startedAt - 2 && s.t < end) {
        max = Math.max(max, Math.abs(s.x - c.baseline.x), Math.abs(s.y - c.baseline.y));
      }
    }
    return Math.round(max * 1000) / 1000;
  })()`;
}

const ORDERING_EXPR = `(() => {
  const ev = window.__REPORT__.events;
  const applies = ev.filter((e) => e.type === "apply" && e.impl === "fixed");
  const stale = ev.filter((e) => e.type === "stale-reject");
  const lastApply = applies.reduce((m, e) => Math.max(m, e.at), 0);
  const lastStale = stale.reduce((m, e) => Math.max(m, e.at), 0);
  return {
    applyCount: applies.length, staleCount: stale.length,
    staleModes: [...new Set(stale.map((e) => e.mode))],
    lastApplyAt: Math.round(lastApply), lastStaleAt: Math.round(lastStale),
    staleLastAfterApply: stale.length > 0 && lastStale > lastApply
  };
})()`;

async function main() {
  console.log("\n=== Crop race workspace — real Chrome CDP suite ===");
  console.log(`repo: ${REPO_ROOT}`);

  const chromeBin = findChrome();
  if (!chromeBin) {
    console.error("\n[environment] No Chrome/Chromium found. Install Google Chrome or set CHROME_BIN=/path/to/binary.");
    console.error("The page itself is still usable: python3 -m http.server 8123 --directory web");
    fs.writeFileSync(path.join(RESULTS_DIR, "report.json"), JSON.stringify({
      generatedAt: startedAt.toISOString(), ok: false, environmentError: "chrome-not-found", results: []
    }, null, 2));
    process.exit(2);
  }
  console.log(`chrome: ${chromeBin}`);

  const port = await pickFreePort();
  server = startStaticServer({ port, root: WEB_DIR });
  baseUrl = `http://127.0.0.1:${port}`;
  await waitForHttp(`${baseUrl}/index.html`);
  console.log(`static server: ${baseUrl} (python3 -m http.server --directory web)`);

  profileDir = makeTempProfileDir();
  chrome = await launchChrome({ chromeBin, userDataDir: profileDir });
  console.log(`chrome headless: ${chrome.browserVersion} on CDP port ${chrome.cdpPort}`);

  const targets = await listPageTargets(chrome.cdpPort);
  const pageTarget = targets.find((t) => t.type === "page" && t.webSocketDebuggerUrl) || targets.find((t) => t.webSocketDebuggerUrl);
  assert(pageTarget, "a page target exists");
  cdp = await CDP.connect(pageTarget.webSocketDebuggerUrl);
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Log.enable");

  cdp.onEvent((message) => {
    if (message.method === "Runtime.exceptionThrown") {
      const d = message.params.exceptionDetails;
      pageErrors.push(d.exception?.description || d.text || JSON.stringify(d));
    } else if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") {
      consoleErrors.push(message.params.args.map((a) => a.description || a.value || "").join(" "));
    } else if (message.method === "Log.entryAdded" && message.params.entry?.level === "error") {
      const entry = message.params.entry;
      if (!/favicon|Failed to load resource.*404/.test(entry.text)) consoleErrors.push(`[Log] ${entry.text}`);
    }
  });

  await cdp.send("Page.addScriptToEvaluateOnNewDocument", { source: SAMPLER_SOURCE });
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: 1280, height: 900, deviceScaleFactor: 1, mobile: false
  });

  // ---------------- T0: static serving & shipped asset contract ---------------
  await test("T0 本地静态服务入口与合成资源可访问（200 + MIME + 尺寸）", async () => {
    const indexRes = await fetch(`${baseUrl}/index.html`);
    assert(indexRes.status === 200, "index.html 200");
    const html = await indexRes.text();
    assert(html.includes("assets/manifest.js"), "index loads first-screen manifest");
    assert(html.includes("js/app.js"), "index loads app module");
    assert(html.includes('id="diagnostics"'), "diagnostics panel mount exists");
    assert(html.includes('data-mode-btn="narrow"') && html.includes('data-mode-btn="wide"'), "both column-width controls exist");

    const manifestRes = await fetch(`${baseUrl}/assets/manifest.js`);
    assert(manifestRes.status === 200, "manifest.js 200");
    assert((manifestRes.headers.get("content-type") || "").includes("javascript"), "manifest JS MIME");
    const manifestText = await manifestRes.text();
    assert(manifestText.includes("__CROP_MANIFEST__"), "manifest exposes global");

    const assets = [
      "assets/manifest.json",
      "css/styles.css",
      "js/app.js",
      "js/crop-controller.js",
      "js/metrics.js",
      "js/net.js",
      "js/diagnostics.js",
      "js/article-data.js",
      "assets/crops/narrow/slot-0.svg",
      "assets/crops/narrow/slot-7.svg",
      "assets/crops/wide/slot-0.svg",
      "assets/crops/wide/slot-7.svg"
    ];
    for (const asset of assets) {
      const res = await fetch(`${baseUrl}/${asset}`);
      assert(res.status === 200, `${asset} -> 200 (got ${res.status})`);
    }
    const narrowSvg = await (await fetch(`${baseUrl}/assets/crops/narrow/slot-0.svg`)).text();
    assert(narrowSvg.includes('width="80"') && narrowSvg.includes('height="54"'), "narrow slot-0 intrinsic 80x54");
    const wideSvg = await (await fetch(`${baseUrl}/assets/crops/wide/slot-0.svg`)).text();
    assert(wideSvg.includes('width="120"') && wideSvg.includes('height="80"'), "wide slot-0 intrinsic 120x80");
  });

  // ---------------- T1: manifest contract + first-screen DOM (count=24) -------
  await test("T1 首屏尺寸清单契约：80/120 宽、两版比例不同、24 图位与 DOM 一致", async () => {
    await gotoScenario("count=24&scenario=normal&mode=narrow");
    const contract = await evalJs(`(() => {
      const m = window.__CROP_MANIFEST__;
      const f = m.figures;
      return {
        total: f.length,
        widthsOk: f.every((x) => x.narrow.w === 80 && x.wide.w === 120),
        dimsOk: f.every((x) => x.narrow.h > 0 && x.wide.h > 0),
        ratiosDiffer: f.every((x) => Math.abs(x.narrow.w / x.narrow.h - x.wide.w / x.wide.h) > 0.005),
        mix24: {
          L: f.slice(0, 24).filter((x) => x.orientation === "landscape").length,
          P: f.slice(0, 24).filter((x) => x.orientation === "portrait").length
        },
        mix37: {
          L: f.slice(0, 37).filter((x) => x.orientation === "landscape").length,
          P: f.slice(0, 37).filter((x) => x.orientation === "portrait").length
        },
        domImgs: document.querySelectorAll("[data-fig-img]").length,
        img0: (() => { const i = document.querySelector("[data-fig-img]"); return {
          w: i.getAttribute("width"), h: i.getAttribute("height"),
          sw: i.style.width, sh: i.style.height, mode: i.dataset.mode
        }; })(),
        anchorText: document.getElementById("body-first-char").textContent,
        paragraphs: document.querySelectorAll(".article-body p").length
      };
    })()`);
    assert(contract.total >= 37, `manifest has >=37 figures (got ${contract.total})`);
    assert(contract.widthsOk, "every edition width is 80 / 120");
    assert(contract.dimsOk, "all heights positive");
    assert(contract.ratiosDiffer, "narrow vs wide aspect ratios differ for every figure");
    assert(contract.mix24.L > 0 && contract.mix24.P > 0, `24 篇横竖交错 (${JSON.stringify(contract.mix24)})`);
    assert(contract.mix37.L > 0 && contract.mix37.P > 0, `37 篇横竖交错 (${JSON.stringify(contract.mix37)})`);
    assert(contract.domImgs === 24, `DOM has 24 crop imgs (got ${contract.domImgs})`);
    assert(contract.img0.w === "80" && contract.img0.h === "54", `img0 attrs 80x54 (got ${contract.img0.w}x${contract.img0.h})`);
    assert(contract.img0.sw === "80px" && contract.img0.sh === "54px", "img0 CSS box manifest-sized");
    assert(contract.img0.mode === "narrow", "initial dataset mode narrow");
    assert(contract.anchorText === "长", `first body char is 长 (got ${contract.anchorText})`);
    assert(contract.paragraphs >= 40, `article has >=40 paragraphs (got ${contract.paragraphs})`);
  });

  // ---------------- T2: normal narrow load correctness ------------------------
  await test("T2 正常窄栏加载：变体/固有尺寸/渲染盒全部等于清单，首字位移 ≤1px", async () => {
    await waitSettled(15000);
    const s = await evalJs(SUMMARY_EXPR);
    assert(s.status === "settled", "report settled");
    assert(s.totals.errors === 0, `no load errors (${s.totals.errors})`);
    assert(s.currentMode === "narrow", "current mode narrow");
    assert(s.records.length === 24, "24 records");
    assert(s.allVariant, "every record appliedVariant === narrow");
    assert(s.allNatural, "every naturalWidth/Height matches narrow manifest");
    assert(s.allBox, "every rendered box matches narrow manifest");
    assert(s.cycles.length === 1, `one boot cycle (got ${s.cycles.length})`);
    const c0 = s.cycles[0];
    assert(c0.maxDeltaPx <= 1 + 1e-6, `tracker max Δ=${c0.maxDeltaPx}px`);
    assert(c0.pass === true, "cycle marked pass");
    const samplerMax = await evalJs(samplerMaxExpr(0));
    assert(samplerMax <= 1, `independent CDP sampler Δ=${samplerMax}px`);
    await screenshot("t2-normal-narrow-top");
  });

  // ---------------- T3: manual switch narrow -> wide --------------------------
  await test("T3 手动切换窄→宽：同步清单换盒，新轮图片正确，周期位移 ≤1px", async () => {
    await evalJs(`document.querySelector('[data-mode-btn="wide"]').click()`);
    await waitFor(`window.__REPORT__.cycles.length >= 2 && window.__REPORT__.status === "settled" && window.__REPORT__.cycles[1].pass !== null`,
      { timeout: 15000, label: "wide toggle settled" });
    const s = await evalJs(SUMMARY_EXPR);
    assert(s.currentMode === "wide", "current mode wide");
    assert(s.totals.errors === 0, "no errors after toggle");
    assert(s.allVariant && s.allNatural && s.allBox, "all 24 figures are correct wide edition");
    const c0 = s.cycles[0];
    const c1 = s.cycles[1];
    assert(c1.to === "wide" && c1.from === "narrow", "cycle records narrow→wide");
    assert(c1.maxDeltaPx <= 1 + 1e-6, `wide cycle tracker Δ=${c1.maxDeltaPx}px`);
    assert(c1.pass === true, "wide cycle pass");
    const samplerMax = await evalJs(samplerMaxExpr(1));
    assert(samplerMax <= 1, `independent sampler wide cycle Δ=${samplerMax}px`);
    // The normal reflow must actually move the anchor (fresh baseline differs);
    // otherwise the metric would be vacuous.
    const baselineJump = Math.abs(c1.baseline.x - c0.baseline.x) + Math.abs(c1.baseline.y - c0.baseline.y);
    assert(baselineJump > 5, `switch reflow actually moved anchor baseline (jump=${baselineJump.toFixed(1)}px)`);
    const activeBtn = await evalJs(`document.querySelector('[data-mode-btn="wide"]').classList.contains("is-active")`);
    assert(activeBtn === true, "wide segmented button active");
    await screenshot("t3-toggle-wide-top");
  });

  // ---------------- T4: switch back wide -> narrow -----------------------------
  await test("T4 手动切回宽→窄：反方向同样正确且位移 ≤1px", async () => {
    await evalJs(`document.querySelector('[data-mode-btn="narrow"]').click()`);
    await waitFor(`window.__REPORT__.cycles.length >= 3 && window.__REPORT__.status === "settled" && window.__REPORT__.cycles[2].pass !== null`,
      { timeout: 15000, label: "narrow back toggle settled" });
    const s = await evalJs(SUMMARY_EXPR);
    assert(s.currentMode === "narrow", "back to narrow");
    assert(s.allVariant && s.allNatural && s.allBox, "all figures correct narrow edition");
    const c2 = s.cycles[2];
    assert(c2.from === "wide" && c2.to === "narrow", "cycle records wide→narrow");
    assert(c2.maxDeltaPx <= 1 + 1e-6, `narrow-back cycle Δ=${c2.maxDeltaPx}px`);
    assert(c2.pass === true, "narrow-back cycle pass");
    const samplerMax = await evalJs(samplerMaxExpr(2));
    assert(samplerMax <= 1, `independent sampler narrow-back Δ=${samplerMax}px`);
    await screenshot("t4-toggle-narrow-back");
  });

  // ---------------- T5: stale-last race at counts 24 / 30 / 37 ----------------
  for (const n of [24, 30, 37]) {
    await test(`T5 旧响应晚到竞态 窄→宽（${n} 张交错横竖图，含边界 ${n}）`, async () => {
      await gotoScenario(`count=${n}&scenario=stale-last&mode=narrow&impl=fixed`);
      await waitSettled(30000);
      const s = await evalJs(SUMMARY_EXPR);
      assert(s.count === n, `record count ${n}`);
      assert(s.currentMode === "wide", "final column wide");
      assert(s.totals.errors === 0, "zero errors");
      assert(s.totals.staleRejected === n,
        `exactly ${n} stale narrow responses rejected (got ${s.totals.staleRejected})`);
      assert(s.allVariant, "every visible img is the wide crop (stale never replaced it)");
      assert(s.allNatural, "every displayed intrinsic size matches wide manifest");
      assert(s.allBox, "every rendered box matches wide manifest");
      assert(s.cycles.length === 2, `boot+switch cycles (got ${s.cycles.length})`);
      for (const c of s.cycles) {
        assert(c.maxDeltaPx <= 1 + 1e-6, `cycle E${c.epoch} Δ=${c.maxDeltaPx}px > 1`);
        assert(c.pass === true, `cycle E${c.epoch} pass`);
      }
      assert(await evalJs(samplerMaxExpr(1)) <= 1, "independent sampler: switched cycle ≤1px");
      assert(await evalJs(samplerMaxExpr(0)) <= 1, "independent sampler: boot cycle ≤1px");
      const order = await evalJs(ORDERING_EXPR);
      assert(order.staleCount === n, `ordering event stale count ${n}`);
      assert(order.staleLastAfterApply,
        `scenario really delivers old responses last (lastApply=${order.lastApplyAt}, lastStale=${order.lastStaleAt})`);
      assert(order.staleModes.length === 1 && order.staleModes[0] === "narrow", "rejected responses are the old narrow edition");
      if (n === 37) {
        await screenshot("t5-race-stale-last-37-top");
        await evalJs(`window.scrollTo(0, 3600)`);
        await sleep(250);
        await screenshot("t5-race-stale-last-37-mid");
        await evalJs(`window.scrollTo(0, 0)`);
        await sleep(100);
        await screenshot("t5-race-stale-last-37-full", { fullPage: true });
      } else if (n === 30) {
        await screenshot("t5-race-stale-last-30");
      } else {
        await screenshot("t5-race-stale-last-24");
      }
    });
  }

  // ---------------- T6: reverse race wide -> narrow (boundary typical 30) ----
  await test("T6 反向竞态 宽→窄（30 张）：旧宽版最后到同样被拦截", async () => {
    await gotoScenario("count=30&scenario=stale-last&mode=wide&impl=fixed");
    await waitSettled(30000);
    const s = await evalJs(SUMMARY_EXPR);
    assert(s.currentMode === "narrow", "final column narrow");
    assert(s.totals.staleRejected === 30, `30 stale wide rejected (got ${s.totals.staleRejected})`);
    assert(s.totals.errors === 0, "zero errors");
    assert(s.allVariant && s.allNatural && s.allBox, "all figures correct narrow edition");
    for (const c of s.cycles) assert(c.maxDeltaPx <= 1 + 1e-6 && c.pass, `cycle E${c.epoch} stable`);
    assert(await evalJs(samplerMaxExpr(1)) <= 1, "independent sampler ≤1px");
    const order = await evalJs(ORDERING_EXPR);
    assert(order.staleLastAfterApply, "old wide responses arrive after new narrow applies");
    assert(order.staleModes.join(",") === "wide", "stale edition is wide");
    await screenshot("t6-race-reverse-wide-to-narrow");
  });

  // ---------------- T7: rapid multi-toggle stress at upper boundary 37 ---------
  await test("T7 快速连续切换（37 张，4 世代）：只采用最新轮，所有周期 ≤1px", async () => {
    await gotoScenario("count=37&scenario=rapid&impl=fixed");
    // Target the FINAL cycle explicitly: between scripted switches a round can
    // transiently reach zero in-flight jobs, so a generic "settled" wait could
    // observe the earlier 3-cycle state.
    await waitFor(
      `window.__REPORT__.cycles.length === 4 && window.__REPORT__.status === "settled" && window.__REPORT__.cycles[3].pass !== null`,
      { timeout: 30000, label: "rapid final (4th) cycle settled" }
    );
    await sleep(80);
    const s = await evalJs(SUMMARY_EXPR);
    assert(s.currentMode === "wide", "script ends on wide");
    assert(s.cycles.length === 4, `4 cycles (initial + 3 switches), got ${s.cycles.length}`);
    assert(s.totals.errors === 0, "zero errors");
    assert(s.totals.staleRejected > 0, `some superseded responses rejected (${s.totals.staleRejected})`);
    assert(s.allVariant && s.allNatural && s.allBox, "final DOM fully matches final wide round");
    for (let i = 0; i < s.cycles.length; i += 1) {
      const c = s.cycles[i];
      assert(c.maxDeltaPx <= 1 + 1e-6, `cycle ${i} E${c.epoch} Δ=${c.maxDeltaPx}px`);
      assert(c.pass === true, `cycle ${i} pass`);
      const samplerMax = await evalJs(samplerMaxExpr(i));
      assert(samplerMax <= 1, `independent sampler cycle ${i} Δ=${samplerMax}px`);
    }
    await screenshot("t7-rapid-37-final-wide");
  });

  // ---------------- T8: buggy negative control (must be caught) ---------------
  await test("T8 负对照：缺陷实现（无世代校验+响应尺寸覆盖）必须产生 >1px 位移且判定失败", async () => {
    await gotoScenario("count=30&scenario=stale-last&mode=narrow&impl=buggy");
    await waitSettled(30000);
    const s = await evalJs(SUMMARY_EXPR);
    const buggyMax = Math.max(...s.cycles.map((c) => c.maxDeltaPx));
    assert(buggyMax > 1, `buggy build must move first char >1px (observed ${buggyMax.toFixed(2)}px) — metric has no teeth otherwise`);
    assert(s.verdict && s.verdict.pass === false, "report verdict must be fail in buggy mode");
    assert(s.currentMode === "wide", "column state says wide…");
    const narrowWritten = s.records.filter((r) => r.applied === "narrow").length;
    assert(narrowWritten === 30, `…but all 30 imgs were overwritten by stale narrow crops (got ${narrowWritten})`);
    assert(s.totals.staleAppliedBuggy === 30, `buggy path applied 30 stale responses (got ${s.totals.staleAppliedBuggy})`);
    assert(s.checks.allCyclesWithinOnePx === false, "cycle check flags the shift");
    await screenshot("t8-buggy-negative-control");
    console.log(`      (negative control observed max first-char shift = ${buggyMax.toFixed(2)}px)`);
  });

  // ---------------- T9: no uncaught page errors / console errors ---------------
  await test("T9 全部场景无未捕获异常与 console.error", async () => {
    assert(pageErrors.length === 0, `page exceptions: ${pageErrors.slice(0, 3).join(" | ")}`);
    const realConsoleErrors = consoleErrors.filter((e) => !/favicon/i.test(e));
    assert(realConsoleErrors.length === 0, `console errors: ${realConsoleErrors.slice(0, 3).join(" | ")}`);
  });

  // ---------------- Write report + cleanup ------------------------------------
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  const report = {
    generatedAt: new Date().toISOString(),
    startedAt: startedAt.toISOString(),
    durationMs: Date.now() - startedAt.getTime(),
    ok: failed === 0,
    chromeBin,
    chromeVersion: chrome?.browserVersion || null,
    server: `python3 -m http.server ${port} --bind 127.0.0.1 --directory web`,
    baseUrl,
    thresholdCssPx: 1,
    totals: { tests: results.length, passed, failed },
    pageErrors,
    consoleErrors,
    results,
    screenshots: fs.existsSync(SHOT_DIR) ? fs.readdirSync(SHOT_DIR).filter((f) => f.endsWith(".png")) : []
  };
  fs.writeFileSync(path.join(RESULTS_DIR, "report.json"), JSON.stringify(report, null, 2));

  console.log(`\n=== ${passed}/${results.length} tests passed${failed ? `, ${failed} FAILED` : ""} ===`);
  console.log(`report: ${path.join(RESULTS_DIR, "report.json")}`);
  console.log(`screenshots: ${SHOT_DIR}`);

  cdp?.close();
  chrome?.stop();
  server?.stop();
  await sleep(300); // let Chrome release the profile directory
  if (profileDir) {
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch { /* temp dir may linger; OS cleans it */ }
  }

  process.exit(failed === 0 ? 0 : 1);
}

main().catch((error) => {
  console.error("\n[runner fatal]", error);
  try {
    fs.writeFileSync(path.join(RESULTS_DIR, "report.json"), JSON.stringify({
      generatedAt: new Date().toISOString(), ok: false,
      fatal: error && error.stack ? error.stack : String(error), results
    }, null, 2));
  } catch { /* best effort */ }
  try { cdp?.close(); } catch { /* ignore */ }
  try { chrome?.stop(); } catch { /* ignore */ }
  try { server?.stop(); } catch { /* ignore */ }
  if (profileDir) { try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch { /* ignore */ } }
  process.exit(1);
});
