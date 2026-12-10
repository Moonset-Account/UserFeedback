// 浏览器端：同一地址、按阅读语言读取、窗口预算与时间线的可视化。

import {
  ProofServer,
  ReaderWindow,
  ProtocolError,
  BudgetExceededError,
} from './src/transport.js';
import { BODY_BYTES, LANGUAGES } from './src/proof.js';

const server = new ProofServer({ zh: 1, ja: 1 });
let viewer = new ReaderWindow(server);

const $ = (id) => document.getElementById(id);
const el = {
  address: $('address'),
  addressNote: $('address-note'),
  body: $('body'),
  viewLang: $('view-lang'),
  viewVersion: $('view-version'),
  viewStatus: $('view-status'),
  viewEtag: $('view-etag'),
  timeline: $('timeline'),
  serverStats: $('server-stats'),
  windowStats: $('window-stats'),
  browserLang: $('browser-lang'),
  notice: $('notice'),
  read: $('read'),
  reopen: $('reopen'),
  bump: $('bump'),
  demo: $('demo'),
};

const langMeta = (id) => LANGUAGES[id];

function currentLang() {
  return document.querySelector('input[name="lang"]:checked').value;
}

// 地址不变；语言只影响请求头与正文选择。
function updateAddress() {
  const lang = currentLang();
  el.address.textContent = `/proof?lang=${lang}`;
  el.addressNote.textContent = `${langMeta(lang).label} · 两种语言共用 /proof`;
}

function renderServer() {
  el.serverStats.innerHTML = Object.entries(LANGUAGES)
    .map(
      ([id, meta]) =>
        `<dt>${meta.label} 当前版本</dt><dd>v${server.version(id)}</dd>`,
    )
    .join('');
}

