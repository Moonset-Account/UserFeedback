// 同构 i18n 运行时：浏览器页面与 Node 真实 HTTP 测试共用。
// 不依赖 DOM：输入是包清单 + fetch 实现，输出是解析结果与请求/字节台账。

import { PACKAGE_SPECS, BUDGET_MAX_BYTES, getPackageSpec } from './i18n-package-manifest.mjs';

export { BUDGET_MAX_BYTES, getPackageSpec };

const specById = new Map(PACKAGE_SPECS.map((spec) => [spec.id, spec]));

function nowMs() {
  return globalThis.performance && typeof globalThis.performance.now === 'function'
    ? globalThis.performance.now()
    : Date.now();
}

function byteLength(text) {
  return new TextEncoder().encode(text).length;
}

// 冷页面依次走过的展厅 -> 去重后的加载计划。
// 共享包（common / supplement）在计划中只出现一次；未开放的德语展不进入计划。
export function coldWalkSpecs(openedHalls = ['h1', 'h2']) {
  const ordered = [
    specById.get('fr-CA.common'),
    specById.get('fr-CA.supplement')
  ];
  for (const hall of openedHalls) {
    if (hall === 'h1') ordered.push(specById.get('fr-CA.hall1.main'));
    else if (hall === 'h2') ordered.push(specById.get('fr-CA.hall2.main'));
    else if (hall === 'de') ordered.push(specById.get('de.main'));
  }
  return dedupeSpecs(ordered);
}

export function dedupeSpecs(specs) {
  const seen = new Set();
  const out = [];
  for (const spec of specs) {
    if (!spec || seen.has(spec.id)) continue;
    seen.add(spec.id);
    out.push(spec);
  }
  return out;
}

export function sumSpecBytes(specs) {
  return specs.reduce((total, spec) => total + spec.targetBytes, 0);
}

// 预算判定：题面要求“最多 2176 字节”，2176 本身必须判为合格（边界相等）。
export function evaluateBudget(totalBytes, maxBytes = BUDGET_MAX_BYTES) {
  const total = Number(totalBytes) || 0;
  const remaining = maxBytes - total;
  return {
    maxBytes,
    totalBytes: total,
    remaining,
    ok: total <= maxBytes,
    utilization: maxBytes > 0 ? total / maxBytes : 0,
    summary: `${total} / ${maxBytes} B（剩余 ${remaining} B）`
  };
}

// 某个展厅、某种语言的分层解析链（优先级从高到低）。
export function buildHallChain(hall, lang = 'fr-CA') {
  if (lang === 'fr-CA') {
    const mainId = hall === 'h1'
      ? 'fr-CA.hall1.main'
      : hall === 'h2'
        ? 'fr-CA.hall2.main'
        : null;
    const chain = [];
    if (mainId) chain.push(specById.get(mainId));
    chain.push(specById.get('fr-CA.supplement'));
    chain.push(specById.get('fr-CA.common'));
    return chain.filter(Boolean);
  }
  if (lang === 'de') return [specById.get('de.main')].filter(Boolean);
  return [];
}

// 旧“资源瀑布”策略的纯建模（不发任何请求）：
// 每切到一个展厅就把 通用包+补充包+该厅主包 整套重拉一遍（无去重），
// 首屏还附带“整套语言脚本”，包括从未打开的德语包。用于与正确策略做字节对比。
export function naiveWaterfallPlan(openedHalls = ['h1', 'h2'], { eagerExtraIds = ['de.main'] } = {}) {
  const plan = [];
  for (const hall of openedHalls) {
    plan.push(specById.get('fr-CA.common'));
    plan.push(specById.get('fr-CA.supplement'));
    plan.push(hall === 'h1'
      ? specById.get('fr-CA.hall1.main')
      : hall === 'h2'
        ? specById.get('fr-CA.hall2.main')
        : specById.get('de.main'));
  }
  for (const id of eagerExtraIds) plan.push(specById.get(id));
  return plan.filter(Boolean);
}

// 求值 fetched 的语言脚本正文。脚本只做一件事：调用注入的 registerI18nPackage(pkg)。
// 所有包均为工作区内的合成文件，且只通过 localhost 提供。
export function parsePackageScript(text) {
  let registered = null;
  const register = (pkg) => { registered = pkg; };
  const factory = new Function('registerI18nPackage', '"use strict";\n' + text);
  factory(register);
  if (!registered || typeof registered !== 'object' || typeof registered.id !== 'string') {
    throw new Error('i18n package script 未注册有效的包对象');
  }
  if (!registered.messages || typeof registered.messages !== 'object') {
    throw new Error(`i18n package ${registered.id} 缺少 messages`);
  }
  return registered;
}

