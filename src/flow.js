// 双端口信用流控传输。
//
// 消息协议（同一 MessagePort 双向收发）：
//   发送端 -> 接收端  { type:'chunk', seq, payload }   一块 4096 字节
//   发送端 -> 接收端  { type:'eos',   total }          本端队列已发完
//   接收端 -> 发送端  { type:'grant', portId }         返还一个发送信用
//
// 流控不变量：两端口在途（已发未收到 grant）块数之和恒 <= initialCreditA + initialCreditB。
// 初始各 2 个信用，合计 4 块 = 4 * 4096 = 16384 字节 = 16KiB，正好打满峰值预算。
// 重传是同一序号的额外副本，不消耗新信用（与 TCP/HTTP2 重传不计入新窗口一致），
// 但会在统计中单独计数，并在接收端被 Reassembler 去重。

import { CHUNK_SIZE } from './data.js';

export const PEAK_BUDGET_BYTES = 16 * 1024; // 两端口合计峰值预算
const DEFAULT_INITIAL_CREDIT = 2; // 每口 2，合计 4 块

export function portOfSeq(seq) {
  return seq % 2 === 1 ? 'A' : 'B'; // 奇数 A 口，偶数 B 口
}

export class ChunkSender {
  /**
   * @param {Array<{seq:number, payload:Uint8Array}>} batch 来源批次（顺序任意）
   * @param {{A:any, B:any}} ports 两个消息端口（postMessage/onmessage 接口）
   * @param {object} [opts]
   */
  constructor(batch, ports, opts = {}) {
    this.ports = ports;
    this.initialCredit = opts.initialCredit ?? DEFAULT_INITIAL_CREDIT;
    this.retransmitRate = opts.retransmitRate ?? 0;
    this.rng = opts.rng ?? Math.random;
    this.scheduler = opts.scheduler ?? ((fn, ms) => setTimeout(fn, ms));
    this.onDrain = opts.onDrain ?? null;
    this.onRetransmit = opts.onRetransmit ?? null;

    this.credits = { A: this.initialCredit, B: this.initialCredit };
    this.queues = { A: [], B: [] };
    this.inflightByPort = { A: [], B: [] }; // 在途序号 FIFO，grant 回来时释放最旧块
    this.inflight = new Set();
    for (const chunk of [...batch].sort((a, b) => a.seq - b.seq)) {
      this.queues[portOfSeq(chunk.seq)].push(chunk);
    }
    this.total = batch.length;
    this.timers = new Set();

    this.peakInflightChunks = 0;
    this.peakInflightBytes = 0;
    this.sentChunks = 0;       // 首次发送的块数
    this.retransmitted = 0;    // 重传副本数
    this.eosSent = { A: false, B: false }; // 每口独立发 EOS（含该口本就无块的情况）

    for (const id of ['A', 'B']) {
      ports[id].onmessage = (ev) => this._handleMessage(id, ev.data);
    }
  }

  start() {
    this._pump();
    // 覆盖某端口本就没有任何块的边界：立即给该口发 EOS。
    this._maybeFinish();
  }

  get inflightChunks() {
    return this.inflight.size;
  }

  get inflightBytes() {
    return this.inflight.size * CHUNK_SIZE;
  }

  _handleMessage(portId, msg) {
    if (msg.type !== 'grant' || msg.portId !== portId) return;
    // 一个 grant 释放该口最旧的在途块（同口消息 FIFO，顺序与发送一致）。
    const oldest = this.inflightByPort[portId].shift();
    if (oldest !== undefined) this.inflight.delete(oldest);
    this.credits[portId] += 1;
    this._pump();
  }

  _pump() {
    for (const id of ['A', 'B']) {
      while (this.credits[id] > 0 && this.queues[id].length > 0) {
        const chunk = this.queues[id].shift();
        this.credits[id] -= 1;
        this.inflight.add(chunk.seq);
        this.inflightByPort[id].push(chunk.seq);
        this.sentChunks += 1;
        this.ports[id].postMessage({ type: 'chunk', seq: chunk.seq, payload: chunk.payload });
        this._recordPeak();
        this._maybeRetransmit(id, chunk);
      }
    }
    this._maybeFinish();
  }

  _recordPeak() {
    if (this.inflight.size > this.peakInflightChunks) {
      this.peakInflightChunks = this.inflight.size;
      this.peakInflightBytes = this.peakInflightChunks * CHUNK_SIZE;
    }
  }