function renderWindow() {
  const revalidations = viewer.log.filter((e) => e.status === 304).length;
  const rows = [
    ['窗口正文份数', `${viewer.transmissions.length} / ${viewer.budget}`],
    ['窗口正文字节', `${viewer.bodyBytes} B`],
    ['请求次数', `${viewer.log.length}`],
    ['304 重验次数', `${revalidations}`],
    ['正文单版字节', `${BODY_BYTES} B`],
  ];
  el.windowStats.innerHTML = rows
    .map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`)
    .join('');
}

function renderTimeline() {
  if (!viewer.log.length) {
    el.timeline.innerHTML =
      '<li class="tx-empty"><span class="mono">尚无请求。点击“阅读一次”或“播放验收样例”。</span></li>';
    return;
  }
  el.timeline.innerHTML = viewer.log
    .map((e, i) => {
      const cls = e.status === 200 ? 'tx-200' : 'tx-304';
      const bytes = e.status === 200 ? `${e.bodyBytes} B` : '0 B';
      const verdict = e.notModified ? '未变 · 304' : '下发正文 · 200';
      return `<li class="${cls}">
        <span class="idx">${i + 1}</span>
        <span>${langMeta(e.lang).label} · v${e.version}</span>
        <span class="mono">${e.status}</span>
        <span class="mono">${bytes}</span>
        <span class="mono">${verdict}</span>
      </li>`;
    })
    .join('');
}

function renderView(entry) {
  el.viewLang.textContent = langMeta(entry.lang).label;
  el.viewVersion.textContent = `v${entry.version}`;
  el.viewStatus.textContent =
    entry.status === 304 ? '304 · 服务端确认未变' : '200 · 已下发正文';
  el.viewStatus.className = `pill status-${entry.status}`;
  el.viewEtag.textContent = entry.etag;
  el.body.textContent = entry.body ?? '';
  el.body.classList.toggle('is-304', entry.status === 304);
  el.body.title =
    entry.status === 304 ? '正文来自本窗口缓存，服务端只回了 304' : '';
}

function clearView(text = '') {
  el.body.textContent = text;
  el.viewLang.textContent = '—';
  el.viewVersion.textContent = '—';
  el.viewStatus.textContent = '—';
  el.viewStatus.className = 'pill';
  el.viewEtag.textContent = '—';
}

function notify(text) {
  el.notice.textContent = text;
}

function readOnce() {
  const lang = currentLang();
  try {
    const entry = viewer.read(lang);
    renderView(entry);
    renderTimeline();
    renderWindow();
    notify(
      entry.status === 304
        ? `${langMeta(lang).label} 未变：服务端只回了 304，正文复用缓存。`
        : `${langMeta(lang).label} v${entry.version}：收到新的完整正文（${BODY_BYTES} B）。`,
    );
  } catch (err) {
    if (err instanceof BudgetExceededError) {
      notify(
        `本窗口正文预算已用尽（${err.transmissions.length} 份）。请“重开空缓存窗口”。`,
      );
      return;
    }
    if (err instanceof ProtocolError) {
      notify(`协议错误：${err.message}`);
      return;
    }
    throw err;
  }
}

function reopen() {
  // 重开 = 新的空缓存窗口：预算与分槽缓存都重新起算。
  viewer = new ReaderWindow(server);
  clearView();
  renderTimeline();
  renderWindow();
  notify('已重开空缓存窗口：缓存为空，正文预算恢复为 3 份。');
}

function bumpCurrentLang() {
  const lang = currentLang();
  server.bump(lang);
  renderServer();
  notify(
    `${langMeta(lang).label} 已发布新版本 v${server.version(lang)}；下次阅读将拿到新正文。`,
  );
}

// 验收样例：中、日、中、中（第 4 次前中文升到 v2）、日。
async function playDemo() {
  viewer = new ReaderWindow(server);
  server.reset({ zh: 1, ja: 1 });
  clearView();
  renderServer();
  renderTimeline();
  renderWindow();
  el.demo.disabled = true;
  notify('播放样例：中、日、中、中（第 4 次前中文升 v2）、日。');

  const steps = [
    { lang: 'zh', bumpBefore: false },
    { lang: 'ja', bumpBefore: false },
    { lang: 'zh', bumpBefore: false },
    { lang: 'zh', bumpBefore: true },
    { lang: 'ja', bumpBefore: false },
  ];
  const summary = [];
  for (const step of steps) {
    if (step.bumpBefore) server.bump('zh');
    renderServer();
    const entry = viewer.read(step.lang);
    summary.push(`${langMeta(step.lang).label}${entry.version}(${entry.status})`);
    renderView(entry);
    renderTimeline();
    renderWindow();
    await new Promise((r) => setTimeout(r, 650));
  }
  notify(
    `样例结束：正文序列 ${summary.join(' → ')}；共传 ${viewer.transmissions.length} 份，整段正文 ${viewer.bodyBytes} 字节。`,
  );
  el.demo.disabled = false;
}

el.read.addEventListener('click', readOnce);
el.reopen.addEventListener('click', reopen);
el.bump.addEventListener('click', bumpCurrentLang);
el.demo.addEventListener('click', playDemo);

document.querySelectorAll('input[name="lang"]').forEach((input) => {
  input.addEventListener('change', () => {
    updateAddress();
    const lang = currentLang();
    const slot = viewer.slots.get(lang);
    if (slot) {
      clearView(
        `本窗口已缓存 ${langMeta(lang).label} v${slot.version} 的完整正文；点击“阅读一次”向服务端重验。`,
      );
    } else {
      clearView();
    }
    notify(`阅读语言：${langMeta(lang).label}。地址仍为同一 /proof。`);
  });
});

el.browserLang.textContent = navigator.language || '未知';
updateAddress();
renderServer();
renderTimeline();
renderWindow();

// 便于自动化核验：暴露只读快照与“回到初始状态”的演示钩子。
globalThis.__proof = {
  snapshot: () => ({
    versions: { zh: server.version('zh'), ja: server.version('ja') },
    log: viewer.log.map((e) => ({ ...e })),
    transmissions: viewer.transmissions.map((t) => ({ ...t })),
    bodyBytes: viewer.bodyBytes,
    budget: viewer.budget,
    remaining: viewer.remainingBudget,
    bodyLength: BODY_BYTES,
  }),
  reset: () => {
    server.reset({ zh: 1, ja: 1 });
    viewer = new ReaderWindow(server);
    clearView();
    renderServer();
    renderTimeline();
    renderWindow();
  },
};
