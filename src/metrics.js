/**
 * src/metrics.js
 * 行节点插入计量器（仅浏览器环境使用）。
 *
 * 题面的关键性能口径：
 *  - “一次 32 轮回放里列表实际插入了 1024 个行节点” => 缺陷实现每轮整表重建
 *    32 行，32 * 32 = 1024；
 *  - 验收口径：“连续 32 轮或 45 轮……实际插入到列表的行节点数每轮最多一个，
 *    首次建立列表另计”。
 *
 * 本计量器同时提供三种互相印证的口径：
 *  1. API 口径：包装列表容器的 appendChild / insertBefore，同步按轮次桶计数
 *     （把“既有行节点被移动到新位置”的插入调用也计为一次行节点插入，
 *      这正是 move-to-front 每轮一次的来源）；
 *  2. 新建口径：行工厂每创建一个行元素调用 noteRowCreated，统计回放期间
 *     是否还在制造新节点（正确实现回放期间应为 0）；
 *  3. MutationObserver 口径：观测真实 DOM childList 变更中新增的行节点，
 *     用于复现/核对“实际插入的行节点数”。
 */

const ROW_SELECTOR = '[data-row="true"]';

export class InsertionMeter {
  /**
   * @param {HTMLElement} listElement 候选行列表容器
   */
  constructor(listElement) {
    if (!listElement || typeof MutationObserver === 'undefined') {
      throw new Error('InsertionMeter 需要浏览器 DOM 环境');
    }
    this.list = listElement;

    /** @type {'init'|'idle'|'replay'} 当前计量阶段 */
    this.phase = 'init';
    /** 1 基轮次号；0 表示不属于任何回放轮次（如重置） */
    this.round = 0;

    /** API 口径：apiByRound[r-1] = 第 r 轮插入行节点的调用次数 */
    this.apiByRound = [];
    this.apiLog = [];

    this.initApi = 0;
    this.replayApi = 0;
    this.idleApi = 0;
    this.totalApi = 0;

    /** 新建口径 */
    this.initCreated = 0;
    this.replayCreated = 0;
    this.totalCreated = 0;

    /** MutationObserver 口径（累计，包含首次建立） */
    this.moAddedTotal = 0;
    this.moAddedLog = [];

    this._observer = new MutationObserver((records) => this._handleMutations(records));
    this._observer.observe(this.list, { childList: true });

    this._wrapInsertionMethods();
  }

  setPhase(phase) {
    this.phase = phase;
  }

  /** 进入一次新的回放：清空逐轮桶与回放累计，保留“首次建立”的计数。 */
  beginReplay() {
    this.phase = 'replay';
    this.round = 0;
    this.apiByRound = [];
    this.replayApi = 0;
    this.replayCreated = 0;
  }

  /** 标记当前轮次（引擎在每轮应用前调用）。 */
  setRound(round) {
    this.round = round;
    if (this.phase === 'replay' && round >= 1) {
      this.apiByRound[round - 1] ??= 0;
    }
  }

  /** 行工厂每创建一个行节点时调用。 */
  noteRowCreated(element) {
    this.totalCreated += 1;
    if (this.phase === 'init') {
      this.initCreated += 1;
    } else if (this.phase === 'replay') {
      this.replayCreated += 1;
    }
  }

  /** 等待 MutationObserver 回调投递完毕，便于按轮做差值核对。 */
  async flush() {
    await new Promise((resolve) => setTimeout(resolve, 10));
  }

  disconnect() {
    this._observer.disconnect();
  }

  /** 当前列表中真实存在的行节点数。 */
  rowCount() {
    return this.list.querySelectorAll(`:scope > ${ROW_SELECTOR}`).length;
  }

  summary() {
    return {
      phase: this.phase,
      roundsRecorded: this.apiByRound.length,
      apiByRound: this.apiByRound.slice(),
      apiMaxPerRound: this.apiByRound.reduce((max, count) => Math.max(max, count), 0),
      initApiTotal: this.initApi,
      replayApiTotal: this.replayApi,
      idleApiTotal: this.idleApi,
      totalApi: this.totalApi,
      initCreated: this.initCreated,
      replayCreated: this.replayCreated,
      totalCreated: this.totalCreated,
      moAddedTotal: this.moAddedTotal,
      rowCount: this.rowCount(),
    };
  }

  _isRowNode(node) {
    return Boolean(
      node &&
        node.nodeType === Node.ELEMENT_NODE &&
        node.getAttribute &&
        node.getAttribute('data-row') === 'true',
    );
  }

  _wrapInsertionMethods() {
    const self = this;
    for (const methodName of ['appendChild', 'insertBefore']) {
      const original = this.list[methodName];
      this.list[methodName] = function wrappedInsertion(node, reference) {
        if (self._isRowNode(node)) {
          self._recordApiInsertion(methodName, node);
        }
        return original.call(this, node, reference);
      };
    }
  }

  _recordApiInsertion(methodName, node) {
    this.totalApi += 1;
    const bizId = node.getAttribute('data-biz-id');
    this.apiLog.push({
      phase: this.phase,
      round: this.round,
      method: methodName,
      bizId,
    });

    if (this.phase === 'init') {
      this.initApi += 1;
    } else if (this.phase === 'idle') {
      this.idleApi += 1;
    } else if (this.phase === 'replay') {
      this.replayApi += 1;
      if (this.round >= 1) {
        this.apiByRound[this.round - 1] = (this.apiByRound[this.round - 1] ?? 0) + 1;
      }
    }
  }

  _handleMutations(records) {
    for (const record of records) {
      for (const addedNode of record.addedNodes) {
        if (this._isRowNode(addedNode)) {
          this.moAddedTotal += 1;
          this.moAddedLog.push({
            bizId: addedNode.getAttribute('data-biz-id'),
            at: Date.now(),
          });
        }
      }
    }
  }
}