  _maybeRetransmit(portId, chunk) {
    if (this.rng() >= this.retransmitRate) return;
    const delay = 1 + Math.floor(this.rng() * 4); // 1..4ms 后重传副本
    const timer = this.scheduler(() => {
      this.timers.delete(timer);
      this.retransmitted += 1;
      // 重传不新增在途：该序号本来就在 inflight 中，窗口占用不变。
      this.ports[portId].postMessage({ type: 'chunk', seq: chunk.seq, payload: chunk.payload });
      this.onRetransmit?.(chunk.seq);
    }, delay);
    this.timers.add(timer);
  }

  _maybeFinish() {
    for (const id of ['A', 'B']) {
      if (!this.eosSent[id] && this.queues[id].length === 0 && this.inflightByPort[id].length === 0) {
        this.eosSent[id] = true;
        this.ports[id].postMessage({ type: 'eos', total: this.total });
      }
    }
    if (this.eosSent.A && this.eosSent.B && !this._drained) {
      this._drained = true;
      this.onDrain?.(this.stats());
    }
  }

  stats() {
    return {
      total: this.total,
      sentChunks: this.sentChunks,
      retransmitted: this.retransmitted,
      inflightChunks: this.inflight.size,
      inflightBytes: this.inflightBytes,
      peakInflightChunks: this.peakInflightChunks,
      peakInflightBytes: this.peakInflightBytes,
      withinBudget: this.peakInflightBytes <= PEAK_BUDGET_BYTES,
      eosSent: this.eosSent.A && this.eosSent.B,
    };
  }
}

export class ChunkReceiver {
  /**
   * @param {{A:any, B:any}} ports
   * @param {import('./reassembler.js').Reassembler} reassembler
   * @param {object} [opts]
   */
  constructor(ports, reassembler, opts = {}) {
    this.ports = ports;
    this.reassembler = reassembler;
    this.initialCredit = opts.initialCredit ?? DEFAULT_INITIAL_CREDIT;
    // 题面：一侧收据通常晚 5ms。默认 B 口（偶数块）grant 延迟 5ms。
    this.grantDelayMs = opts.grantDelayMs ?? { A: 0, B: 5 };
    this.scheduler = opts.scheduler ?? ((fn, ms) => setTimeout(fn, ms));
    this.onComplete = opts.onComplete ?? null;
    this.onProgress = opts.onProgress ?? null;

    this.eos = { A: false, B: false };
    this.accepted = 0;
    this.duplicates = 0;
    this.grantsSent = { A: 0, B: 0 };
    this.arrivalOrder = []; // 真实到达顺序（含重复），用于演示“先看到较大编号”

    for (const id of ['A', 'B']) {
      ports[id].onmessage = (ev) => this._handleMessage(id, ev.data);
    }
  }

  start() {
    // 初始信用：每口各 2，合计 4 块在途上限。
    for (const id of ['A', 'B']) {
      for (let i = 0; i < this.initialCredit; i++) this._sendGrant(id);
    }
  }

  _sendGrant(portId) {
    this.grantsSent[portId] += 1;
    this.ports[portId].postMessage({ type: 'grant', portId });
  }

  _handleMessage(portId, msg) {
    if (msg.type === 'eos') {
      this.eos[portId] = true;
      this._maybeComplete();
      return;
    }
    if (msg.type !== 'chunk') return;

    this.arrivalOrder.push(msg.seq);
    const isNew = this.reassembler.accept(msg.seq, msg.payload);
    if (!isNew) {
      // 重传副本：去重后不返还新信用，防止重复块放大窗口。
      this.duplicates += 1;
      this.onProgress?.({ type: 'duplicate', seq: msg.seq });
      return;
    }
    this.accepted += 1;
    this.onProgress?.({ type: 'accepted', seq: msg.seq, received: this.accepted });
    const delay = this.grantDelayMs[portId] ?? 0;
    if (delay > 0) {
      this.scheduler(() => this._sendGrant(portId), delay);
    } else {
      this._sendGrant(portId);
    }
    this._maybeComplete();
  }

  get complete() {
    return this.eos.A && this.eos.B && this.reassembler.complete;
  }

  _maybeComplete() {
    if (this.complete && !this._completed) {
      this._completed = true;
      this.onComplete?.({
        accepted: this.accepted,
        duplicates: this.duplicates,
        arrivalOrder: [...this.arrivalOrder],
        grantsSent: { ...this.grantsSent },
      });
    }
  }
}
