// Layout engine: resolve type expressions and compute size, alignment and
// field offsets using conventional C-like rules.
//
// Supported type expressions:
//   string                            named type (basic / record / union / secret)
//   { kind: 'basic', name, size, align }
//   { kind: 'record', name?, fields: [{ name, type, public }] }
//   { kind: 'union',  name?, members: [{ name, type }] }
//   { kind: 'array',  element, length }   (fixed-length)
//
// A *secret* is a named type whose concrete choice is supplied separately via an
// assignment map: { secretName: typeExpression }. The same secret name always
// resolves to the same choice everywhere (sharing across all records).

const NON_NEG_INT = (v, what) => {
  if (!Number.isInteger(v) || v < 0) {
    throw new TypeError(`${what} must be a non-negative integer, got ${JSON.stringify(v)}`);
  }
  return v;
};

const POS_INT = (v, what) => {
  if (!Number.isInteger(v) || v <= 0) {
    throw new TypeError(`${what} must be a positive integer, got ${JSON.stringify(v)}`);
  }
  return v;
};

/** Stable key used for memoising resolved type expressions. */
export function exprKey(expr) {
  if (typeof expr === 'string') return `n:${expr}`;
  switch (expr.kind) {
    case 'basic':
      return `b:${expr.name}:${expr.size}:${expr.align}`;
    case 'array':
      return `a:${expr.length}:${exprKey(expr.element)}`;
    case 'record':
      return `r:${(expr.fields || [])
        .map((f) => `${f.name}=${f.public ? '1' : '0'}:${exprKey(f.type)}`)
        .join('|')}`;
    case 'union':
      return `u:${(expr.members || [])
        .map((m) => `${m.name}:${exprKey(m.type)}`)
        .join('|')}`;
    default:
      throw new TypeError(`unknown type expression kind: ${JSON.stringify(expr && expr.kind)}`);
  };
}

export function roundUp(offset, alignment) {
  return Math.ceil(offset / alignment) * alignment;
}

/**
 * Build a resolver against a registry and one concrete secret assignment.
 * The returned `layoutOf` computes a memoised layout descriptor:
 *   { size, align, kind, ... kind-specific detail ... }
 */
export function createLayoutEngine(registry, assignment = {}) {
  const reg = registry || {};
  const cache = new Map();
  // Names currently being resolved on this recursion branch (cycle guard).
  const active = new Set();

  function lookupNamed(name) {
    if (Object.hasOwn(assignment, name)) return assignment[name];
    if (Object.hasOwn(reg, name)) return reg[name];
    throw new ReferenceError(`unknown type name: ${name}`);
  }

  function resolve(node) {
    if (typeof node === 'string') {
      if (active.has(node)) {
        throw new TypeError(`recursive type reference detected at ${node}; variable-length layouts are not supported`);
      }
      const target = lookupNamed(node);
      if (typeof target === 'string') {
        active.add(node);
        try {
          return resolve(target);
        } finally {
          active.delete(node);
        }
      }
      active.add(node);
      try {
        return resolveExpr(target, node);
      } finally {
        active.delete(node);
      }
    }
    return resolveExpr(node, undefined);
  }

  function resolveExpr(expr, nameHint) {
    const key = `${nameHint ? `@${nameHint}@` : ''}${exprKey(expr)}`;
    const hit = cache.get(key);
    if (hit) return hit;

    let layout;
    if (expr.kind === 'basic') {
      const size = POS_INT(expr.size, `basic type ${expr.name} size`);
      const align = POS_INT(expr.align, `basic type ${expr.name} alignment`);
      if (size % align !== 0) {
        throw new TypeError(
          `basic type ${expr.name}: size ${size} must be a multiple of alignment ${align}`,
        );
      }
      layout = { kind: 'basic', name: expr.name, size, align };
    } else if (expr.kind === 'array') {
      const length = NON_NEG_INT(expr.length, 'array length');
      const element = resolve(expr.element);
      const size = length === 0 ? 0 : element.size * length;
      // A zero-length array carries no bytes; alignment stays that of its
      // element so a non-empty future use is laid out consistently.
      layout = { kind: 'array', length, element, size, align: element.align };
    } else if (expr.kind === 'record') {
      const fields = (expr.fields || []).map((f) => {
        const child = resolve(f.type);
        return { name: f.name, public: f.public === true, layout: child };
      });
      let offset = 0;
      let maxAlign = 1;
      for (const f of fields) {
        offset = roundUp(offset, f.layout.align);
        f.offset = offset;
        offset += f.layout.size;
        maxAlign = Math.max(maxAlign, f.layout.align);
      }
      const size = fields.length === 0 ? 0 : roundUp(offset, maxAlign);
      layout = {
        kind: 'record',
        name: nameHint || expr.name || null,
        fields,
        size,
        align: maxAlign,
      };
    } else if (expr.kind === 'union') {
      const members = (expr.members || []).map((m) => ({
        name: m.name,
        layout: resolve(m.type),
        offset: 0,
      }));
      let size = 0;
      let maxAlign = 1;
      for (const m of members) {
        size = Math.max(size, m.layout.size);
        maxAlign = Math.max(maxAlign, m.layout.align);
      }
      layout = {
        kind: 'union',
        name: nameHint || expr.name || null,
        members,
        size: roundUp(size, maxAlign),
        align: maxAlign,
      };
    } else {
      throw new TypeError(`unsupported type expression: ${JSON.stringify(expr)}`);
    }

    cache.set(key, layout);
    return layout;
  }

  return {
    layoutOf(typeExpr) {
      return resolve(typeExpr);
    },
  };
}

/** Convenience wrapper for one-off layout computation. */
export function computeLayout(typeExpr, registry, assignment = {}) {
  return createLayoutEngine(registry, assignment).layoutOf(typeExpr);
}
