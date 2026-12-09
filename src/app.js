// app.js — browser controller for the calibrator fleet.
// All Wasm work goes through WasmEngine, so opening/switching panels never
// triggers another compilation after the first two.

import { WasmEngine } from "./wasm-engine.js";
import {
  GENERATIONS,
  GENERATION_BY_ID,
  buildFleetPlan,
  bootFleet,
  clampFleetSize,
  createCachingLoader,
  createBrowserWasmHooks,
  HIGH_READING_THRESHOLD,
} from "./calibrator.js";

const $ = (id) => document.getElementById(id);

const state = {
  engine: null,
  loader: null,
  sessions: [],
  selectedIndex: null,
  switches: 0,
  timer: null,
};

function formatTime(t) {
  return new Date(t).toLocaleTimeString("zh-CN", { hour12: false });
}

function renderEventLog(engine) {
  const ol = $("event-log");
  ol.innerHTML = "";
  for (const entry of engine.events.entries.slice(-80)) {
    const li = document.createElement("li");
    const key = entry.detail?.key ?? "";
    li.innerHTML = `<span class="t">${formatTime(entry.t)}</span><span class="kind ${entry.kind}">${entry.kind}</span><span>${key}</span>`;
    ol.appendChild(li);
  }
  ol.scrollTop = ol.scrollHeight;
}

function updateStats() {
  const high = state.sessions.filter((s) => s.isHighReading).length;
  $("stat-fleet").textContent = String(state.sessions.length);
  $("stat-compiles").textContent = state.engine ? `${state.engine.compilationCount}/2` : "—";
  $("stat-instances").textContent = state.engine ? String(state.engine.instantiationCount) : "—";
  $("stat-high").textContent = String(high);
  $("stat-switches").textContent = String(state.switches);
}

function cardElement(session, index) {
  const card = document.createElement("button");
  card.type = "button";
  card.className = `card ${session.generation.accent}`;
  card.dataset.index = String(index);
  if (state.selectedIndex === index) card.classList.add("active");
  const highCls = session.isHighReading ? " high" : "";
  const highPill = session.isHighReading ? `<span class="high-pill">≥${HIGH_READING_THRESHOLD} 改值</span>` : "";
  card.innerHTML = `
    <div class="card-top">
      <span class="serial">${session.serial}</span>
      <span class="badge ${session.generation.accent}">${session.generation.short}</span>
    </div>
    <div class="readout${highCls}" data-role="readout">${session.read()}</div>
    <div class="card-meta">出厂 ${session.generation.factoryReading} · g: i32 可变</div>
    ${highPill}
  `;
  card.addEventListener("click", () => selectPanel(index));
  return card;
}

function renderGrid() {
  const grid = $("fleet-grid");
  grid.innerHTML = "";
  state.sessions.forEach((session, index) => {
    grid.appendChild(cardElement(session, index));
  });
}

// Only DOM text is refreshed during live updates; panels themselves are never
// rebuilt, so scroll position and open panel survive every tick.
function refreshReadouts() {
  document.querySelectorAll("#fleet-grid .card").forEach((card) => {
    const index = Number(card.dataset.index);
    const session = state.sessions[index];
    const readout = card.querySelector('[data-role="readout"]');
    if (readout) readout.textContent = String(session.read());
    readout.classList.toggle("high", session.isHighReading);
    card.classList.toggle("active", state.selectedIndex === index);
  });
  updateStats();
  if (state.selectedIndex !== null) renderDetail(state.selectedIndex);
}

function selectPanel(index) {
  state.selectedIndex = index;
  state.switches += 1;
  const detail = $("detail-pane");
  detail.classList.add("active-mobile");
  $("btn-back").hidden = false;
  document
    .querySelectorAll("#fleet-grid .card")
    .forEach((c) => c.classList.toggle("active", Number(c.dataset.index) === index));
  renderDetail(index);
  updateStats();
}

