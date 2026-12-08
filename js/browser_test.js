import { runScenario, TEST_CONSTANTS } from "./harness.js";

const reportsEl = document.getElementById("reports");
const summaryEl = document.getElementById("summary");
const runBtn = document.getElementById("run");

function baseUrl() {
  return new URL(".", window.location.href).href.replace(/\/$/, "");
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderReport(report) {
  const card = el("div", "report-card");
  card.appendChild(el("h2", null,
    `${report.scenario}（段边界: ${report.config.boundaries.join(" / ")}）`));

  const checkList = el("ul", "check-list");
  for (const c of report.checks) {
    const li = el("li", "check pass");
    li.appendChild(el("span", "check-name", c.name));
    if (c.detail) li.appendChild(el("span", "check-detail", ` — ${c.detail}`));
    checkList.appendChild(li);
  }
  card.appendChild(checkList);

  const table = el("table", "meter");
  table.appendChild(el("caption", null, "外部读取汇总（仅统计字幕 .txt 字节）"));
  const thead = el("thead");
  const hr = el("tr");
  ["轮次", "请求数", "字节数", `上限/基线 (${TEST_CONSTANTS.FILE_BYTES}B/份)`]
    .forEach((h) => hr.appendChild(el("th", null, h)));
  thead.appendChild(hr);
  table.appendChild(thead);
  const tbody = el("tbody");
  const rows = [
    ["朴素 zh", report.naive.zh, "4096B 基线"],
    ["朴素 en", report.naive.en, "4096B 基线"],
    ["缓存 zh", report.cached.zh, `<= ${TEST_CONSTANTS.BUDGET / 2}B`],
    ["缓存 en", report.cached.en, `<= ${TEST_CONSTANTS.BUDGET / 2}B`],
  ];
  for (const [label, m, limit] of rows) {
    const tr = el("tr");
    tr.appendChild(el("td", null, label));
    tr.appendChild(el("td", null, String(m.requests)));
    tr.appendChild(el("td", null, `${m.bytes} B`));
    tr.appendChild(el("td", null, limit));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  card.appendChild(table);

  const planBox = el("details", "plan-box");
  planBox.appendChild(el("summary", null, "查看 32 次拖动落点与返回段（前一句 → 当前句）"));
  const pre = el("pre");
  pre.textContent = report.plan
    .map((p, i) => {
      const r = report.sampleResults[i];
      const prev = r.previous ? `S${r.previous.segment}` : "无";
      return `#${String(p.order).padStart(2, "0")} t=${p.time.toFixed(3)}  ${prev} → S${r.current.segment}`;
    })
    .join("\n");
  planBox.appendChild(pre);
  card.appendChild(planBox);
  return card;
}

async function runAll() {
  runBtn.disabled = true;
  reportsEl.innerHTML = "";
  summaryEl.textContent = "运行中…";
  const scenarios = ["scenario-a", "scenario-b"];
  let passed = 0;
  let failed = 0;
  for (const scenario of scenarios) {
    try {
      const report = await runScenario(baseUrl(), scenario);
      reportsEl.appendChild(renderReport(report));
      passed += report.checks.length;
    } catch (err) {
      failed += 1;
      const card = el("div", "report-card fail");
      card.appendChild(el("h2", null, `${scenario} 失败`));
      card.appendChild(el("pre", "error", err.stack || err.message));
      reportsEl.appendChild(card);
    }
  }
  summaryEl.className = failed ? "summary bad" : "summary good";
  summaryEl.textContent = failed
    ? `完成：${passed} 项断言通过，${failed} 个场景失败`
    : `全部通过：${passed} 项断言，覆盖 ${scenarios.length} 套段长/跳转顺序`;
  runBtn.disabled = false;
}

runBtn.addEventListener("click", runAll);
