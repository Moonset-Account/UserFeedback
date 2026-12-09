import { HALLS, MENU, resolveHall } from "./catalog.js";
import { HallLabelLoader } from "./loader.js";

const loader = new HallLabelLoader(fetch.bind(globalThis));

const menuEl = document.getElementById("hall-menu");
const labelEl = document.getElementById("exhibit-label");
const styleHost = document.getElementById("hall-style-host");
const stampHost = document.getElementById("stamp-host");
const downloadLink = document.getElementById("stamp-download");
const statusEl = document.getElementById("status-line");

function renderMenu() {
  for (const item of MENU) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "menu-button";
    button.dataset.hallId = item.hallId;
    button.textContent = item.label;
    button.addEventListener("click", () => selectHall(item.hallId, { reason: item.label }));
    menuEl.appendChild(button);
  }
}

function applyLabel({ cssText, stampSvg, hall }) {
  styleHost.textContent = cssText;
  stampHost.innerHTML = stampSvg;
  labelEl.dataset.hall = hall.id;
  labelEl.style.color = hall.textColor;
  // The download entry always points at the final selected hall's own
  // release directory.
  downloadLink.href = hall.downloadUrl;
  downloadLink.download = "stamp.svg";
  downloadLink.classList.remove("is-hidden");
  statusEl.textContent = `当前展签：${hall.id}（文字颜色 ${hall.textColor}）`;
}

async function selectHall(hallId, opts = {}) {
  const hall = resolveHall(hallId);
  statusEl.textContent = `正在打开 ${opts.reason || hallId} 的展签…`;
  const result = await loader.selectHall(hall, applyLabel);
  if (!result.applied) {
    statusEl.textContent = `已忽略迟到的 ${result.hall.id} 印记（代际 ${result.generation}）`;
  }
  return result;
}

// Race demo: deliberately delay the west stamp, then select east before the
// west response returns. The late west stamp must never cover the east label.
async function runRaceDemo() {
  const slowWest = {
    ...HALLS.west,
    stampUrl: `${HALLS.west.stampUrl}?delay=500`,
  };
  statusEl.textContent = "竞态演示：先选西馆（印记延迟 500ms）…";
  const westPromise = loader.selectHall(slowWest, applyLabel);
  await new Promise((r) => setTimeout(r, 80));
  statusEl.textContent = "竞态演示：立即改选东馆…";
  const eastResult = await selectHall("east", { reason: "东馆（竞态演示）" });
  const westResult = await westPromise;
  const stamp = stampHost.querySelector("svg");
  const stampHall = stamp ? stamp.dataset.hall : "(none)";
  statusEl.textContent =
    `竞态结果：西馆 applied=${westResult.applied}，东馆 applied=${eastResult.applied}，` +
    `展签上的印记=${stampHall}（应为 east）`;
}

document.getElementById("race-demo").addEventListener("click", runRaceDemo);
renderMenu();
// Cold open: only the west hall's single stylesheet may be transferred.
selectHall("west", { reason: "西馆（冷开）" });
