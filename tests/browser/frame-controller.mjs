// frame-controller.mjs — 运行在隔离 iframe 中，接受 runner 的命令并回报状态。
import { SubtitlePlayer } from '../../src/subtitle-player.mjs';

const params = new URLSearchParams(location.search);
const reduced = params.get('reduced') === '1';

// 每个 iframe 是全新文档环境，资源计数天然只统计本帧的真实网络请求。
const resourceEntries = () =>
  performance.getEntriesByType('resource').map((e) => e.name);
const animPackRequests = () =>
  resourceEntries().filter((u) => u.includes('anim-pack')).length;

// 覆盖 matchMedia：模拟系统“减少动态效果”，无需改动操作系统设置
const originalMatchMedia = window.matchMedia?.bind(window);
window.matchMedia = (query) => {
  const real = originalMatchMedia ? originalMatchMedia(query) : { matches: false };
  return { ...real, matches: reduced ? true : real.matches };
};

const player = new SubtitlePlayer({
  element: document.getElementById('subtitle'),
  readerElement: document.getElementById('reader'),
  matchMedia: (q) => window.matchMedia(q),
  duration: 120,
});

const held = new Map(); // token -> 延迟回执的 confirm 函数
let seq = 0;

function snapshot() {
  return {
    reduced: player.reducedMotion,
    engineLoaded: player.engineLoaded,
    engineLoading: player.engineLoading,
    latest: player.latest?.value?.id ?? null,
    committed: player.committed?.value?.id ?? null,
    readerText: document.getElementById('reader').textContent,
    subtitleText: document.getElementById('subtitle').textContent,
    opacity: player.currentOpacity,
    animPackRequests: animPackRequests(),
    resources: resourceEntries(),
  };
}

function wait(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

window.addEventListener('message', async (event) => {
  const msg = event.data;
  if (!msg || msg.kind !== 'cmd') return;
  const reply = (payload) =>
    parent.postMessage({ kind: 'reply', id: msg.id, payload }, '*');

  try {
    switch (msg.cmd) {
      case 'ping':
        reply({ ok: true, ...snapshot() });
        break;
      case 'select': {
        // hold=1 时不自动回执，由后续 release 命令控制，制造乱序场景
        const handle = player.select(
          { id: msg.id_, text: `句子-${msg.id_}` },
          { onComplete: null },
        );
        if (msg.hold) held.set(handle.token, handle.confirm);
        reply({ ok: true, token: handle.token, ...snapshot() });
        break;
      }
      case 'release': {
        const fn = held.get(msg.token);
        let accepted = false;
        if (fn) {
          accepted = fn();
          held.delete(msg.token);
        }
        reply({ ok: true, accepted, ...snapshot() });
        break;
      }
      case 'show':
        await player.show();
        reply({ ok: true, ...snapshot() });
        break;
      case 'hide':
        await player.hide();
        reply({ ok: true, ...snapshot() });
        break;
      case 'wait':
        await wait(msg.ms ?? 50);
        reply({ ok: true, ...snapshot() });
        break;
      case 'stats':
        reply({ ok: true, ...snapshot() });
        break;
      default:
        reply({ ok: false, error: `未知命令 ${msg.cmd}` });
    }
  } catch (err) {
    reply({ ok: false, error: String(err?.message ?? err) });
  }
});

parent.postMessage({ kind: 'ready' }, '*');
