// 缓存移交原语。
// transfer 模式：转移 ArrayBuffer 所有权，交出方的旧缓存被分离（detached），可读字节归零。
// copy 模式：交出一份复制，交出方仍完整持有旧缓存（用于对照复现“旧缓存仍可读”的不合规情形）。

const supportsStructuredClone = typeof globalThis.structuredClone === 'function';

export const HANDOFF_MODES = Object.freeze(['transfer', 'copy']);

/**
 * 把一帧缓存移交给下一个持有者。
 * @param {ArrayBuffer} buffer 交出方当前持有的缓存
 * @param {'transfer'|'copy'} mode
 * @returns {Promise<ArrayBuffer>} 接收方拿到的缓存
 */
export async function handoffBuffer(buffer, mode) {
  if (mode === 'copy') {
    // 复制：原缓存保留在交出方，交出方仍可完整读取。
    return buffer.slice(0);
  }
  if (mode === 'transfer') {
    if (supportsStructuredClone) {
      // 浏览器与新版 Node：同步语义的结构化克隆 + 转移列表，源 buffer 立即 detached。
      return structuredClone(buffer, { transfer: [buffer] });
    }
    // Node 16 等无 structuredClone 的环境：MessageChannel 转移列表，语义等价。
    return transferViaMessageChannel(buffer);
  }
  throw new Error(`未知移交模式: ${String(mode)}`);
}

/** 基于 MessageChannel 的转移兜底（postMessage transfer list 同样会 detach 源缓存）。 */
async function transferViaMessageChannel(buffer) {
  let ChannelCtor = globalThis.MessageChannel;
  if (!ChannelCtor) {
    const nodeWorkers = await import('node:worker_threads');
    ChannelCtor = nodeWorkers.MessageChannel;
  }
  return new Promise((resolve, reject) => {
    const channel = new ChannelCtor();
    const sender = channel.port1;
    const receiver = channel.port2;

    const finish = (received) => {
      try {
        sender.close();
        receiver.close();
      } catch {
        // 关闭失败不影响转移结果
      }
      resolve(received);
    };

    if (typeof receiver.addEventListener === 'function') {
      receiver.addEventListener('message', (event) => finish(event.data), { once: true });
      receiver.addEventListener('messageerror', (event) => reject(event), { once: true });
      if (typeof receiver.start === 'function') receiver.start();
    } else {
      // Node 的 MessagePort 是 EventEmitter。
      receiver.once('message', finish);
      receiver.once('messageerror', reject);
    }

    sender.postMessage(buffer, [buffer]);
  });
}

/**
 * 判断缓存是否已被分离。对 detached 的 ArrayBuffer 构造视图会抛 TypeError。
 */
export function isDetachedBuffer(buffer) {
  try {
    // eslint-disable-next-line no-new
    new Uint8Array(buffer);
    return false;
  } catch {
    return true;
  }
}

/** 当前环境实际使用的转移机制说明，用于页面与测试报告展示。 */
export function transferMechanism() {
  return supportsStructuredClone
    ? 'structuredClone(value, { transfer })'
    : 'MessageChannel.postMessage(value, [transfer])';
}