function renderDetail(index) {
  const slot = $("detail-slot");
  const session = state.sessions[index];
  if (!session) {
    slot.innerHTML = '<p class="detail-empty">点击左侧任一校准仪卡片，打开它的独立会话面板。</p>';
    return;
  }
  const highCls = session.isHighReading ? " high" : "";
  const rows = session.writes
    .slice(-8)
    .reverse()
    .map(
      (w) =>
        `<tr><td>${formatTime(w.t)}</td><td>${w.before}</td><td>${w.requested}</td><td>${w.after}</td></tr>`,
    )
    .join("");
  slot.innerHTML = `
    <div class="detail-version">
      <span class="badge ${session.generation.accent}">${session.generation.label}</span>
      <span class="serial">${session.serial}</span>
    </div>
    <div class="detail-readout">
      <div class="value${highCls}" data-role="detail-value">${session.read()}</div>
      <div class="sub">可变全局 g（i32）· 出厂读数 ${session.generation.factoryReading}</div>
    </div>
    <div class="write-row">
      <input id="write-input" type="number" placeholder="写入整数（ToInt32 回绕）" />
      <button id="btn-write" type="button">写入 g</button>
    </div>
    <div class="preset-row">
      <button type="button" data-preset="90">写 90（阈值）</button>
      <button type="button" data-preset="91">写 91</button>
      <button type="button" data-preset="120">写 120</button>
      <button type="button" data-preset="2147483648">写 2³¹（回绕）</button>
      <button type="button" data-preset="90.9">写 90.9（截断）</button>
      <button id="btn-reset" type="button">恢复出厂</button>
    </div>
    <ul class="detail-facts">
      <li><span>当前读数</span><span data-role="detail-fact">${session.read()}</span></li>
      <li><span>出厂读数</span><span>${session.generation.factoryReading}</span></li>
      <li><span>是否原值</span><span>${session.isFactoryReading ? "是" : "否"}</span></li>
      <li><span>是否 ≥90 改值</span><span>${session.isHighReading ? "是" : "否"}</span></li>
      <li><span>实例序号</span><span>#${index + 1} / ${state.sessions.length}</span></li>
    </ul>
    <div class="history">
      <table>
        <thead><tr><th>时间</th><th>写前</th><th>请求值</th><th>写后</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="4">暂无写入记录</td></tr>'}</tbody>
      </table>
    </div>
  `;

  const doWrite = (raw) => {
    const value = Number(raw);
    session.write(Number.isFinite(value) ? value : 0);
    renderDetail(index);
    refreshReadouts();
  };
  $("btn-write").addEventListener("click", () => {
    doWrite($("write-input").value);
  });
  $("write-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") doWrite(ev.target.value);
  });
  slot.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.addEventListener("click", () => doWrite(btn.dataset.preset));
  });
  $("btn-reset").addEventListener("click", () => {
    session.reset();
    renderDetail(index);
    refreshReadouts();
  });
}

async function reboot(sizeInput) {
  if (state.timer) {
    clearInterval(state.timer);
    state.timer = null;
  }
  const size = clampFleetSize(sizeInput ?? $("fleet-size").value);
  $("fleet-size").value = size;
  $("boot-hint").textContent = "正在编译两代二进制（每代最多一次）并实例化全部仪器…";
  $("fleet-grid").innerHTML = "";
  $("detail-slot").innerHTML = '<p class="detail-empty">正在启动机群…</p>';

  state.loader = createCachingLoader();
  const hooks = createBrowserWasmHooks(state.loader);
  state.engine = new WasmEngine(hooks);
  state.engine.events.add = new Proxy(state.engine.events.add, {
    apply(target, thisArg, args) {
      const ret = Reflect.apply(target, thisArg, args);
      renderEventLog(state.engine);
      return ret;
    },
  });

  const t0 = performance.now();
  const plan = buildFleetPlan(size);
  state.sessions = await bootFleet(plan, state.engine);
  const bootMs = performance.now() - t0;

  state.selectedIndex = null;
  state.switches = 0;
  renderGrid();
  renderDetail(null);
  updateStats();
  renderEventLog(state.engine);
  const genSummary = GENERATIONS.map(
    (g) => `${g.short} 出厂 ${g.factoryReading}（编译 ${state.engine.hasCompiled(g.wasmPath) ? "1 次" : "0 次"}）`,
  ).join("，");
  $("boot-hint").textContent =
    `开机完成：${size} 台，实际编译 ${state.engine.compilationCount} 次、实例化 ${state.engine.instantiationCount} 次，` +
    `开机耗时 ${bootMs.toFixed(1)}ms。${genSummary}。此后切换面板只走模块缓存，零编译。`;
}

// Simulated field activity: some instruments get high readings while others
// keep their original values; readers and writers coexist on the same page.
function startAutoToggle() {
  if (state.timer) clearInterval(state.timer);
  state.timer = setInterval(() => {
    state.sessions.forEach((session, i) => {
      if (i % 4 === 0) {
        const candidates = [90, 95, 100, 130, session.generation.factoryReading];
        const pick = candidates[Math.floor(Math.random() * candidates.length)];
        session.write(pick);
      }
    });
    refreshReadouts();
  }, 1200);
}

function bindUi() {
  $("btn-reboot").addEventListener("click", () => reboot());
  $("fleet-size").addEventListener("change", (ev) => reboot(ev.target.value));
  $("auto-toggle").addEventListener("change", (ev) => {
    if (ev.target.checked) startAutoToggle();
    else if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
  });
  $("btn-clear-log").addEventListener("click", () => {
    state.engine?.events.clear();
    renderEventLog(state.engine);
  });
  $("btn-back").addEventListener("click", () => {
    $("detail-pane").classList.remove("active-mobile");
    $("btn-back").hidden = true;
  });
}

bindUi();
reboot().catch((err) => {
  $("boot-hint").textContent = `开机失败：${err.message ?? err}`;
  console.error(err);
});

// Test hooks for test/browser.html (same-origin ES module context).
globalThis.__calibratorApp = {
  get state() {
    return state;
  },
  reboot,
  GENERATIONS,
  GENERATION_BY_ID,
  HIGH_READING_THRESHOLD,
};
