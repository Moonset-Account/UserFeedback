/*
 * 层级浏览器数据模型（无 DOM 依赖，可在 Node 中直接 require）。
 *
 * 关键约定：
 *  - 条目名称只由“组内序号”决定，因此不同分组之间天然存在同名条目；
 *  - 业务身份是全局唯一 id（分组 gN / 条目 gN/iM），选中态只保存 id，
 *    绝不保存索引或名称，从数据结构上保证虚拟滚动回收/重挂后选中项
 *    不会串到其它分组里的同名条目。
 */
(function (global) {
  'use strict';

  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function buildData(groupCount, itemsPerGroup) {
    if (!Number.isInteger(groupCount) || groupCount <= 0) {
      throw new Error('groupCount 必须是正整数');
    }
    if (!Number.isInteger(itemsPerGroup) || itemsPerGroup <= 0) {
      throw new Error('itemsPerGroup 必须是正整数');
    }

    const groups = [];
    for (let g = 0; g < groupCount; g++) {
      const groupId = 'g' + g;
      const items = [];
      for (let i = 0; i < itemsPerGroup; i++) {
        items.push({
          id: groupId + '/i' + i,
          type: 'item',
          groupId: groupId,
          groupIndex: g,
          itemIndex: i,
          // 同名：名称只取决于组内序号，每个分组都有“条目 01..条目 NN”
          name: '条目 ' + pad2(i + 1)
        });
      }
      groups.push({
        id: groupId,
        type: 'group',
        index: g,
        name: '分组 ' + pad2(g + 1),
        items: items
      });
    }
    return { groupCount: groupCount, itemsPerGroup: itemsPerGroup, groups: groups };
  }

  class TreeModel {
    constructor(data) {
      this.data = data;
      this.expanded = Object.create(null);
      this.selectedId = null;
      this._rows = null;
      this._indexMap = Object.create(null);
    }

    _invalidate() {
      this._rows = null;
      this._indexMap = Object.create(null);
    }

    isExpanded(groupId) {
      return this.expanded[groupId] === true;
    }

    expand(groupId) {
      if (!this.expanded[groupId]) {
        this.expanded[groupId] = true;
        this._invalidate();
        return true;
      }
      return false;
    }

    collapse(groupId) {
      if (this.expanded[groupId]) {
        // 若选中项正在被折叠的分组内，选中身份回落到该分组头，身份仍然唯一
        if (this.selectedId === groupId ||
            (typeof this.selectedId === 'string' && this.selectedId.indexOf(groupId + '/') === 0)) {
          this.selectedId = groupId;
        }
        delete this.expanded[groupId];
        this._invalidate();
        return true;
      }
      return false;
    }

    toggle(groupId) {
      return this.isExpanded(groupId) ? !this.collapse(groupId) : this.expand(groupId);
    }

    collapseAll() {
      this.expanded = Object.create(null);
      // 选中项若为条目，回落到其分组头
      if (this.selectedId && this.selectedId.indexOf('/i') !== -1) {
        this.selectedId = this.selectedId.split('/')[0];
      }
      this._invalidate();
    }

    /* 当前展开状态下的逻辑行序列（分组头 + 可见条目），带缓存 */
    get rows() {
      if (this._rows) {
        return this._rows;
      }
      const rows = [];
      this.data.groups.forEach(function (group) {
        rows.push({
          id: group.id,
          type: 'group',
          depth: 0,
          name: group.name,
          groupId: group.id,
          groupIndex: group.index,
          itemIndex: -1
        });
        if (this.expanded[group.id]) {
          group.items.forEach(function (item) {
            rows.push({
              id: item.id,
              type: 'item',
              depth: 1,
              name: item.name,
              groupId: group.id,
              groupIndex: item.groupIndex,
              itemIndex: item.itemIndex
            });
          });
        }
      }, this);

      rows.forEach(function (row, index) {
        row.logicalIndex = index;
        this._indexMap[row.id] = index;
      }, this);

      this._rows = rows;
      return rows;
    }

    rowById(id) {
      const rows = this.rows;
      const idx = this._indexMap[id];
      return idx === undefined ? null : rows[idx];
    }

    indexOf(id) {
      this.rows; // 确保索引已构建
      const idx = this._indexMap[id];
      return idx === undefined ? -1 : idx;
    }

    select(id) {
      if (this.indexOf(id) !== -1) {
        this.selectedId = id;
        return true;
      }
      return false;
    }

    move(delta) {
      const rows = this.rows;
      if (rows.length === 0) {
        return false;
      }
      let idx = this.indexOf(this.selectedId);
      if (idx === -1) {
        idx = delta > 0 ? -1 : rows.length;
      }
      const next = Math.min(rows.length - 1, Math.max(0, idx + delta));
      this.selectedId = rows[next].id;
      return next !== idx;
    }

    home() {
      const rows = this.rows;
      if (rows.length) {
        this.selectedId = rows[0].id;
      }
    }

    end() {
      const rows = this.rows;
      if (rows.length) {
        this.selectedId = rows[rows.length - 1].id;
      }
    }

    get selectedRow() {
      return this.selectedId === null ? null : this.rowById(this.selectedId);
    }
  }

  const api = { buildData: buildData, TreeModel: TreeModel };
  global.HierTree = Object.assign(global.HierTree || {}, api);
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
