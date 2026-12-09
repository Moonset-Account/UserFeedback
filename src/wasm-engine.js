// wasm-engine.js
// Compilation-once-per-binary engine for the two calibrator generations.
//
// The same module identity is requested many times (one request per
// instrument) but WebAssembly.compile / compileStreaming may only actually
// run once per binary. A shared in-flight Promise collapses concurrent
// requests; subsequent requests reuse the cached Module. With two binaries
// on the page, the total real compilation count is therefore capped at two.

export const MAX_TOTAL_COMPILATIONS = 2;

export class CompilationBudgetError extends Error {
  constructor(message) {
    super(message);
    this.name = "CompilationBudgetError";
  }
}

// Minimal structured event log so tests and the UI can observe compile /
// instantiate activity without touching browser-only globals.
export class EngineEventLog {
  constructor() {
    this.entries = [];
  }
  add(kind, detail) {
    this.entries.push({ kind, detail: detail ?? null, t: Date.now() });
  }
  count(kind) {
    return this.entries.filter((e) => e.kind === kind).length;
  }
  clear() {
    this.entries.length = 0;
  }
}

export class WasmEngine {
  constructor({ compile, instantiate, maxTotalCompilations = MAX_TOTAL_COMPILATIONS } = {}) {
    if (typeof compile !== "function" || typeof instantiate !== "function") {
      throw new TypeError("WasmEngine requires { compile, instantiate } functions");
    }
    this._compile = compile;
    this._instantiate = instantiate;
    this._maxTotalCompilations = maxTotalCompilations;
    /** @type {Map<string, Promise<WebAssembly.Module>>} */
    this._modules = new Map();
    this.compilationCount = 0;
    this.compilationTargets = [];
    this.instantiationCount = 0;
    this.events = new EngineEventLog();
  }

  // Returns the cached compiled Module for `key`, compiling at most once.
  // Concurrent callers for the same key share a single compilation.
  loadModule(key) {
    const cached = this._modules.get(key);
    if (cached) {
      this.events.add("module-cache-hit", { key });
      return cached;
    }
    const pending = Promise.resolve()
      .then(() => {
        if (this.compilationCount >= this._maxTotalCompilations) {
          this._modules.delete(key);
          throw new CompilationBudgetError(
            `Total WebAssembly compilations would exceed cap of ${this._maxTotalCompilations}`,
          );
        }
        this.compilationCount += 1;
        this.compilationTargets.push(key);
        this.events.add("compilation-start", { key });
        return Promise.resolve(this._compile(key));
      })
      .then((mod) => {
        if (!(mod instanceof WebAssembly.Module)) {
          throw new TypeError("compile callback must resolve to a WebAssembly.Module");
        }
        this.events.add("compilation-end", { key });
        return mod;
      })
      .catch((err) => {
        // A failed compilation must not leave a poisoned cache entry.
        this._modules.delete(key);
        throw err;
      });
    this._modules.set(key, pending);
    return pending;
  }

  // Every instrument gets its OWN Instance (its own mutable global g), while
  // sharing the single compiled Module for its generation.
  async createInstance(key, importObject) {
    const mod = await this.loadModule(key);
    const instance = await this._instantiate(mod, importObject);
    if (!(instance instanceof WebAssembly.Instance)) {
      throw new TypeError("instantiate callback must resolve to a WebAssembly.Instance");
    }
    this.instantiationCount += 1;
    this.events.add("instantiation", { key });
    return instance;
  }

  hasCompiled(key) {
    return this.compilationTargets.includes(key);
  }

  get cachedKeys() {
    return [...this._modules.keys()];
  }
}
