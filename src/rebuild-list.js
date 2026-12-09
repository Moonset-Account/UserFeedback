/**
 * src/rebuild-list.js
 * 缺陷复现实现（仅用于对照与测试，不是推荐实现）：
 * 每轮顺序轮换后清空容器并按新顺序“整表重建”全部行节点，
 * 不按业务编号复用节点。
 *
 * 这正是题面描述的现象来源：32 个候选 × 32 轮 = 1024 个行节点被实际插入；
 * 同时所有行节点身份每轮全部更换，依赖节点身份的焦点/选区延续无法保证。
 *
 * 它与 KeyedCandidateList 实现同一组接口，便于同一份回放脚本与测试对照。
 */

import { createRowElement } from './candidate-list.js';

export class RebuildCandidateList {
  constructor(listElement, { inputEl = null, candidates = [], meter = null, onSelect = null } = {}) {
    this.list = listElement;
    this.input = inputEl;
    this.meter = meter;
    this.onSelect = onSelect;
    this.candidatesById = new Map(candidates.map((candidate) => [candidate.id, candidate]));
    /** 最近一次渲染使用的节点映射（重建后全部是新节点） */
    this.rows = new Map();
    this.focusId = null;

    this._renderAll(candidates.map((candidate) => candidate.id), null);
  }

  currentOrderIds() {
    return Array.from(this.list.querySelectorAll(':scope > [data-row="true"]')).map(
      (element) => element.dataset.bizId,
    );
  }

  /** 注意：缺陷实现中该映射在每次 sync 后被全新节点替换。 */
  getRowElement(bizId) {
    return this.rows.get(bizId) ?? null;
  }

  getFocusId() {
    return this.focusId;
  }

  /** 每轮整表重建：插入的行节点数 = 候选总数（32），32 轮即 1024。 */
  sync(order, focusId) {
    this._renderAll(order, focusId);
    return { moves: order.length, moveIds: order.slice(), rebuilt: true };
  }

  setFocus(focusId) {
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

  _renderAll(order, focusId) {
    // 清空旧行（真实缺陷写法的等价最小实现：replaceChildren / innerHTML=''）。
    this.list.replaceChildren();
    this.rows = new Map();

    order.forEach((id, index) => {
      const candidate = this.candidatesById.get(id);
      if (!candidate) {
        throw new Error(`RebuildCandidateList: 未知业务编号 ${id}`);
      }
      const row = createRowElement(candidate, {
        onSelect: (selectedId) => this.onSelect?.(selectedId),
      });
      row.dataset.position = String(index + 1);
      const positionBadge = row.querySelector('.candidate-pos');
      if (positionBadge) {
        positionBadge.textContent = String(index + 1);
      }
      this.meter?.noteRowCreated(row);
      this.rows.set(id, row);
      this.list.appendChild(row);
    });

    this.setFocus(focusId);
  }
}
