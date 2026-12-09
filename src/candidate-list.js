/**
 * src/candidate-list.js
 * 正确实现：以业务编号为 key 的候选词列表。
 *
 * 关键保证（对应题面验收点）：
 *  - 每个业务编号对应且仅对应一个持久行节点（Map<businessId, element>），
 *    列表轮换只移动既有节点，不重建行节点 => 节点身份延续；
 *  - sync(order, focusId) 用 planMinimalReorder 计算最小移动，
 *    每轮“一个候选移到队首”只产生一次 insertBefore 行节点插入；
 *  - 焦点只按业务编号设置（data-focused / aria-selected /
 *    aria-activedescendant），与节点当前位置无关；
 *  - 行内不使用 innerHTML 拼接数据，全部用 createElement + textContent，
 *    合成数据也不存在注入面。
 */

import { planMinimalReorder } from './reconcile.js';

let rowSequence = 0;

/** 创建一个候选行节点（仅在首次建立或出现新业务编号时调用）。 */
export function createRowElement(candidate, handlers = {}) {
  rowSequence += 1;
  const row = document.createElement('div');
  row.className = 'candidate-row';
  row.id = `candidate-row-${candidate.id}`;
  row.setAttribute('role', 'option');
  row.setAttribute('data-row', 'true');
  row.setAttribute('data-row-seq', String(rowSequence));
  row.dataset.bizId = candidate.id;
  row.dataset.bizNo = String(candidate.bizNo);
  row.dataset.focused = 'false';
  row.setAttribute('aria-selected', 'false');
  row.tabIndex = -1;

  const position = document.createElement('span');
  position.className = 'candidate-pos';
  position.setAttribute('aria-hidden', 'true');
  position.textContent = '·';

  const biz = document.createElement('span');
  biz.className = 'candidate-biz';
  biz.textContent = candidate.id;

  const label = document.createElement('span');
  label.className = 'candidate-label';
  label.textContent = candidate.label;

  const reading = document.createElement('span');
  reading.className = 'candidate-reading';
  reading.textContent = candidate.reading;

  row.append(position, biz, label, reading);

  // 鼠标按下时阻止默认行为，避免焦点从组合输入框转移到行节点
  // （IME 组合期间焦点必须留在输入框，候选焦点走 aria-activedescendant）。
  row.addEventListener('mousedown', (event) => {
    event.preventDefault();
  });
  row.addEventListener('click', () => {
    handlers.onSelect?.(candidate.id);
  });

  return row;
}

export class KeyedCandidateList {
  /**
   * @param {HTMLElement} listElement 列表容器（role=listbox）
   * @param {object} options
   * @param {HTMLInputElement} [options.inputEl] 组合输入框（用于 aria-activedescendant）
   * @param {Array} options.candidates 候选池
   * @param {import('./metrics.js').InsertionMeter} [options.meter]
   * @param {(bizId:string)=>void} [options.onSelect]
   */
  constructor(listElement, { inputEl = null, candidates = [], meter = null, onSelect = null } = {}) {
    this.list = listElement;
    this.input = inputEl;
    this.meter = meter;
    this.onSelect = onSelect;
    this.candidatesById = new Map(candidates.map((candidate) => [candidate.id, candidate]));
    /** @type {Map<string, HTMLElement>} 业务编号 -> 持久行节点 */
    this.rows = new Map();
    this.focusId = null;

    for (const candidate of candidates) {
      const row = createRowElement(candidate, {
        onSelect: (id) => this.onSelect?.(id),
      });
      this.meter?.noteRowCreated(row);
      this.rows.set(candidate.id, row);
      this.list.appendChild(row); // 首次建立：计数单独归入 init 阶段
    }
  }

  /** 当前 DOM 中从上到下的业务编号序列。 */
  currentOrderIds() {
    return Array.from(this.list.querySelectorAll(':scope > [data-row="true"]')).map(
      (element) => element.dataset.bizId,
    );
  }

  /** 按业务编号取持久行节点（身份核验用）。 */
  getRowElement(bizId) {
    return this.rows.get(bizId) ?? null;
  }

  getFocusId() {
    return this.focusId;
  }

  /**
   * 按最新业务顺序同步列表，并把焦点设置到 focusId（按业务编号）。
   * @returns {{moves:number, moveIds:string[]}}
   */
  sync(order, focusId) {
    const currentIds = this.currentOrderIds();
    const { moves } = planMinimalReorder(currentIds, order);

    for (const move of moves) {
      const node = this.rows.get(move.id);
      if (!node) {
        throw new Error(`KeyedCandidateList: 缺少业务编号 ${move.id} 的行节点`);
      }
      // move.index 是对账算法模拟出的目标位置；此刻 live DOM 与模拟序列一致，
      // 故 list.children[move.index] 就是要插到其前面的当前节点。
      const reference = this.list.children[move.index] ?? null;
      this.list.insertBefore(node, reference);
    }

    // 位置徽标 / data-position 只改属性与文本，不插入任何节点。
    order.forEach((id, index) => {
      const row = this.rows.get(id);
      if (!row) {
        throw new Error(`KeyedCandidateList: 顺序中出现未知业务编号 ${id}`);
      }
      row.dataset.position = String(index + 1);
      const positionBadge = row.querySelector('.candidate-pos');
      if (positionBadge) {
        positionBadge.textContent = String(index + 1);
      }
    });

    this.setFocus(focusId);
    return { moves: moves.length, moveIds: moves.map((move) => move.id) };
  }

  /** 仅更新焦点呈现，绝不重建行节点。 */
  setFocus(focusId) {
    if (focusId !== null && !this.rows.has(focusId)) {
      throw new Error(`KeyedCandidateList: 焦点业务编号不存在 ${focusId}`);
    }
    this.focusId = focusId;
    for (const [id, row] of this.rows) {
      const active = id === focusId;
      row.classList.toggle('is-focused', active);
      row.dataset.focused = active ? 'true' : 'false';
      row.setAttribute('aria-selected', active ? 'true' : 'false');
    }
    const focusedRow = focusId ? this.rows.get(focusId) : null;
    if (this.input) {
      if (focusedRow) {
        this.input.setAttribute('aria-activedescendant', focusedRow.id);
      } else {
        this.input.removeAttribute('aria-activedescendant');
      }
    }
  }
}
