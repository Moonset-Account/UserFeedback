// Node 端的消息端口模拟：与浏览器 MessagePort 同样的异步 FIFO 语义。
// Uint8Array 经 structuredClone 拷贝，杜绝两端意外共享同一块内存。

export class NodePort {
  constructor(label = 'port') {
    this.label = label;
    this._peer = null;
    this._queue = [];
    this.onmessage = null;
  }

  postMessage(message) {
    const copy = structuredClone(message);
    this._peer._enqueue(copy);
  }

  _enqueue(message) {
    if (this.onmessage) {
      queueMicrotask(() => this.onmessage({ data: message }));
    } else {
      // handler 尚未挂载时先排队，挂载后在下一个微任务排空
      this._queue.push(message);
    }
  }

  set onmessage(fn) {
    this._onmessage = fn;
    if (fn && this._queue.length) {
      const pending = this._queue.splice(0);
      queueMicrotask(() => {
        for (const message of pending) fn({ data: message });
      });
    }
  }

  get onmessage() {
    return this._onmessage ?? null;
  }
}

/** 返回一对互通端口 { A,B }，分别供发送端 / 接收端两侧使用。 */
export function createPortPair(label) {
  const left = new NodePort(`${label}:left`);
  const right = new NodePort(`${label}:right`);
  left._peer = right;
  right._peer = left;
  return { left, right };
}

/** 构造双端口测试夹具：sendPorts 给发送端，recvPorts 给接收端。 */
export function createDualPorts() {
  const pairA = createPortPair('A');
  const pairB = createPortPair('B');
  return {
    sendPorts: { A: pairA.left, B: pairB.left },
    recvPorts: { A: pairA.right, B: pairB.right },
  };
}