export class I18nRuntime {
  /**
   * @param {object} options
   * @param {string} [options.baseUrl] 解析包相对路径的基准 URL（浏览器默认用模块自身 URL）
   * @param {Function} [options.fetchImpl] 可注入的 fetch（测试/离线桩）
   * @param {(entry: object) => void} [options.onLog] 每个包完成实际装载后的台账回调
   */
  constructor(options = {}) {
    this.baseUrl = options.baseUrl ?? import.meta.url;
    this.fetchImpl = options.fetchImpl ?? (globalThis.fetch ? globalThis.fetch.bind(globalThis) : null);
    this.onLog = typeof options.onLog === 'function' ? options.onLog : null;
    this.pending = new Map(); // packageId -> Promise<Record>（在途去重）
    this.packages = new Map(); // packageId -> 已注册包记录
    this.requestLog = []; // 实际完成的包装载台账
    this.totalBodyBytes = 0; // 已装载语言脚本正文合计（按响应正文 UTF-8 字节计）
  }

  load(spec) {
    const cached = this.pending.get(spec.id);
    if (cached) return cached;
    const task = this.#load(spec);
    this.pending.set(spec.id, task);
    // 失败后允许重试：从在途表移除（成功后保留 fulfilled promise 作为缓存）。
    task.catch(() => {
      if (this.pending.get(spec.id) === task) this.pending.delete(spec.id);
    });
    return task;
  }

  async #load(spec) {
    if (!this.fetchImpl) throw new Error('当前环境没有可用的 fetch 实现');
    const url = new URL(spec.file, this.baseUrl).toString();
    const started = nowMs();
    let response;
    try {
      response = await this.fetchImpl(url, { headers: { Accept: 'text/javascript,application/javascript,*/*' } });
    } catch (error) {
      const entry = this.#entry(spec, url, 0, nowMs() - started, false, `network: ${error?.message ?? error}`);
      this.requestLog.push(entry);
      this.#emit(entry);
      throw error;
    }
    if (!response.ok) {
      const entry = this.#entry(spec, url, response.status ?? 0, nowMs() - started, false, `HTTP ${response.status}`);
      this.requestLog.push(entry);
      this.#emit(entry);
      throw new Error(`[i18n] ${spec.id} 装载失败：HTTP ${response.status} ${url}`);
    }
    const text = await response.text();
    const bodyBytes = byteLength(text);
    const pkg = parsePackageScript(text);
    if (pkg.id !== spec.id) {
      throw new Error(`[i18n] 包 id 不一致：文件注册为 ${pkg.id}，清单要求 ${spec.id}`);
    }
    const record = { ...pkg, spec, bodyBytes, status: response.status ?? 200 };
    this.packages.set(spec.id, record);
    this.totalBodyBytes += bodyBytes;
    const entry = this.#entry(spec, url, response.status ?? 200, nowMs() - started, true, null, bodyBytes);
    this.requestLog.push(entry);
    this.#emit(entry);
    return record;
  }

  #entry(spec, url, status, ms, ok, error, bodyBytes = 0) {
    return {
      id: spec.id,
      lang: spec.lang,
      layer: spec.layer,
      hall: spec.hall ?? null,
      file: spec.file,
      url,
      status,
      ms: Math.round(ms * 100) / 100,
      ok,
      error,
      bodyBytes
    };
  }

  #emit(entry) {
    if (this.onLog) {
      try { this.onLog(entry); } catch { /* 台账回调异常不得影响解析 */ }
    }
  }

  // 确保某展厅解析链上的包都已装载（共享包由 load 的 promise 缓存保证只拉一次）。
  async ensureHall(hall, lang = 'fr-CA') {
    const chain = buildHallChain(hall, lang);
    await Promise.all(chain.map((spec) => this.load(spec)));
    return chain;
  }

  // 同步分层查找：只读取已装载记录，绝不依赖“当前全局展厅”，
  // 因此交错出现的展签各自解析到自己厅的译文，切换厅不会串文。
  lookup({ hall, key, lang = 'fr-CA' }) {
    const chain = buildHallChain(hall, lang);
    for (const spec of chain) {
      const record = this.packages.get(spec.id);
      if (record && record.messages && Object.prototype.hasOwnProperty.call(record.messages, key)) {
        return {
          hall,
          key,
          lang,
          text: record.messages[key],
          sourcePackageId: spec.id,
          sourceLayer: spec.layer,
          missing: false
        };
      }
    }
    // 边界：未知 key 回退为 key 本身（i18n 常见约定），并标记 missing。
    return { hall, key, lang, text: key, sourcePackageId: null, sourceLayer: null, missing: true };
  }

  // 展签入口：先确保本厅链路装载，再按厅域分层解析。
  async resolve(label, lang) {
    const useLang = lang ?? label.lang ?? 'fr-CA';
    await this.ensureHall(label.hall, useLang);
    const hit = this.lookup({ hall: label.hall, key: label.key, lang: useLang });
    return { ...hit, labelId: label.id ?? null };
  }

  // 一次性解析整批交错展签（并发触发，验证在途去重与顺序无关性）。
  async resolveAll(labels, lang) {
    return Promise.all(labels.map((label) => this.resolve(label, lang)));
  }
}
