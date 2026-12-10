// 极简 DOM 垫片，仅覆盖 app.js 用到的接口，用于在 Node 中驱动真实 UI 逻辑。
class ClassList {
  constructor() {
    this.set = new Set();
  }
  add(c) {
    this.set.add(c);
  }
  remove(c) {
    this.set.delete(c);
  }
  toggle(c, on) {
    if (on) this.set.add(c);
    else this.set.delete(c);
  }
  contains(c) {
    return this.set.has(c);
  }
  toString() {
    return [...this.set].join(' ');
  }
}

export class FakeElement {
  constructor(tag = 'div') {
    this.tag = tag;
    this.textContent = '';
    this.innerHTML = '';
    this.className = '';
    this.title = '';
    this.disabled = false;
    this.value = '';
    this.checked = false;
    this.classList = new ClassList();
    this._listeners = new Map();
  }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }
  dispatch(type) {
    for (const fn of this._listeners.get(type) ?? []) fn();
  }
}

export class FakeDocument {
  constructor(ids, radios) {
    this.byId = new Map(ids.map((id) => [id, new FakeElement()]));
    this.radios = radios;
  }
  getElementById(id) {
    const node = this.byId.get(id);
    if (!node) throw new Error(`缺少元素 #${id}`);
    return node;
  }
  querySelector(sel) {
    if (sel === 'input[name="lang"]:checked') {
      return this.radios.find((r) => r.checked) ?? this.radios[0];
    }
    return null;
  }
  querySelectorAll(sel) {
    if (sel === 'input[name="lang"]') return this.radios;
    return [];
  }
}

export function installDom(ids, langs = ['zh', 'ja']) {
  const radios = langs.map((lang) => {
    const r = new FakeElement('input');
    r.value = lang;
    r.checked = lang === langs[0];
    return r;
  });
  const doc = new FakeDocument(ids, radios);
  globalThis.document = doc;
  if (!globalThis.navigator) {
    globalThis.navigator = { language: 'zh-CN' };
  }
  return {
    doc,
    radios,
    select(lang) {
      for (const r of radios) r.checked = r.value === lang;
      const target = radios.find((r) => r.value === lang);
      target.dispatch('change');
    },
    click(id) {
      doc.getElementById(id).dispatch('click');
    },
  };
}
