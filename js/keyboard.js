/*
 * 成排折叠键盘组 —— 纯前端引擎与视图，无任何外部依赖。
 *
 * 状态建模：
 *   1. 组状态：任一时刻只有活动组可交互。视图层用 <fieldset disabled>
 *      表达非活动组，浏览器会原生禁用其内部所有控件（legend 内除外）。
 *   2. 键锁定：键自身的 locked 状态映射到 button.disabled。
 *      因此浏览器“有效禁用状态”恒等于：组非活动 或 键自身锁定，
 *      可直接用 element.matches(':disabled') 核验。
 *   3. 变更预算：
 *      - 整组交接只翻转旧组、新组两个 fieldset 的 disabled 属性（最多 2 次）；
 *      - 单键锁定/解锁只翻转该按钮自身的 disabled 属性（1 次），
 *        即便该组处于后台（fieldset 已禁用）也允许，下次展开即呈现新状态。
 *
 * 键编号从 0 开始，故“编号 1”即组内第二键。
 */
(function (global) {
  'use strict';

  function assert(condition, message) {
    if (!condition) {
      throw new Error(message);
    }
  }

  function cloneKey(rawKey, index) {
    const key = rawKey && typeof rawKey === 'object' ? rawKey : {};
    return {
      label: key.label != null ? String(key.label) : String(index),
      locked: Boolean(key.locked)
    };
  }

  /**
   * 纯状态引擎：不接触 DOM，只保存组/键状态并派发变更事件。
   * 事件：{ type:'switch', from, to }
   *       { type:'lock', groupId, index, locked }
   */
  class KeyboardEngine {
    constructor(config) {
      assert(config && typeof config === 'object', 'config 必须是对象');
      assert(Array.isArray(config.groups) && config.groups.length > 0, '至少需要一个组');

      const seenIds = new Set();
      this._groups = config.groups.map(function (rawGroup) {
        assert(rawGroup && typeof rawGroup === 'object', '组配置必须是对象');
        const id = String(rawGroup.id);
        assert(id.length > 0, '组 id 不能为空');
        assert(!seenIds.has(id), '组 id 必须唯一: ' + id);
        seenIds.add(id);
        assert(Array.isArray(rawGroup.keys) && rawGroup.keys.length > 0, '组 ' + id + ' 至少需要一个键');
        return {
          id: id,
          label: rawGroup.label != null ? String(rawGroup.label) : ('组 ' + id),
          keys: rawGroup.keys.map(cloneKey)
        };
      });

      const activeId = config.activeGroupId != null ? String(config.activeGroupId) : this._groups[0].id;
      assert(seenIds.has(activeId), '活动组 id 不存在: ' + activeId);

      this._activeId = activeId;
      this._listeners = [];
    }

    /* ---------- 只读查询 ---------- */

    getGroupIds() {
      return this._groups.map(function (g) { return g.id; });
    }

    getActiveGroupId() {
      return this._activeId;
    }

    getGroupLabel(groupId) {
      return this._group(groupId).label;
    }

    getKeyCount(groupId) {
      return this._group(groupId).keys.length;
    }

    getKeyLabel(groupId, index) {
      return this._key(groupId, index).label;
    }

    isGroupActive(groupId) {
      this._requireGroup(groupId);
      return this._activeId === String(groupId);
    }

    isLocked(groupId, index) {
      return this._key(groupId, index).locked;
    }

    /** 引擎语义上的“有效可用”：组活动 且 键未锁定。 */
    isKeyEnabled(groupId, index) {
      return this.isGroupActive(groupId) && !this.isLocked(groupId, index);
    }

    /* ---------- 状态变更（事务） ---------- */

    /** 整组交接：同组重复切换是无操作。成功交接固定对应 2 处 disabled 变更。 */
    switchGroup(groupId) {
      const id = String(groupId);
      this._requireGroup(id);
      if (id === this._activeId) {
        return { changed: false, mutations: 0 };
      }
      const from = this._activeId;
      this._activeId = id;
      this._emit({ type: 'switch', from: from, to: id });
      return { changed: true, mutations: 2 };
    }

    /** 单键锁定/解锁，允许作用于后台组。状态真的变化时固定对应 1 处 disabled 变更。 */
    setKeyLocked(groupId, index, locked) {
      const id = String(groupId);
      const key = this._key(id, index);
      const next = Boolean(locked);
      if (key.locked === next) {
        return { changed: false, mutations: 0 };
      }
      key.locked = next;
      this._emit({ type: 'lock', groupId: id, index: index, locked: next });
      return { changed: true, mutations: 1 };
    }

    unlockKey(groupId, index) {
      return this.setKeyLocked(groupId, index, false);
    }

    lockKey(groupId, index) {
      return this.setKeyLocked(groupId, index, true);
    }

    /* ---------- 订阅 ---------- */

    subscribe(listener) {
      assert(typeof listener === 'function', 'listener 必须是函数');
      this._listeners.push(listener);
      const self = this;
      return function unsubscribe() {
        const at = self._listeners.indexOf(listener);
        if (at >= 0) {
          self._listeners.splice(at, 1);
        }
      };
    }

    /* ---------- 内部工具 ---------- */

    _group(groupId) {
      const id = String(groupId);
      const found = this._groups.find(function (g) { return g.id === id; });
      assert(found, '组 id 不存在: ' + id);
      return found;
    }

    _key(groupId, index) {
      const group = this._group(groupId);
      assert(Number.isInteger(index) && index >= 0 && index < group.keys.length,
        '键编号越界: 组 ' + group.id + ' 编号 ' + index);
      return group.keys[index];
    }

    _requireGroup(groupId) {
      this._group(groupId);
    }

    _emit(event) {
      this._listeners.forEach(function (listener) {
        try {
          listener(event);
        } catch (err) {
          console.error('KeyboardEngine 监听器异常：', err);
        }
      });
    }

    /* ---------- 合成配置工厂 ---------- */

    /** 题面样例：两组各 17 键，每组编号 1（即第二键）初始锁定，第一组活动。 */
    static createSampleConfig() {
      function seventeenKeys() {
        return Array.from({ length: 17 }, function (_, index) {
          return { locked: index === 1 };
        });
      }
      return {
        activeGroupId: 'A',
        groups: [
          { id: 'A', label: '第一组', keys: seventeenKeys() },
          { id: 'B', label: '第二组', keys: seventeenKeys() }
        ]
      };
    }

    /** 边界/压力配置：每组 keyCount 个键，lockedIndexes 中的编号初始锁定。 */
    static createUniformConfig(groupCount, keyCount, lockedIndexes) {
      const locked = new Set(lockedIndexes || []);
      const groups = [];
      for (let g = 0; g < groupCount; g++) {
        const id = String.fromCharCode(65 + g); // A, B, C ...
        groups.push({
          id: id,
          label: '组 ' + id,
          keys: Array.from({ length: keyCount }, function (_, index) {
            return { locked: locked.has(index) };
          })
        });
      }
      return { activeGroupId: groups[0].id, groups: groups };
    }
  }

  /**
   * 视图：把引擎状态渲染成折叠键盘组，并保证 disabled 属性变更预算。
   * 通过 MutationObserver 实测 disabled 属性变更次数（初始渲染不计入事务）。
   */
  class KeyboardView {
    constructor(engine, rootElement) {
      assert(engine instanceof KeyboardEngine, 'engine 必须是 KeyboardEngine');
      assert(rootElement instanceof Element, 'rootElement 必须是 DOM 元素');
      this.engine = engine;
      this.root = rootElement;
      this._mutationCount = 0;
      this._fieldsets = new Map();
      this._sections = new Map();
      this._tabs = new Map();
      this._buttons = new Map();
      this._statusTable = null;
      this._observer = null;

      this.render();
      engine.subscribe(this._onEngineEvent.bind(this));
    }

    render() {
      this.root.innerHTML = '';
      this._fieldsets.clear();
      this._sections.clear();
      this._tabs.clear();
      this._buttons.clear();

      const activeId = this.engine.getActiveGroupId();
      this.engine.getGroupIds().forEach((groupId) => {
        const isActive = groupId === activeId;

        const section = document.createElement('section');
        section.className = 'group-view' + (isActive ? ' is-active' : '');
        section.dataset.groupId = groupId;

        const fieldset = document.createElement('fieldset');
        fieldset.className = 'group-fieldset';
        fieldset.disabled = !isActive; // 非活动组整组原生禁用
        fieldset.dataset.groupId = groupId;

        // legend 内的按钮不受 fieldset disabled 影响，折叠后仍可点击切回
        const legend = document.createElement('legend');
        const tab = document.createElement('button');
        tab.type = 'button';
        tab.className = 'group-tab';
        tab.textContent = this.engine.getGroupLabel(groupId) +
          '（' + this.engine.getKeyCount(groupId) + ' 键）';
        tab.setAttribute('aria-pressed', String(isActive));
        tab.addEventListener('click', () => {
          this.engine.switchGroup(groupId);
        });
        legend.appendChild(tab);
        fieldset.appendChild(legend);

        const row = document.createElement('div');
        row.className = 'keys';
        const buttons = [];
        const count = this.engine.getKeyCount(groupId);
        for (let index = 0; index < count; index++) {
          const locked = this.engine.isLocked(groupId, index);
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'key' + (locked ? ' is-locked' : '');
          button.dataset.groupId = groupId;
          button.dataset.index = String(index);
          button.disabled = locked; // 键自身锁定
          button.setAttribute('aria-label',
            this.engine.getGroupLabel(groupId) + ' 编号 ' + index +
            (locked ? '，已锁定' : ''));
          button.textContent = '#' + index;
          button.addEventListener('click', () => {
            this.root.dispatchEvent(new CustomEvent('key-press', {
              bubbles: true,
              detail: {
                groupId: groupId,
                index: index,
                label: this.engine.getKeyLabel(groupId, index)
              }
            }));
          });
          row.appendChild(button);
          buttons.push(button);
        }

        fieldset.appendChild(row);
        section.appendChild(fieldset);
        this.root.appendChild(section);

        this._sections.set(groupId, section);
        this._fieldsets.set(groupId, fieldset);
        this._tabs.set(groupId, tab);
        this._buttons.set(groupId, buttons);
      });

      this._statusTable = document.createElement('table');
      this._statusTable.className = 'status-table';
      this._statusTable.caption = null;
      this.root.appendChild(this._statusTable);
      this._renderStatusTable();

      // 初始渲染的属性赋值不计入任何事务；观察器在渲染完成后才启动。
      this._mutationCount = 0;
      if (this._observer) {
        this._observer.disconnect();
      }
      this._observer = new MutationObserver((records) => {
        records.forEach((record) => {
          if (record.type === 'attributes' && record.attributeName === 'disabled') {
            this._mutationCount += 1;
          }
        });
      });
      this._observer.observe(this.root, {
        subtree: true,
        attributes: true,
        attributeFilter: ['disabled']
      });
    }

    /* ---------- 计数与事务封装 ---------- */

    getMutationCount() {
      return this._mutationCount;
    }

    resetMutationCount() {
      this._mutationCount = 0;
    }

    /** MutationObserver 回调在微任务中交付，等待一个宏任务确保计数落账。 */
    flushMutations() {
      return new Promise(function (resolve) {
        setTimeout(resolve, 0);
      });
    }

    async runTransaction(action) {
      assert(typeof action === 'function', 'action 必须是函数');
      this.resetMutationCount();
      const result = action();
      await this.flushMutations();
      return { result: result, mutations: this.getMutationCount() };
    }

    /* ---------- DOM 句柄（供测试与界面核验） ---------- */

    getFieldset(groupId) {
      return this._fieldsets.get(String(groupId));
    }

    getKeyButton(groupId, index) {
      const buttons = this._buttons.get(String(groupId));
      assert(buttons && index >= 0 && index < buttons.length, '键编号越界');
      return buttons[index];
    }

    getSection(groupId) {
      return this._sections.get(String(groupId));
    }

    /* ---------- 引擎事件 -> 最小 DOM 变更 ---------- */

    _onEngineEvent(event) {
      if (event.type === 'switch') {
        this.engine.getGroupIds().forEach((groupId) => {
          const active = groupId === event.to;
          const section = this._sections.get(groupId);
          const fieldset = this._fieldsets.get(groupId);
          const tab = this._tabs.get(groupId);
          section.classList.toggle('is-active', active); // 折叠/展开：不动 disabled 计数
          fieldset.disabled = !active;                   // 每组至多这一处 disabled 变更
          tab.setAttribute('aria-pressed', String(active));
        });
      } else if (event.type === 'lock') {
        const button = this.getKeyButton(event.groupId, event.index);
        button.disabled = event.locked;                 // 单键仅此一处 disabled 变更
        button.classList.toggle('is-locked', event.locked);
      }
      this._renderStatusTable();
      this.root.dispatchEvent(new CustomEvent('view-updated', { bubbles: true }));
    }

    /** 以浏览器原生 :disabled 语义展示“组状态 × 键锁定 → 有效禁用”的对照。 */
    _renderStatusTable() {
      const activeId = this.engine.getActiveGroupId();
      const table = this._statusTable;
      const count = this.engine.getKeyCount(activeId);
      let html = '<caption>活动组「' + this.engine.getGroupLabel(activeId) +
        '」逐键状态（有效禁用直接取浏览器 matches(:disabled)）</caption>' +
        '<thead><tr><th scope="col">键编号</th><th scope="col">组活动</th>' +
        '<th scope="col">键自身锁定</th><th scope="col">浏览器有效禁用</th></tr></thead><tbody>';
      for (let index = 0; index < count; index++) {
        const button = this.getKeyButton(activeId, index);
        const groupActive = this.engine.isGroupActive(activeId);
        const locked = this.engine.isLocked(activeId, index);
        const effectivelyDisabled = button.matches(':disabled');
        html += '<tr' + (effectivelyDisabled ? ' class="row-disabled"' : '') + '>' +
          '<td>#' + index + '</td>' +
          '<td data-role="group-active">' + (groupActive ? '是' : '否') + '</td>' +
          '<td data-role="locked">' + (locked ? '是' : '否') + '</td>' +
          '<td data-role="effective">' + (effectivelyDisabled ? '是' : '否') + '</td>' +
          '</tr>';
      }
      html += '</tbody>';
      table.innerHTML = html;
    }
  }

  global.KeyboardEngine = KeyboardEngine;
  global.KeyboardView = KeyboardView;
})(window);
