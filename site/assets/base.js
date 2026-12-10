/* Feedback Studio synthetic recording page: base runtime.
 * Keeps all initial text in the HTML and loads channel analysis on demand.
 */
const SCRIPT_PATH = {
  left: "./assets/left.js",
  right: "./assets/right.js"
};

const moduleCache = { left: null, right: null };
const modulePromises = { left: null, right: null };
const expanded = new Set();
const channelOpen = { left: true, right: false };

async function loadAnalysis(channel) {
  if (moduleCache[channel]) return moduleCache[channel];
  if (!modulePromises[channel]) {
    modulePromises[channel] = import(SCRIPT_PATH[channel]).then((module) => {
      moduleCache[channel] = module;
      return module;
    }).catch((error) => {
      modulePromises[channel] = null;
      throw error;
    });
  }
  return modulePromises[channel];
}

function cardLabel(card) {
  return card.querySelector(".channel-name").textContent.trim();
}

function setPanelLoading(panel, label) {
  panel.innerHTML = `<p class="status" role="status">${label}分析脚本正在按需下载…</p>`;
}

function setPanelError(panel, label) {
  panel.innerHTML = `<p class="status" role="alert">${label}分析脚本暂时不可用，文字读数仍由基础页面提供。</p>`;
}

async function expandCard(card) {
  const channel = card.dataset.channel;
  if (!channelOpen[channel]) return;

  const cardId = card.dataset.cardId;
  const button = card.querySelector(".card__head");
  const panel = card.querySelector(".card__panel");
  const label = cardLabel(card);

  if (!expanded.has(cardId)) {
    expanded.add(cardId);
    button.setAttribute("aria-expanded", "true");
    panel.hidden = false;
    setPanelLoading(panel, label);
    try {
      const analysis = await loadAnalysis(channel);
      analysis.mount(card, cardId);
      panel.dataset.ready = "true";
    } catch (error) {
      expanded.delete(cardId);
      button.setAttribute("aria-expanded", "false");
      setPanelError(panel, label);
      window.setTimeout(() => {
        if (!expanded.has(cardId)) panel.hidden = true;
      }, 1600);
      throw error;
    }
  } else {
    expanded.delete(cardId);
    button.setAttribute("aria-expanded", "false");
    panel.hidden = true;
  }
}

function enableRightChannel() {
  if (channelOpen.right) return;
  channelOpen.right = true;
  document.querySelectorAll('.card[data-channel="right"]').forEach((card) => {
    card.classList.remove("card--locked");
    const button = card.querySelector(".card__head");
    button.disabled = false;
    const panel = card.querySelector(".card__panel");
    panel.querySelector(".status").textContent = "右声部已开启，展开卡片时才下载分析脚本。";
  });
  const state = document.querySelector("#right-state");
  state.textContent = "右声部：已开启";
  state.style.color = "var(--ok)";
  const gate = document.querySelector("#enable-right");
  gate.disabled = true;
  gate.textContent = "右声部已开启";
}

function bindPage() {
  document.querySelectorAll(".card").forEach((card) => {
    const button = card.querySelector(".card__head");
    button.addEventListener("click", () => {
      expandCard(card).catch(() => {
        /* The panel records the failure; initial text readings remain visible. */
      });
    });
  });
  document.querySelector("#enable-right").addEventListener("click", enableRightChannel);
}

bindPage();

export const recordingPage = {
  loadAnalysis,
  enableRightChannel,
  expandCard,
  isChannelOpen: (channel) => channelOpen[channel],
  isLoaded: (channel) => Boolean(moduleCache[channel])
};
// Synthetic padding keeps the generated chunk at an exact KiB size:
/*xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx*/