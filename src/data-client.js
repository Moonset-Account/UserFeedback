/**
 * 本地静态样例数据加载。
 * 所有输入均为随题合成的 localhost 静态文件：
 *  - data/keys.json        两代 16 字节合成样本密钥（非真实凭据）
 *  - data/annotations.json  合成密封批注信封（含每 7 条一次的标签翻转）
 */

import { KeyStore, hexToBytes } from './core.js';

export async function fetchJson(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) {
    throw new Error(`静态资源加载失败：${url} -> HTTP ${response.status}`);
  }
  return response.json();
}

/** 并行加载密钥清单与批注数据集。 */
export async function loadSampleBundle() {
  const [keysDoc, dataset] = await Promise.all([
    fetchJson('data/keys.json'),
    fetchJson('data/annotations.json'),
  ]);
  if (!keysDoc || !Array.isArray(keysDoc.keys)) {
    throw new Error('data/keys.json 缺少 keys 数组');
  }
  if (!dataset || !Array.isArray(dataset.records)) {
    throw new Error('data/annotations.json 缺少 records 数组');
  }
  return { keysDoc, dataset };
}

/**
 * 用密钥清单中的“原始密钥字节”创建一次访问的 KeyStore。
 * 注意：这里只登记字节，importKey 延迟到首次解密对应版本时发生。
 */
export function createStoreFromKeys(keysDoc, subtle) {
  const store = new KeyStore(subtle ? { subtle } : {});
  for (const keyEntry of keysDoc.keys) {
    if (keyEntry.encoding !== 'hex') {
      throw new Error(`样例密钥仅支持 hex 编码，收到：${keyEntry.encoding}`);
    }
    store.configure(keyEntry.version, hexToBytes(keyEntry.rawKeyHex));
  }
  return store;
}

/** 版本号 -> 人类可读标签（来自合成密钥清单）。 */
export function versionLabelMap(keysDoc) {
  return Object.fromEntries(keysDoc.keys.map((keyEntry) => [String(keyEntry.version), keyEntry.label]));
}
