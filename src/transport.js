// 传输与订阅。
//
// - MemoryChannel：同进程测试用的内存消息总线，可创建多个“端口”，
//   行为对齐 BroadcastChannel：发消息时广播给其余端口，不回环给自己。
// - BroadcastTransport：浏览器里对 BroadcastChannel 的薄封装（同源、本地）。
// - PublicSubscriber：公开窗一侧的订阅者，按轮次去重并丢弃乱序旧消息。

export class MemoryChannel {
  #ports = new Set();

  constructor(name) {
    this.name = name;
  }

  connect(portId = `port-${this.#ports.size + 1}`) {
    const channel = this;
    const handlers = new Set();
    const port = {
      portId,
      post(message) {
        channel.broadcast(port, message);
      },
      onMessage(fn) {
        handlers.add(fn);
        return () => handlers.delete(fn);
      },
      close() {
        channel.#ports.delete(port);
      },
      get _handler() {
        return handlers.size ? handlers : null;
      },
    };
    this.#ports.add(port);
    return port;
  }

  broadcast(sender, message) {
    for (const other of this.#ports) {
      if (other === sender) continue;
      const handlers = other._handler;
      if (!handlers) continue;
      // 复制一份，避免接收方与发送方共享可变引用。
      const copy = structuredCloneSafe(message);
      for (const handler of [...handlers]) handler(copy);
    }
  }

  get portCount() {
    return this.#ports.size;
  }
}

function structuredCloneSafe(value) {
  if (typeof structuredClone === 'function') return structuredClone(value);
  return JSON.parse(JSON.stringify(value));
}

export class BroadcastTransport {
  constructor(channelName) {
    this.name = channelName;
    this.channel = new BroadcastChannel(channelName);
  }

  post(message) {
    this.channel.postMessage(message);
  }

  onMessage(handler) {
    const listener = (event) => handler(event.data);
    this.channel.addEventListener('message', listener);
    return () => this.channel.removeEventListener('message', listener);
  }

  close() {
    this.channel.close();
  }
}

export class PublicSubscriber {
  #transport;
  #roundId;
  #lastSeqByRound = new Map();
  #receivedByRound = new Map(); // roundId -> 实际收到的正文信封数
  #current = null;
  #unbind = null;
  #snapshotWaiters = new Map();

  constructor(transport, { roundId } = {}) {
    this.#transport = transport;
    this.#roundId = roundId ? String(roundId) : null;
  }

  start() {
    if (this.#unbind) return;
    this.#unbind = this.#transport.onMessage((message) => this.#handle(message));
  }

  #handle(message) {
    if (!message || typeof message !== 'object') return;

    if (message.kind === 'public-body') {
      if (this.#roundId != null && message.roundId !== this.#roundId) return;
      const envelope = message.envelope;
      if (!envelope || envelope.channel !== 'feedback-studio/public-body/v1') return;

      const lastSeq = this.#lastSeqByRound.get(message.roundId);
      if (lastSeq != null && envelope.seq <= lastSeq) {
        // 乱序/重复的旧回执：公开窗直接丢弃，不更新正文。
        return;
      }
      this.#lastSeqByRound.set(message.roundId, envelope.seq);
      this.#receivedByRound.set(message.roundId, (this.#receivedByRound.get(message.roundId) ?? 0) + 1);
      this.#current = { roundId: message.roundId, envelope };
      return;
    }

    if (message.kind === 'snapshot' && this.#snapshotWaiters.has(message.reqId)) {
      const { resolve, roundId } = this.#snapshotWaiters.get(message.reqId);
      this.#snapshotWaiters.delete(message.reqId);
      if (message.roundId === roundId) resolve(message.envelope);
      else resolve(null);
    }
  }

  /** 迟到的公开窗可请求当前快照；快照不计入“每轮正文数”。 */
  requestSnapshot(roundId, timeoutMs = 200) {
    const reqId = `snap-${Math.random().toString(36).slice(2)}-${Date.now()}`;
    const targetRound = String(roundId);
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.#snapshotWaiters.delete(reqId);
        resolve(null);
      }, timeoutMs);
      this.#snapshotWaiters.set(reqId, {
        roundId: targetRound,
        resolve: (envelope) => {
          clearTimeout(timer);
          resolve(envelope);
        },
      });
      this.#transport.post({ kind: 'snapshot-request', roundId: targetRound, reqId });
    });
  }

  get current() {
    return this.#current;
  }

  receivedCount(roundId = this.#roundId) {
    return this.#receivedByRound.get(String(roundId)) ?? 0;
  }

  stop() {
    if (this.#unbind) this.#unbind();
    this.#unbind = null;
  }

  close() {
    this.stop();
    if (typeof this.#transport.close === 'function') this.#transport.close();
  }
}
