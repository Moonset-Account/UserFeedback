// Read-only live verification panel. It renders window.__REPORT__ (the same
// data structure the CDP suite asserts on) so a human opening the page over a
// static server can watch the race, the rejection count and the metric.

const THRESHOLD = 1;

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmt(n, digits = 2) {
  return typeof n === "number" && Number.isFinite(n) ? n.toFixed(digits) : "—";
}

function overallMax(report) {
  return (report.cycles || []).reduce((m, c) => Math.max(m, c.maxDeltaPx || 0), 0);
}

function failedChecks(report) {
  if (!report.checks) return [];
  return Object.entries(report.checks).filter(([, ok]) => !ok).map(([k]) => k);
}

export function renderDiagnostics() {
  const report = window.__REPORT__;
  const root = document.getElementById("diagnostics");
  if (!report || !root) return;

  const maxDelta = overallMax(report);
  const metricOk = maxDelta <= THRESHOLD + 1e-6;
  const loadedCount = report.records.filter((r) => r.loaded).length;
  const failed = failedChecks(report);
  const settled = report.status === "settled";

  const pill = document.getElementById("status-pill");
  if (pill) {
    if (report.config.impl === "buggy") {
      pill.textContent = settled ? "缺陷复现已结束（负对照）" : "缺陷复现运行中…";
      pill.className = "pill pill-warn";
    } else if (settled) {
      pill.textContent = report.verdict && report.verdict.pass ? "本轮核验通过" : "核验发现不符";
      pill.className = "pill " + (report.verdict && report.verdict.pass ? "pill-ok" : "pill-bad");
    } else {
      pill.textContent = `测量中 · ${report.currentMode === "wide" ? "宽栏" : "窄栏"} epoch ${report.epoch}`;
      pill.className = "pill pill-run";
    }
  }

  const badge = document.getElementById("metric-badge");
  if (badge) {
    badge.textContent = `首字额外位移 ${fmt(maxDelta)} px / ≤ 1 px`;
    badge.className = "metric-badge " + (metricOk ? "is-ok" : "is-bad");
  }

  const cards = [
    { label: "正文首字最大额外位移", value: `${fmt(maxDelta)} px`, tone: metricOk ? "ok" : "bad",
      hint: `阈值 ${THRESHOLD} CSS px · ${report.cycles.length} 个切换周期` },
    { label: "当前栏宽 / 世代", value: `${report.currentMode === "wide" ? "宽栏 120" : "窄栏 80"} · E${report.epoch}`,
      tone: "neutral", hint: `状态 ${report.status}` },
    { label: "图片已应用", value: `${loadedCount}/${report.records.length}`,
      tone: loadedCount === report.records.length ? "ok" : "neutral",
      hint: `apply 事件 ${report.totals.applies}（含多轮）` },
    { label: "旧响应拦截", value: String(report.totals.staleRejected),
      tone: report.totals.staleRejected > 0 ? "ok" : "neutral",
      hint: report.config.impl === "buggy"
        ? `缺陷路径放行旧响应 ${report.totals.staleAppliedBuggy} 次`
        : "epoch 不一致的响应一律不写 DOM" },
    { label: "加载异常", value: String(report.totals.errors),
      tone: report.totals.errors === 0 ? "ok" : "bad", hint: "失败请求计数" },
    { label: "CLS 式偏移分", value: fmt(report.layoutShiftScore || 0, 4),
      tone: (report.layoutShiftScore || 0) === 0 ? "ok" : "bad", hint: "PerformanceObserver layout-shift" }
  ];

  root.innerHTML = `
    <div class="diag-head">
      <h2>实时核验面板</h2>
      <p>数据面 <code>window.__REPORT__</code> · 首字锚点 <code>#body-first-char</code>（Range 字形矩形）</p>
    </div>
    <div class="diag-cards">
      ${cards.map((c) => `
        <div class="diag-card tone-${c.tone}">
          <div class="diag-card-label">${esc(c.label)}</div>
          <div class="diag-card-value">${esc(c.value)}</div>
          <div class="diag-card-hint">${esc(c.hint)}</div>
        </div>`).join("")}
    </div>
    <div class="diag-verdict ${settled ? (failed.length === 0 ? "verdict-ok" : "verdict-bad") : "verdict-run"}">
      ${settled
        ? (failed.length === 0
            ? "<strong>判定通过</strong>：当前栏宽对应图版、固有尺寸、渲染盒尺寸与首字位移全部满足题面约束。"
            : `<strong>判定未通过</strong>：${esc(failed.join(", "))}。${report.config.impl === "buggy" ? "这是预期的缺陷负对照。" : ""}`)
        : "<strong>测量进行中</strong>：已在栏宽重排后建立首字基线，等待本轮图片与旧响应尾巴 settle…"}
    </div>
    <div class="diag-grid">
      <div class="diag-table-wrap">
        <table class="fig-table">
          <thead><tr>
            <th>#</th><th>朝向</th><th>期望版本</th><th>实际写入</th><th>固有尺寸</th><th>渲染盒</th><th>状态</th>
          </tr></thead>
          <tbody>
            ${report.records.map((r) => {
              const spec = window.__CROP_MANIFEST__.figures[r.index][report.currentMode];
              const naturalOk = r.natural && r.natural.w === spec.w && r.natural.h === spec.h;
              const variantOk = r.appliedVariant === report.currentMode;
              const boxOk = r.box && Math.abs(r.box.w - spec.w) <= 0.6 && Math.abs(r.box.h - spec.h) <= 0.6;
              const rowBad = settled && !(naturalOk && variantOk && boxOk);
              return `<tr class="${rowBad ? "row-bad" : ""}">
                <td>${String(r.index + 1).padStart(2, "0")}</td>
                <td>${r.orientation === "landscape" ? "横" : "竖"}</td>
                <td>${report.currentMode === "wide" ? "宽 120×" + spec.h : "窄 80×" + spec.h}</td>
                <td>${r.appliedVariant ? (r.appliedVariant === "wide" ? "宽" : "窄") : "—"}</td>
                <td>${r.natural ? `${r.natural.w}×${r.natural.h}` : "—"}</td>
                <td>${r.box ? `${fmt(r.box.w, 1)}×${fmt(r.box.h, 1)}` : "—"}</td>
                <td class="outcome-${esc(r.lastOutcome)}">${esc(r.lastOutcome)}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>
      <div class="diag-log-wrap">
        <h3>事件日志（最近 16 条）</h3>
        <ol class="event-log">
          ${report.events.slice(-16).reverse().map((e) => `<li class="ev ev-${esc(e.type)}">${eventText(e)}</li>`).join("")}
        </ol>
        <h3>测量周期</h3>
        <ol class="cycle-log">
          ${report.cycles.map((c) => `<li class="${c.pass === false ? "cycle-bad" : ""}">
            E${c.epoch} ${c.from ? esc(c.from) + "→" : "初始→"}${esc(c.to)} ·
            最大位移 <strong>${fmt(c.maxDeltaPx)}</strong>px ·
            采样 ${c.samples} · ${c.pass === null ? "进行中" : c.pass ? "合格" : "超标"}
          </li>`).join("")}
        </ol>
      </div>
    </div>
  `;

  // Keep segmented control active state in sync.
  document.querySelectorAll("[data-mode-btn]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.modeBtn === report.currentMode);
  });
}

function eventText(e) {
  const t = `+${Math.round(e.at - (window.__REPORT__.startedAt || e.at))}ms`;
  switch (e.type) {
    case "switch":
      return `${t} <b>switch</b> E${e.epoch} ${e.from || "∅"}→${e.to} (${e.reason}/${e.profile})`;
    case "request":
      return `${t} request #${String(e.index + 1).padStart(2, "0")} ${e.mode} E${e.epoch} delay=${e.delayMs}ms`;
    case "apply":
      return `${t} <b>apply</b> #${String(e.index + 1).padStart(2, "0")} ${e.mode} E${e.epoch}` +
        (e.stale ? ` <span class="tag-bad">STALE-APPLIED(${e.impl})</span>` : "") +
        ` natural=${e.natural.w}×${e.natural.h}`;
    case "stale-reject":
      return `${t} <span class="tag-ok">stale-reject</span> #${String(e.index + 1).padStart(2, "0")} ` +
        `${e.mode} E${e.epoch} → current E${e.currentEpoch} (${e.phase})`;
    case "round-complete":
      return `${t} round-complete E${e.epoch} ${e.mode} ${e.fulfilled}/${e.total}`;
    case "settled":
      return `${t} <b>settled</b> maxΔ=${fmt(e.overallMaxDeltaPx)}px rejects=${e.totals.staleRejected}`;
    case "error":
      return `${t} <span class="tag-bad">error</span> #${String(e.index + 1).padStart(2, "0")} ${esc(e.message)}`;
    default:
      return `${t} ${esc(e.type)}`;
  }
}

export function startDiagnostics() {
  renderDiagnostics();
  const timer = setInterval(renderDiagnostics, 200);
  let raf = 0;
  const schedule = () => {
    if (raf) return;
    raf = requestAnimationFrame(() => { raf = 0; renderDiagnostics(); });
  };
  window.__renderDiagnostics = renderDiagnostics;
  return { timer, schedule, render: renderDiagnostics };
}
