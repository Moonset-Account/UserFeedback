// Tiny DOM stub used by the Node smoke test so the real page script
// (src/app.js) can execute without a browser or third-party packages.

export function createDom(knownIds) {
  const ids = new Set(knownIds);
  const missing = [];

  class Element {
    constructor(tag, id = null) {
      this.tagName = tag.toUpperCase();
      this.id = id;
      this.attributes = new Map();
      this.children = [];
      this.textContent = '';
      this.style = {};
      this.listeners = new Map();
      if (tag === 'canvas') {
        this.width = 760;
        this.height = 300;
      }
    }
    get lastElementChild() {
      return this.children[this.children.length - 1] ?? null;
    }
    get firstElementChild() {
      return this.children[0] ?? null;
    }
    appendChild(child) {
      child.parent = this;
      this.children.push(child);
      return child;
    }
    prepend(child) {
      child.parent = this;
      this.children.unshift(child);
    }
    remove() {
      if (this.parent) {
        const at = this.parent.children.indexOf(this);
        if (at !== -1) this.parent.children.splice(at, 1);
      }
      this.parent = null;
      dom.removed.push(this);
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    dispatch(type) {
      for (const fn of this.listeners.get(type) ?? []) fn({ type });
    }
    hasAttribute(name) { return this.attributes.has(name); }
    setAttribute(name, value) { this.attributes.set(name, String(value)); }
    removeAttribute(name) { this.attributes.delete(name); }
    getContext() {
      return new Proxy({}, {
        get(target, prop) {
          if (prop === 'font' || prop === 'fillStyle' || prop === 'strokeStyle' || prop === 'lineWidth') {
            return target[prop];
          }
          return () => {};
        },
        set(target, prop, value) { target[prop] = value; return true; },
      });
    }
  }

  const dom = {
    removed: [],
    elements: new Map(),
    getElementById(id) {
      if (!ids.has(id)) {
        missing.push(id);
        return null;
      }
      if (!dom.elements.has(id)) {
        const tag = id === 'level-canvas' ? 'canvas' : id === 'frame-log' ? 'ul' : 'div';
        dom.elements.set(id, new Element(tag, id));
      }
      return dom.elements.get(id);
    },
    createElement(tag) { return new Element(tag); },
    missingIds() { return missing; },
  };
  return dom;
}

/** Pull every id="..." out of index.html so the stub only exposes real ones. */
export function idsFromHtml(html) {
  return [...html.matchAll(/id="([^"]+)"/g)].map((m) => m[1]);
}

export function installGlobals(dom) {
  globalThis.document = dom;
  globalThis.window = globalThis;
  globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);
}
