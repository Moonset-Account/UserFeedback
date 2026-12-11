/**
 * materials.js —— 私有符号资料目录与 HTTP 加载器。
 *
 * 私有资料只被“内部诊断台 / 回放核验”加载；普通读者页（reader.html + assets/reader.js）
 * 的模块图不 import 本文件，也不出现 /private/ 请求。
 *
 * 两份资料均为随题合成的 4096 字节（4 KiB）文件：
 *   private/old-main.sym  旧版（发布号 PUB-20260115，包 main）
 *   private/new-main.sym  新版（发布号 PUB-20261120，包 main）
 */

import { parseSymbolText } from './replay.js';

export const MATERIAL_CATALOG = {
  old: {
    key: 'old',
    releaseNo: 'PUB-20260115',
    packageName: 'main',
    url: '/private/old-main.sym',
    expectedBytes: 4096,
    title: '旧版私有符号资料（4 KiB）',
  },
  new: {
    key: 'new',
    releaseNo: 'PUB-20261120',
    packageName: 'main',
    url: '/private/new-main.sym',
    expectedBytes: 4096,
    title: '新版私有符号资料（4 KiB）',
  },
};

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * 通过 HTTP 读取一份私有资料，按真实响应体字节计数并解析符号表。
 * options: { baseUrl, delayMs, fetchImpl }
 * delayMs 用于在本地复现“旧资料延迟返回 / 到达顺序不固定”。
 */
export async function httpLoadMaterial(key, options = {}) {
  const meta = MATERIAL_CATALOG[key];
  if (!meta) throw new Error(`未知版本的符号资料：${String(key)}`);
  if (options.delayMs && options.delayMs > 0) {
    await sleep(options.delayMs);
  }
  const baseUrl = options.baseUrl ?? '';
  const fetchImpl = options.fetchImpl ?? globalThis.fetch;
  if (typeof fetchImpl !== 'function') {
    throw new Error('当前运行环境没有全局 fetch');
  }
  const res = await fetchImpl(baseUrl + meta.url, { cache: 'no-store' });
  if (!res.ok) {
    throw new Error(`私有资料请求失败 ${meta.url}：HTTP ${res.status}`);
  }
  const bytes = new Uint8Array(await res.arrayBuffer());
  const text = new TextDecoder('utf-8').decode(bytes);
  return {
    key,
    url: meta.url,
    bytes: bytes.byteLength,
    expectedBytes: meta.expectedBytes,
    sizeOk: bytes.byteLength === meta.expectedBytes,
    text,
    symbols: parseSymbolText(text),
  };
}

/** 构造一个带版本间延迟的 loader，供 createMaterialStore 使用。 */
export function makeDelayedHttpLoader(delaysByKey = {}, options = {}) {
  return (key) => httpLoadMaterial(key, { ...options, delayMs: delaysByKey[key] ?? 0 });
}
