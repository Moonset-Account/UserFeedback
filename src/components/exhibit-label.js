/**
 * <exhibit-label>：带 Shadow Root 的展签。
 *
 * 关键约束：
 * - 自身不创建任何 CSSStyleSheet，也不内联 <style>；整份样式来自所在文档
 *   ThemeSheetPool 的主题表（通过 shadowRoot.adoptedStyleSheets 引用）。
 * - 文字（标题 / 编号 / 简介）渲染在 Shadow Root 内，节点整体被移动到另一份
 *   文档时，同一个元素实例与同一份 Shadow 树一起迁移，文字不丢、不重建。
 * - Shadow 内按钮的点击通过 composed + bubbles 的自定义事件冒泡到当前
 *   所在文档的控制器，由主窗协调器执行跨文档换位。
 */

const LOCATION_LABEL = Object.freeze({ main: '主窗', cast: '投屏窗' });

export class ExhibitLabel extends HTMLElement {
  static get observedAttributes() {
    return ['location'];
  }

  constructor() {
    super();
    const root = this.attachShadow({ mode: 'open' });
    root.innerHTML = `
      <article class="card" part="card">
        <header class="card-head">
          <span class="code" data-role="code"></span>
          <span class="loc-badge" data-role="loc"></span>
        </header>
        <h3 class="label-title" data-role="title"></h3>
        <p class="label-desc" data-role="desc"></p>
        <button type="button" class="move-btn" data-role="move-btn"></button>
      </article>
    `;
    /** @type {import('../shared/labels.js').LabelModel|null} */
    this._model = null;
    this._root = root;

    // 按钮在 Shadow 内部；监听挂在 shadow root 上，节点迁移后监听仍随实例保留。
    root.querySelector('[data-role="move-btn"]').addEventListener('click', (event) => {
      event.stopPropagation();
      if (!this._model) return;
      this.dispatchEvent(new CustomEvent('exhibit:move-request', {
        bubbles: true,
        composed: true,
        detail: { id: this._model.id, from: this.location },
      }));
    });
  }

  connectedCallback() {
    this._render();
  }

  attributeChangedCallback(name) {
    if (name === 'location') this._render();
  }

  /** 注入合成目录模型（仅主窗初次挂载时调用一次）。 */
  setModel(model) {
    this._model = model;
    this.setAttribute('data-label-id', model.id);
    this._render();
    return this;
  }

  get model() {
    return this._model;
  }

  get labelId() {
    return this.getAttribute('data-label-id') ?? this._model?.id ?? null;
  }

  get location() {
    return this.getAttribute('location') === 'cast' ? 'cast' : 'main';
  }

  setLocation(location) {
    this.setAttribute('location', location === 'cast' ? 'cast' : 'main');
    return this;
  }

  /**
   * 指向某张本文档的主题表。换位后由控制器调用；
   * 只改 adoptedStyleSheets 引用，绝不构造样式表对象。
   */
  adoptThemeSheet(sheet) {
    if (!sheet) throw new Error('adoptThemeSheet 需要 CSSStyleSheet');
    this._root.adoptedStyleSheets = [sheet];
    return this;
  }

  /** 测试 / 自检用：读取 Shadow 内主标题的 computed color。 */
  readTitleColor() {
    const title = this._root.querySelector('[data-role="title"]');
    return this.ownerDocument?.defaultView?.getComputedStyle(title).color ?? null;
  }

  _render() {
    if (!this._root) return;
    const m = this._model;
    const setText = (role, value) => {
      const el = this._root.querySelector(`[data-role="${role}"]`);
      if (el && el.textContent !== value) el.textContent = value;
    };
    if (m) {
      setText('code', m.code);
      setText('title', m.title);
      setText('desc', m.desc);
    }
    const loc = this.location;
    setText('loc', LOCATION_LABEL[loc]);
    const btn = this._root.querySelector('[data-role="move-btn"]');
    if (btn) {
      const label = loc === 'main' ? '投屏到投屏窗' : '收回主窗';
      if (btn.textContent !== label) btn.textContent = label;
      btn.setAttribute('aria-label', `${m?.title ?? this.labelId ?? '展签'}：${label}`);
    }
  }
}

if (typeof customElements !== 'undefined' && !customElements.get('exhibit-label')) {
  customElements.define('exhibit-label', ExhibitLabel);
}

export { LOCATION_LABEL };
