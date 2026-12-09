// 原稿正文的懒加载存储 + 读取台账 + 字节预算。
//
// 数据最小化要求（随题合成样例）：
//   1. 只涉及包装段（无原稿区间）的工单，不得读取任何原稿正文 —— 该路径
//      根本不会调用 SourceStore；
//   2. “夹着包装段但实际只涉及甲”的诊断批次，内部详情最多读取 128 字节
//      （甲单元恰好 128 字节），乙单元不得被读取；
//   3. 每次真实读取都记入 ReadLedger，测试与页面据此核验。

export class ReadLedger {
  constructor() {
    /** @type {Array<{source:string, bytes:number, reason:string, at:number}>} */
    this.entries = [];
    this._bytesBySource = new Map();
    this._callsBySource = new Map();
  }

  /**
   * @param {string} source 原稿路径（如 jia.js）
   * @param {number} bytes 本次实际读取的字节数
   * @param {string} [reason]
   */
  record(source, bytes, reason = 'unit-body') {
    if (!Number.isInteger(bytes) || bytes < 0) {
      throw new RangeError(`读取字节数必须是非负整数，收到 ${bytes}`);
    }
    this.entries.push({ source, bytes, reason, at: this.entries.length });
    this._bytesBySource.set(source, (this._bytesBySource.get(source) ?? 0) + bytes);
    this._callsBySource.set(source, (this._callsBySource.get(source) ?? 0) + 1);
  }

  get totalBytes() {
    return this.entries.reduce((sum, entry) => sum + entry.bytes, 0);
  }

  bytesFor(source) {
    return this._bytesBySource.get(source) ?? 0;
  }

  readCallsFor(source) {
    return this._callsBySource.get(source) ?? 0;
  }

  wasRead(source) {
    return this._callsBySource.has(source);
  }

  sourcesRead() {
    return [...this._callsBySource.keys()];
  }

  summary() {
    return {
      totalBytes: this.totalBytes,
      sourcesRead: this.sourcesRead(),
      bySource: Object.fromEntries(this._bytesBySource),
      callsBySource: Object.fromEntries(this._callsBySource),
      entries: this.entries.map(({ source, bytes, reason }) => ({ source, bytes, reason })),
    };
  }
}

export class SourceBudgetExceededError extends Error {
  constructor(message, { usedBytes, budgetBytes }) {
    super(message);
    this.name = 'SourceBudgetExceededError';
    this.usedBytes = usedBytes;
    this.budgetBytes = budgetBytes;
  }
}

/**
 * @typedef {Object} LoadedUnit
 * @property {string} source
 * @property {string} text
 * @property {number} bytes
 */

export class SourceStore {
  /**
   * @param {Object} options
   * @param {(source:string)=>Promise<string|Uint8Array>} options.load 按 sources 数组
   *        中的相对路径加载原稿正文（Node 用 fs，浏览器用 fetch）。
   * @param {ReadLedger} [options.ledger]
   */
  constructor({ load, ledger }) {
    if (typeof load !== 'function') {
      throw new TypeError('SourceStore 需要 load(source) 加载函数');
    }
    this.load = load;
    this.ledger = ledger ?? new ReadLedger();
    /** @type {Map<string, LoadedUnit>} */
    this.cache = new Map();
  }

  /**
   * 读取（并缓存）一个原稿单元的完整正文。重复调用命中缓存，不重复记账。
   * @param {string} source
   * @returns {Promise<LoadedUnit>}
   */
  async readUnit(source) {
    const cached = this.cache.get(source);
    if (cached) return cached;

    const loaded = await this.load(source);
    const text = typeof loaded === 'string' ? loaded : new TextDecoder().decode(loaded);
    const bytes = new TextEncoder().encode(text).byteLength;

    this.ledger.record(source, bytes, 'unit-body');
    const unit = { source, text, bytes };
    this.cache.set(source, unit);
    return unit;
  }

  /**
   * 读取某单元的指定行（1 基）。会先懒加载整个单元（合成单元仅 128 字节）。
   * @param {string} source
   * @param {number} lineNo 1 基行号
   */
  async readLine(source, lineNo) {
    const unit = await this.readUnit(source);
    const lines = unit.text.split('\n');
    // 文件以换行结尾时最后一个元素为空串；行号仍按物理行计。
    const index = lineNo - 1;
    if (index < 0 || index >= lines.length) {
      throw new RangeError(`${source}: 行号 ${lineNo} 越界（共 ${lines.length} 行）`);
    }
    return { ...unit, lineText: lines[index], lineNo };
  }
}

/**
 * 按一批归因结果收集内部详情（原稿行摘录）。
 * 只读取 status==='original' 的帧所引用的 source；no-original 帧绝不触发读取。
 *
 * @param {Array<{status:string, source?:string|null, sourceLine?:number|null}>} resolutions
 * @param {Object} options
 * @param {SourceStore} options.store
 * @param {number} [options.budgetBytes] 若账本总字节超过预算则抛错（防御性）
 * @returns {Promise<Record<string, {unit:LoadedUnit, lines:Map<number,string>}>>}
 */
export async function collectInternalDetails(resolutions, { store, budgetBytes }) {
  const neededSources = [
    ...new Set(
      resolutions
        .filter((r) => r.status === 'original' && typeof r.source === 'string')
        .map((r) => r.source),
    ),
  ];

  /** @type {Record<string, {unit: import('./source-store.js').LoadedUnit, lines: Map<number,string>}>} */
  const details = {};

  for (const source of neededSources) {
    const unit = await store.readUnit(source);
    const lineNos = new Set(
      resolutions
        .filter((r) => r.status === 'original' && r.source === source && r.sourceLine)
        .map((r) => r.sourceLine),
    );
    const lines = new Map();
    for (const lineNo of lineNos) {
      const result = await store.readLine(source, lineNo);
      lines.set(lineNo, result.lineText);
    }
    details[source] = { unit, lines };
  }

  if (budgetBytes !== undefined && store.ledger.totalBytes > budgetBytes) {
    throw new SourceBudgetExceededError(
      `内部详情读取 ${store.ledger.totalBytes} 字节超过预算 ${budgetBytes} 字节`,
      { usedBytes: store.ledger.totalBytes, budgetBytes },
    );
  }

  return details;
}

/** 断言账本满足最小化约束，返回检查结果（不抛错版本，便于 UI 展示）。 */
export function evaluateLedgerConstraints(ledger, constraints) {
  const checks = [];
  const add = (id, ok, detail) => checks.push({ id, ok: !!ok, detail });

  if (constraints.maxTotalBytes !== undefined) {
    add(
      'max-total-bytes',
      ledger.totalBytes <= constraints.maxTotalBytes,
      `读取 ${ledger.totalBytes}B / 上限 ${constraints.maxTotalBytes}B`,
    );
  }
  for (const source of constraints.mustNotRead ?? []) {
    add(`must-not-read:${source}`, !ledger.wasRead(source), `${source} 读取 ${ledger.bytesFor(source)}B`);
  }
  for (const source of constraints.mustRead ?? []) {
    add(`must-read:${source}`, ledger.wasRead(source), `${source} 读取 ${ledger.bytesFor(source)}B`);
  }
  if (constraints.expectSources) {
    add(
      'exact-source-set',
      JSON.stringify([...ledger.sourcesRead()].sort()) ===
        JSON.stringify([...constraints.expectSources].sort()),
      `实际读取来源：${ledger.sourcesRead().join(', ') || '无'}`,
    );
  }
  return { ok: checks.every((c) => c.ok), checks, summary: ledger.summary() };
}
