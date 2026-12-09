// 子页：接收父页转移的两个 MessagePort，跑 ChunkReceiver + Reassembler。

import { ChunkReceiver } from '../src/flow.js';
import { Reassembler } from '../src/reassembler.js';
import { renderAssembled, renderChunks } from '../src/render.js';

const $ = (id) => document.getElementById(id);

// 通知父页子页脚本已就绪
parent.postMessage({ type: 'ready' }, '*');

let currentRun = null;

window.addEventListener('message', (ev) => {
  const msg = ev.data;
  if (!msg || typeof msg !== 'object') return;

  if (msg.type === 'init') {
    // 端口随消息所有权转移进来
    const ports = { A: ev.ports[0], B: ev.ports[1] };
    const reassembler = new Reassembler(msg.total);

    // 重置上一批视图
    $('c-unique').textContent = `0/${msg.total}`;
    $('c-dup').textContent = '0';
    $('c-grant-a').textContent = '0';
    $('c-grant-b').textContent = '0';
    $('c-progress').style.width = '0';
    $('c-status').textContent = '接收中…';
    $('chunks-view').innerHTML = '<div class="empty-hint">尚未到齐</div>';
    $('assembled-view').innerHTML = '';

    const receiver = new ChunkReceiver(ports, reassembler, {
      initialCredit: msg.initialCredit, // 由父页按流控模式下发，两端严格一致
      grantDelayMs: { A: 0, B: 5 }, // 题面：一侧收据晚 5ms
      onProgress: (e) => {
        if (e.type === 'duplicate') {
          parent.postMessage({
            type: 'progress', runId: msg.runId, kind: 'duplicate',
            seq: e.seq, duplicates: reassembler.duplicates.length,
          }, '*');
          $('c-dup').textContent = reassembler.duplicates.length;
        } else {
          parent.postMessage({
            type: 'progress', runId: msg.runId, kind: 'accepted',
            seq: e.seq, received: e.received, total: msg.total,
          }, '*');
          $('c-unique').textContent = `${e.received}/${msg.total}`;
          $('c-progress').style.width = `${(e.received / msg.total) * 100}%`;
          $('c-status').textContent = `已到 #${e.seq}（到达顺序可能乱序，按序号归位）`;
        }
      },
      onComplete: (info) => {
        $('c-grant-a').textContent = info.grantsSent.A;
        $('c-grant-b').textContent = info.grantsSent.B;
        $('c-status').textContent = `到齐：${info.accepted} 个唯一块，丢弃 ${info.duplicates} 个重传副本`;
        parent.postMessage({ type: 'complete', runId: msg.runId, ...info }, '*');
        renderChunks($('chunks-view'), reassembler.groups());
        const renderResult = () => {
          const sourceBatch = currentRun?.sourceBatch;
          if (sourceBatch) renderAssembled($('assembled-view'), reassembler.assemble(), sourceBatch);
        };
        // start（来源批次）与 init 分两条消息；完成时若还没到，微任务后重试一次
        renderResult();
        if (!currentRun?.sourceBatch) queueMicrotask(renderResult);
      },
    });

    currentRun = { runId: msg.runId, reassembler, receiver, sourceBatch: null };
    receiver.start();
    parent.postMessage({ type: 'receiver-started', runId: msg.runId }, '*');
  }

  if (msg.type === 'start') {
    if (currentRun && currentRun.runId === msg.runId) {
      currentRun.sourceBatch = msg.sourceBatch;
    }
  }
});
