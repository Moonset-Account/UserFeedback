// app.js —— 双窗口印样登记应用（每个窗口独立加载本模块）
// 落实题面：
//   试印 / 正式印两个入口；正式印按印次标记幂等；
//   迟到旧回执不回退按钮状态（见 store.js）；
//   网络短断恢复后自动重新取得同一回执；
//   正文按内容哈希去重，同一印次全程只传一次完整 16 KiB 正文。

import { Control } from './control.js';
import { MockFactory } from './mock-factory.js';
import { ReceiptStore } from './store.js';
import { buildBody, hashBody, BodyStore, BODY_BYTES, byteLength } from './body.js';

const $ = (sel) => document.querySelector(sel);

export function createApp() {
  const params = new URLSearchParams(location.search);
  const windowId = params.get('win') || 'win-A';

  const store = new ReceiptStore(windowId);
  let currentRunId = params.get('run') || 'RUN-001';
  let currentBody = null;
  let currentHash = null;
  const inFlight = new Set(); // 本窗进行中的端点，防重复点击

  const els = {
    winId: $('#win-id'),
    net: $('#net-status'),
    runId: $('#run-id'),
    bodyInfo: $('#body-info'),
    btnTrial: $('#btn-trial'),
    btnFormal: $('#btn-formal'),
    btnRefresh: $('#btn-refresh'),
    head: $('#head-state'),
    receipts: $('#receipt-list'),
    log: $('#event-log'),
  };

  function log(msg) {
    const line = document.createElement('div');
    line.className = 'log-line';
    line.textContent = `[${new Date().toLocaleTimeString()}] ${msg}`;
    els.log.prepend(line);
  }

  async function prepareBody() {
    currentBody = buildBody(currentRunId);
    currentHash = await hashBody(currentBody);
    BodyStore.save(currentHash, currentBody);
    els.bodyInfo.textContent =
      `正文 ${byteLength(currentBody)} 字节（16 KiB）｜哈希 ${currentHash.slice(0, 12)}…`;
  }

  // 组装提交载荷：已上传过的正文只发哈希引用，不重复发送完整字节
  function buildPayload() {
    const base = { runId: currentRunId, windowId, bodyHash: currentHash };
    if (BodyStore.isUploaded(currentHash)) {
      return { ...base, bodyRef: true };
    }
    return { ...base, body: currentBody };
  }

  function setBusy(endpoint, busy) {
    if (busy) inFlight.add(endpoint);
    else inFlight.delete(endpoint);
    render();
  }

  async function submit(kind) {
    const endpoint = kind; // 'trial' | 'formal'
    if (inFlight.has(endpoint)) return;
    setBusy(endpoint, true);
    try {
      const payload = buildPayload();
      const receipt = kind === 'trial'
        ? await MockFactory.trial(payload)
        : await MockFactory.formal(payload);

      // 只有登记成功才记账“已上传”，失败请求不会污染去重缓存
      const sentBytes = payload.bodyRef ? 0 : BODY_BYTES;
      BodyStore.markUploaded(currentHash, currentRunId, sentBytes);

      const r = store.ingest(receipt);
      if (r.ignored) {
        log(`迟到的${kind === 'trial' ? '试印' : '旧版'}回执已留档，当前正式印状态保持不变`);
      } else if (r.duplicate) {
        log(`${receipt.duplicate ? '重复正式印' : '同一回执'}幂等合并，按钮状态未回退`);
      } else {
        log(`${kind === 'trial' ? '试印' : '正式印'}回执已接收（${payload.bodyRef ? '正文引用，未重传' : '完整正文 16 KiB'}）`);
      }
    } catch (err) {
      if (err.name === 'NetworkError') {
        log(`网络短断，${kind === 'trial' ? '试印' : '正式印'}请求未达印厂，恢复后将自动重取回执`);
      } else {
        log(`请求失败：${err.message}`);
      }
    } finally {
      setBusy(endpoint, false);
    }
  }

  // 重连 / 手动查看：重新从印厂取回同一印次的全部回执（幂等，不回退）
  async function refreshReceipts() {
    try {
      const receipts = await MockFactory.receipts(currentRunId);
      const results = store.ingestAll(receipts);
      const merged = results.filter((r) => r.duplicate).length;
      if (merged > 0) log(`重新取得 ${receipts.length} 张回执，其中 ${merged} 张为同一回执幂等合并`);
      else if (receipts.length) log(`重新取得 ${receipts.length} 张回执`);
      return receipts;
    } catch (err) {
      if (err.name === 'NetworkError') log('重连尚未恢复，回执暂不可取');
      else log(`回执查询失败：${err.message}`);
      return [];
    }
  }

  function renderNet() {
    const offline = Control.getMode() === 'offline';
    els.net.textContent = offline ? '● 离线（网络短断）' : '● 在线';
    els.net.className = offline ? 'net offline' : 'net online';
  }

  function render() {
    renderNet();
    const run = store.getRun(currentRunId);
    const head = run && run.receipts.find((r) => r.id === run.headId);

    els.runId.textContent = currentRunId;
    els.winId.textContent = windowId;

    const trialBusy = inFlight.has('trial');
    const formalBusy = inFlight.has('formal');
    els.btnTrial.disabled = trialBusy;
    els.btnFormal.disabled = formalBusy || (head && head.kind === 'formal');
    els.btnTrial.textContent = trialBusy ? '试印发送中…' : '试印入口';
    els.btnFormal.textContent = formalBusy ? '正式印发送中…' : '正式印入口';

    if (!head) {
      els.head.textContent = '当前版别：未发送';
      els.head.className = 'head none';
    } else {
      const label = head.kind === 'formal' ? '正式印（已登记）' : '试印';
      els.head.textContent =
        `当前版别：${label}｜有效印章顺序：${head.stamps.join(' → ')}｜原提交窗：${head.windowId}`;
      els.head.className = head.kind === 'formal' ? 'head formal' : 'head trial';
    }

    els.receipts.innerHTML = '';
    if (run) {
      for (const r of [...run.receipts].sort((a, b) => b.seq - a.seq)) {
        const item = document.createElement('div');
        item.className = `receipt ${r.kind}${r.id === run.headId ? ' head' : ' stale'}`;
        const origin = r.windowId === windowId ? '本窗' : r.windowId;
        item.textContent =
          `${r.kind === 'formal' ? '正式印' : '试印'} 回执 ${r.id}｜版别 v${r.version}｜` +
          `印章：${r.stamps.join(' → ')}｜原提交窗：${origin}｜${r.duplicate ? '重复请求合并｜' : ''}` +
          `${r.id === run.headId ? '当前版别' : '历史留档'}`;
        els.receipts.appendChild(item);
      }
    }
  }

  // ---- 事件绑定 ----
  els.btnTrial.addEventListener('click', () => submit('trial'));
  els.btnFormal.addEventListener('click', () => submit('formal'));
  els.btnRefresh.addEventListener('click', refreshReceipts);

  Control.onChange(() => {
    render();
    if (Control.getMode() === 'online') {
      log('网络恢复，自动重新取得回执…');
      refreshReceipts();
    }
  });
  store.subscribe(render);

  // ---- 初始化 ----
  prepareBody().then(() => {
    render();
    refreshReceipts();
  });
  render();

  // ---- 测试控制面 API ----
  window.app = {
    windowId,
    // 仅供同源自动化测试台访问的内部仓储钩子（不参与业务流程）
    __store: store,
    submit,
    refreshReceipts,
    getRun: () => store.getRun(currentRunId),
    getState: () => JSON.parse(JSON.stringify(store.state)),
    getBodyHash: () => currentHash,
    getBodyBytes: () => (currentBody ? byteLength(currentBody) : 0),
    isFormalButtonEnabled: () => !els.btnFormal.disabled,
    getHead: () => {
      const run = store.getRun(currentRunId);
      return run ? run.receipts.find((r) => r.id === run.headId) || null : null;
    },
    async switchRun(runId) {
      currentRunId = runId;
      await prepareBody();
      await refreshReceipts();
      render();
    },
  };

  return window.app;
}

createApp();
