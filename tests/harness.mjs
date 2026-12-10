/* 应用级测试装配: 在 vm 沙箱中运行真实的视图脚本, DOM/网络全部可控。
 * 数据来自仓库内真实的 data/*.json, 不编造。 */
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { WindowShim } from './dom-shim.mjs';

const ROOT = fileURLToPath(new URL('..', import.meta.url));

export async function loadDataMap() {
  const names = ['R1-jia', 'R1-yi', 'R2-jia', 'R2-yi', 'R7-jia', 'R7-yi'];
  const map = {};
  for (const n of names) {
    map[`data/${n}.json`] = JSON.parse(await readFile(`${ROOT}data/${n}.json`, 'utf8'));
  }
  return map;
}

/* 手动控制的 fetch: 记录每次请求, 由测试显式 resolve */
export function makeFetch(dataMap) {
  const requests = [];
  const pending = new Map(); // url -> [resolve]
  const fetch = (url) => {
    requests.push(url);
    return new Promise((resolve) => {
      pending.set(url, [...(pending.get(url) || []), resolve]);
    });
  };
  fetch.requests = requests;
  fetch.count = (url) => requests.filter((r) => r === url).length;
  fetch.resolve = (url) => {
    const rs = pending.get(url) || [];
    pending.delete(url);
    for (const r of rs) r({ json: async () => structuredClone(dataMap[url]) });
  };
  fetch.resolveAll = () => {
    for (const url of [...pending.keys()]) fetch.resolve(url);
  };
  return fetch;
}

/* 启动应用: 在沙箱中执行 assets/receipt-view.js。
 * opts.scripts: { 'assets/check-view.js': 'auto' | 'manual' | 'hang' } */
export async function boot(opts = {}) {
  const win = new WindowShim();
  const dataMap = await loadDataMap();
  const fetch = makeFetch(dataMap);
  const scriptRequests = [];
  const manualScripts = new Map(); // src -> [() => void]

  const execScript = async (src, el) => {
    const code = await readFile(`${ROOT}${src}`, 'utf8');
    vm.runInContext(code, win.ctx, { filename: src });
    el.onload && el.onload();
  };

  win.document.onScriptAppend = (el) => {
    scriptRequests.push(el.src);
    const mode = (opts.scripts || {})[el.src] || 'auto';
    if (mode === 'hang') return;
    if (mode === 'manual') {
      manualScripts.set(el.src, [...(manualScripts.get(el.src) || []),
        () => execScript(el.src, el)]);
      return;
    }
    queueMicrotask(() => execScript(el.src, el));
  };

  const sandbox = {
    window: null,
    document: win.document,
    history: win.history,
    location: win.location,
    fetch,
    Promise,
    console,
    structuredClone,
    queueMicrotask,
    setTimeout,
    addEventListener: (type, fn) => win.addEventListener(type, fn),
    removeEventListener: () => {}
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  win.ctx = vm.createContext(sandbox);
  win.sandbox = sandbox;

  // 初始 DOM 与 index.html 中的静态结构一致
  const d = win.document;
  for (const id of ['num', 'ver', 'signer', 'items']) {
    const s = d.createElement('span');
    s.id = id;
    d.body.appendChild(s);
  }
  for (const id of ['switch-ver', 'open-check', 'close-check']) {
    const b = d.createElement('button');
    b.id = id;
    d.body.appendChild(b);
  }
  for (const num of ['R1', 'R2', 'R7']) {
    const b = d.createElement('button');
    b.setAttribute('data-open', num);
    d.body.appendChild(b);
  }
  const host = d.createElement('section');
  host.id = 'check-host';
  host.hidden = true;
  d.body.appendChild(host);

  const src = await readFile(`${ROOT}assets/receipt-view.js`, 'utf8');
  vm.runInContext(src, win.ctx, { filename: 'assets/receipt-view.js' });

  return {
    win,
    fetch,
    scriptRequests,
    scriptBytes: async () => {
      let total = src.length ? Buffer.byteLength(src) : 0;
      const loaded = new Set(scriptRequests);
      for (const s of loaded) total += Buffer.byteLength(await readFile(`${ROOT}${s}`));
      return total;
    },
    releaseScript: (src) => {
      for (const fn of manualScripts.get(src) || []) fn();
      manualScripts.delete(src);
    },
    el: (id) => win.document.getElementById(id),
    tick: async (n = 5) => {
      for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
    }
  };
}
