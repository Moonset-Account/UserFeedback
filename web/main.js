// 父页：构造两个真实 MessageChannel（A/B 口），把端口转移给同源子页，
// 发送端在本页跑信用流控，统计在途峰值并展示。

import { makeBatch, CHUNK_SIZE, MAX_TOTAL, MIN_TOTAL, mulberry32 } from '../src/data.js';
import { ChunkSender, PEAK_BUDGET_BYTES } from '../src/flow.js';

const $ = (id) => document.getElementById(id);
const logEl = $('log');

function log(line, cls = '') {
  const div = document.createElement('div');
  div.className = `line ${cls}`;
  div.textContent = line;
  logEl.appendChild(div);
  logEl.scrollTop = logEl.scrollHeight;
}

const iframe = $('child');
let childReady = false;
let activeRunId = 0;
const pendingReady = [];
window.addEventListener('message', (ev) => {
  if (ev.source !== iframe.contentWindow) return;
  const msg = ev.data;
  if (msg.type === 'ready') {
    childReady = true;
    while (pendingReady.length) pendingReady.shift()();
  } else if (msg.type === 'progress' && msg.runId === activeRunId) {
    if (msg.kind === 'duplicate') {
      log(`↳ 收到重传副本 #${msg.seq}，去重丢弃，不返还新信用`, 'dup');
      $('s-dup').textContent = msg.duplicates;
    } else {
      const pct = Math.floor((msg.received / msg.total) * 100);
      $('progress-fill').style.width = `${pct}%`;
      $('progress-text').textContent = `子页已收唯一块 ${msg.received}/${msg.total}（最新 #${msg.seq}）`;
    }
  } else if (msg.type === 'complete' && msg.runId === activeRunId) {
    log(`子页重组完成：唯一 ${msg.accepted} 块，重复 ${msg.duplicates} 块`, 'ok');
    log(`到达序列前 12 个：${msg.arrivalOrder.slice(0, 12).join(', ')}…（可见跨口乱序）`);
  }
});

function whenChildReady() {
  if (childReady) return Promise.resolve();
  return new Promise((resolve) => pendingReady.push(resolve));
}

let runSeq = 0;

$('run').addEventListener('click', async () => {
  const total = Number($('total').value);
  const seed = Number($('seed').value) >>> 0;
  const retransmitRate = Number($('retransmit').value);
  const mode = $('mode').value;

  if (!Number.isInteger(total) || total < MIN_TOTAL || total > MAX_TOTAL) {
    log(`块数必须在 ${MIN_TOTAL}–${MAX_TOTAL} 之间`, 'dup');
    return;
  }

  const runId = ++runSeq;
  activeRunId = runId;
  $('run').disabled = true;
  // 重置上一批的展示
  $('progress-fill').style.width = '0';
  $('progress-text').textContent = '传输中…';
  for (const id of ['s-inflight', 's-peak', 's-retrans', 's-sent', 's-dup']) $(id).textContent = '0';
  $('s-budget').textContent = '—';
  $('s-budget').className = 'v ok';
  log(`—— 新一批 ${total} 块（种子 ${seed}，重传率 ${retransmitRate}，模式 ${mode}）——`);

  // 每批新建一对 MessageChannel，真实浏览器消息端口，端口所有权转移给子页。
  const chA = new MessageChannel();
  const chB = new MessageChannel();
  const sendPorts = { A: chA.port1, B: chB.port1 };
  const recvPorts = { A: chA.port2, B: chB.port2 };

  const initialCredit = mode === 'naive' ? 12 : 2;
  const batch = makeBatch(total, seed);

  // 等子页挂好接收端并返还初始信用后再启动发送
  await whenChildReady();
  iframe.contentWindow.postMessage(
    { type: 'init', runId, total, initialCredit },
    '*',
    [recvPorts.A, recvPorts.B],
  );
  await new Promise((resolve) => {
    const handler = (ev) => {
      if (ev.source === iframe.contentWindow && ev.data?.type === 'receiver-started' && ev.data.runId === runId) {
        window.removeEventListener('message', handler);
        resolve();
      }
    };
    window.addEventListener('message', handler);
  });

  const sender = new ChunkSender(batch, sendPorts, {
    initialCredit,
    retransmitRate,
    rng: mulberry32(seed ^ 0x51ed),
    onRetransmit: (seq) => log(`↱ 重传 #${seq}（不额外占窗）`, 'dup'),
  });

  // 把来源批次交给子页做逐字节核验（同源合成数据）
  iframe.contentWindow.postMessage({ type: 'start', runId, total, sourceBatch: batch }, '*');

  const poll = setInterval(() => {
    if (runId !== runSeq) {
      clearInterval(poll); // 已被更新的批次取代，旧轮询自行退出且不碰按钮
      return;
    }
    const st = sender.stats();
    $('s-inflight').textContent = `${st.inflightChunks} 块 / ${st.inflightBytes}B`;
    $('s-peak').textContent = `${st.peakInflightChunks} 块 / ${st.peakInflightBytes}B`;
    const budgetEl = $('s-budget');
    budgetEl.textContent = st.withinBudget ? '未超 ✓' : '超限 ✗';
    budgetEl.className = `v ${st.withinBudget ? 'ok' : 'bad'}`;
    $('s-retrans').textContent = st.retransmitted;
    $('s-sent').textContent = `${st.sentChunks}/${st.total}`;
    if (st.eosSent) {
      clearInterval(poll);
      const st2 = sender.stats();
      log(`发送端结束：峰值 ${st2.peakInflightChunks} 块 = ${st2.peakInflightBytes} 字节`, 'ok');
      if (mode === 'naive') {
        log(`对照：无流控峰值 ${st2.peakInflightBytes}B ≈ ${(st2.peakInflightBytes / 1024).toFixed(0)}KiB，超过 16KiB 预算`, 'dup');
      } else {
        log(`信用流控下峰值恰好 ${PEAK_BUDGET_BYTES}B = 16KiB，预算内`, 'ok');
      }
      if (runId === runSeq) $('run').disabled = false;
    }
  }, 16);

  sender.start();
  log(`已启动：奇数序号 → A 口，偶数序号 → B 口，单块 ${CHUNK_SIZE} 字节`);
});
