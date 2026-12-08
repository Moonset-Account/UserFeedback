/*
 * 虚拟滚动层级浏览器组件（无依赖、无网络请求）。
 *
 * 渲染窗口：
 *  - ROW_HEIGHT = 40px，视口高度 = 9 行；
 *  - 上下各 OVERSCAN = 2 行缓冲，因此同时挂载的数据行最多 9 + 2 + 2 = 13 个；
 *  - 回收采用“先移除旧节点、再挂载新节点”，保证任何瞬时都不会超过 13。
 *
 * 行节点携带可被测试与人工核对的业务身份：
 *  - data-biz-id   全局唯一身份（gN / gN/iM）
 *  - data-biz-name 业务名称（跨组同名）
 *  - aria-selected 选中标记（仅当前选中行为 true）
 */
(function (global) {
  'use strict';

  const ROW_HEIGHT = 40;
  const VIEWPORT_ROWS = 9;
  const OVERSCAN = 2;
  const MAX_MOUNTED = VIEWPORT_ROWS + OVERSCAN * 2; // 13

  class VirtualTree {
    constructor(container, model, options) {
      this.container = container;
      this.model = model;
      this.options = options || {};
      this.rowHeight = ROW_HEIGHT;
      this.viewportRows = VIEWPORT_ROWS;
      this.overscan = OVERSCAN;
      this.maxMounted = MAX_MOUNTED;
      this.mounted = new Map(); // bizId -> 行元素
      this._onRender = this.options.onRender || null;

      this._buildDom();
      this._bindEvents();
      this.render();
    }

    _buildDom() {
      this.container.innerHTML = '';
      this.container.classList.add('vt-host');
      this.container.setAttribute('role', 'tree');
      this.container.tabIndex = 0;
      this.container.style.height = this.rowHeight * this.viewportRows + 'px';
      this.container.style.position = 'relative';
      this.container.style.overflowY = 'auto';

      this.spacer = document.createElement('div');
      this.spacer.className = 'vt-spacer';
      this.spacer.style.position = 'relative';
      this.spacer.style.width = '100%';
      this.container.appendChild(this.spacer);

      this.rowLayer = document.createElement('div');
      this.rowLayer.className = 'vt-row-layer';
      this.rowLayer.style.position = 'absolute';
      this.rowLayer.style.top = '0';
      this.rowLayer.style.left = '0';
      this.rowLayer.style.right = '0';
      this.spacer.appendChild(this.rowLayer);
    }

    _bindEvents() {
      const self = this;

      this._scrollHandler = function () {
        self.render();
      };
      this.container.addEventListener('scroll', this._scrollHandler, { passive: true });

      this._clickHandler = function (event) {
        const rowEl = event.target.closest('.vt-row');
        if (!rowEl) {
          return;
        }
        self.container.focus();
        self.model.select(rowEl.getAttribute('data-biz-id'));
        if (rowEl.classList.contains('vt-group') &&
            event.target.closest('.vt-caret')) {
          self.model.toggle(rowEl.getAttribute('data-biz-id'));
        }
        self.render();
      };
      this.container.addEventListener('click', this._clickHandler);

      this._keyHandler = function (event) {
        if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
          return;
        }
        let changed = true;
        const row = self.model.selectedRow;

        switch (event.key) {
          case 'ArrowDown':
            self.model.move(1);
            break;
          case 'ArrowUp':
            self.model.move(-1);
            break;
          case 'Home':
            self.model.home();
            break;
          case 'End':
            self.model.end();
            break;
          case 'ArrowRight':
            if (row && row.type === 'group') {
              self.model.expand(row.id);
            } else if (row && row.type === 'item') {
              // 条目层级已到底，保持身份不变
              changed = false;
            } else {
              changed = false;
            }
            break;
          case 'ArrowLeft':
            if (row && row.type === 'group') {
              self.model.collapse(row.id);
            } else if (row && row.type === 'item') {
              // 条目按左键回落到所属分组头，身份仍唯一，不跳同名项
              self.model.select(row.groupId);
            } else {
              changed = false;
            }
            break;
          default:
            changed = false;
        }

        if (changed) {
          event.preventDefault();
          self.render();
          self.scrollSelectionIntoView();
        }
      };
      this.container.addEventListener('keydown', this._keyHandler);
    }

    _computeWindow() {
      const rows = this.model.rows;
      const total = rows.length;
      const scrollTop = this.container.scrollTop;
      const viewportH = this.rowHeight * this.viewportRows;

      const firstVisible = Math.floor(scrollTop / this.rowHeight);
      const lastVisible = Math.ceil((scrollTop + viewportH) / this.rowHeight) - 1;

      const start = Math.max(0, firstVisible - this.overscan);
      const end = Math.min(total - 1, lastVisible + this.overscan);
      return { start: start, end: end, total: total };
    }

    /* 当前视口内真正可见（整行或部分行都算）的逻辑行，用于逐屏回放核对 */
    visibleLogicalRows() {
      const rows = this.model.rows;
      const scrollTop = this.container.scrollTop;
      const viewportH = this.rowHeight * this.viewportRows;
      const out = [];
      for (let i = 0; i < rows.length; i++) {
        const top = i * this.rowHeight;
        const bottom = top + this.rowHeight;
        if (bottom > scrollTop && top < scrollTop + viewportH) {
          out.push(rows[i]);
        }
      }
      return out;
    }

    _createRow(row) {
      const el = document.createElement('div');
      el.className = 'vt-row ' + (row.type === 'group' ? 'vt-group' : 'vt-item');
      el.setAttribute('role', 'treeitem');
      el.setAttribute('aria-level', String(row.depth + 1));
      el.setAttribute('data-biz-id', row.id);
      el.setAttribute('data-biz-name', row.name);
      el.style.position = 'absolute';
      el.style.top = row.logicalIndex * this.rowHeight + 'px';
      el.style.height = this.rowHeight + 'px';
      el.style.paddingLeft = (12 + row.depth * 28) + 'px';

      const caret = document.createElement('span');
      caret.className = 'vt-caret';
      if (row.type === 'group') {
        caret.textContent = this.model.isExpanded(row.id) ? '▼' : '▶';
      } else {
        caret.textContent = '·';
        caret.classList.add('vt-caret-dot');
      }
      el.appendChild(caret);

      const label = document.createElement('span');
      label.className = 'vt-label';
      label.textContent = row.name;
      el.appendChild(label);

      const idText = document.createElement('span');
      idText.className = 'vt-biz-id';
      idText.textContent = row.id;
      el.appendChild(idText);

      return el;
    }

    _syncRow(el, row) {
      // 虚拟回收后重新挂载：位置、展开符、选中标记全部按业务身份重算
      el.style.top = row.logicalIndex * this.rowHeight + 'px';
      const caret = el.querySelector('.vt-caret');
      if (row.type === 'group') {
        caret.textContent = this.model.isExpanded(row.id) ? '▼' : '▶';
      }
      const selected = this.model.selectedId === row.id;
      el.classList.toggle('vt-selected', selected);
      el.setAttribute('aria-selected', selected ? 'true' : 'false');
      el.setAttribute('aria-expanded',
        row.type === 'group' ? (this.model.isExpanded(row.id) ? 'true' : 'false') : 'false');
    }

    render() {
      const rows = this.model.rows;
      const win = this._computeWindow();
      const wantedIds = new Set();
      for (let i = win.start; i <= win.end; i++) {
        wantedIds.add(rows[i].id);
      }

      // 先删除不在窗口内的旧节点（先删后增，峰值不超限）
      Array.from(this.mounted.keys()).forEach(function (id) {
        if (!wantedIds.has(id)) {
          const el = this.mounted.get(id);
          el.parentNode.removeChild(el);
          this.mounted.delete(id);
        }
      }, this);

      // 再按逻辑顺序挂载/更新窗口内节点
      for (let i = win.start; i <= win.end; i++) {
        const row = rows[i];
        let el = this.mounted.get(row.id);
        if (!el) {
          el = this._createRow(row);
          this.mounted.set(row.id, el);
          this.rowLayer.appendChild(el);
        }
        this._syncRow(el, row);
      }

      // 保证节点 DOM 顺序与逻辑顺序一致（逐屏回放核对依赖稳定顺序）；
      // 仅在位置错位时才移动节点，避免无意义的 childList 变更记录。
      const layerChildren = this.rowLayer.children;
      for (let i = win.start; i <= win.end; i++) {
        const el = this.mounted.get(rows[i].id);
        const at = i - win.start;
        if (layerChildren[at] !== el) {
          this.rowLayer.insertBefore(el, layerChildren[at] || null);
        }
      }

      this.spacer.style.height = win.total * this.rowHeight + 'px';

      if (this._onRender) {
        this._onRender({ mounted: this.mounted.size, window: win });
      }
    }

    scrollToIndex(index) {
      const rows = this.model.rows;
      const maxScroll = Math.max(
        0,
        rows.length * this.rowHeight - this.rowHeight * this.viewportRows
      );
      const target = Math.min(maxScroll, Math.max(0, index * this.rowHeight));
      if (this.container.scrollTop !== target) {
        this.container.scrollTop = target;
      }
      this.render();
    }

    scrollSelectionIntoView() {
      const idx = this.model.indexOf(this.model.selectedId);
      if (idx === -1) {
        return;
      }
      const top = idx * this.rowHeight;
      const bottom = top + this.rowHeight;
      const viewTop = this.container.scrollTop;
      const viewBottom = viewTop + this.rowHeight * this.viewportRows;

      if (top < viewTop) {
        this.scrollToIndex(idx);
      } else if (bottom > viewBottom) {
        this.scrollToIndex(idx - this.viewportRows + 1);
      } else {
        this.render();
      }
    }

    get mountedCount() {
      return this.mounted.size;
    }
  }

  const api = {
    VirtualTree: VirtualTree,
    ROW_HEIGHT: ROW_HEIGHT,
    VIEWPORT_ROWS: VIEWPORT_ROWS,
    OVERSCAN: OVERSCAN,
    MAX_MOUNTED: MAX_MOUNTED
  };
  global.HierTree = Object.assign(global.HierTree || {}, api);
})(typeof window !== 'undefined' ? window : globalThis);
