// units-runtime v1.0.0 — single shared unit runtime, body <= 1536B.
// Bare "units" via import map resolves here: module map fetches it once.
// Each component owns a bound context (no global current unit), so join
// order can never rewrite an earlier panel's unit or version.
const F = { mm: 1e-3, cm: 1e-2, m: 1, km: 1e3, in: 0.0254, ft: 0.3048, yd: 0.9144, mi: 1609.344 };
const REG = new Map();
export const RUNTIME_VERSION = '1.0.0';
export const RUNTIME_BUDGET_BYTES = 1536;
function factor(u) { const f = F[u]; if (f === undefined) throw new Error('unknown unit: ' + u); return f; }
export function createUnitContext(c) {
  const ctx = {
    id: c.id, system: c.system, unit: c.unit, version: c.version || RUNTIME_VERSION,
    toMeters(v, u) { return v * factor(u || this.unit); },
    convert(v, a, b) { return v * factor(a) / factor(b); },
    format(v, u, d) { const t = u || this.unit; return v.toFixed(d === undefined ? (t === 'mm' ? 3 : 4) : d) + ' ' + t; },
    read(m) { if (m === undefined) m = 0.0254; const v = m / factor(this.unit); return { meters: m, value: v, unit: this.unit, text: this.format(v) }; },
  };
  Object.freeze(ctx); REG.set(ctx.id, ctx); return ctx;
}
export function listContexts() { return [...REG.values()]; }
export function runtimeStats() {
  return { runtimeVersion: RUNTIME_VERSION, budgetBytes: RUNTIME_BUDGET_BYTES, contexts: REG.size, ids: [...REG.keys()] };
}
