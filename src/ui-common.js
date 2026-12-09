/* 浏览器端共享辅助：建库、通知、展示格式化，全部仅访问本机资源 */

import { DraftStore } from './store.js';
import { IDBCAS, IDBVersionBackend } from './idb.js';

export const CHANNEL_NAME = 'feedback-cas-draft-channel';

export async function createStore() {
  const db = await IDBCAS.create();
  return new DraftStore(new IDBCAS(db), new IDBVersionBackend(db));
}

export function publish(message) {
  try {
    const channel = new BroadcastChannel(CHANNEL_NAME);
    channel.postMessage(message);
    channel.close();
  } catch {
    /* BroadcastChannel 不可用时退化为轮询，不影响持久化正确性 */
  }
}

export function subscribe(handler) {
  let channel = null;
  try {
    channel = new BroadcastChannel(CHANNEL_NAME);
    channel.onmessage = (event) => handler(event.data);
  } catch {
    channel = null;
  }
  return () => {
    if (channel) channel.close();
  };
}

export function formatBytes(n) {
  return `${n} B（${(n / 1024).toFixed(n % 1024 === 0 ? 0 : 2)} KiB）`;
}

export function shortHash(hash) {
  return `${hash.slice(0, 10)}…${hash.slice(-6)}`;
}

export function previewHex(data, max = 16) {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  const head = [...bytes.slice(0, max)].map((b) => b.toString(16).padStart(2, '0'));
  const suffix = bytes.length > max ? ` … (+${bytes.length - max} 字节)` : '';
  return head.join(' ') + suffix;
}

export function esc(s) {
  return String(s).replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}
