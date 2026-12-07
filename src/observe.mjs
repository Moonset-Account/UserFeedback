// Observation extraction.
//
// An external repair party may only learn, per released record:
//   1. the offset of every public field (identified by its dotted path), and
//   2. the record's total length.
// Nothing about alignment, padding, private fields or chosen secret types is
// published directly; offsets and sizes are the only side channel modelled.

function joinPath(prefix, segment) {
  return prefix === '' ? segment : `${prefix}.${segment}`;
}

/**
 * Push { path, offset } for every record field flagged `public`, descending
 * through records, unions and fixed-length arrays. Offsets are absolute within
 * the enclosing record, so a parent base offset is carried downwards. A public
 * flag on a field publishes that field's own offset; public sub-fields are
 * still collected independently because each carries its own public flag.
 */
export function collectPublicOffsets(layout, prefix, out, baseOffset = 0) {
  if (layout.kind === 'basic') return;

  if (layout.kind === 'array') {
    for (let i = 0; i < layout.length; i += 1) {
      collectPublicOffsets(
        layout.element,
        `${prefix}[${i}]`,
        out,
        baseOffset + i * layout.element.size,
      );
    }
    return;
  }

  if (layout.kind === 'record') {
    for (const field of layout.fields) {
      const path = joinPath(prefix, field.name);
      const absolute = baseOffset + field.offset;
      if (field.public) out.push({ path, offset: absolute });
      collectPublicOffsets(field.layout, path, out, absolute);
    }
    return;
  }

  if (layout.kind === 'union') {
    for (const member of layout.members) {
      collectPublicOffsets(
        member.layout,
        joinPath(prefix, member.name),
        out,
        baseOffset + member.offset,
      );
    }
    return;
  }

  throw new TypeError(`unexpected layout kind: ${layout.kind}`);
}

/** Full public observation set produced by one record layout. */
export function observeRecord(recordName, layout) {
  if (layout.kind !== 'record') {
    throw new TypeError(`observed root ${recordName} must be a record`);
  }
  const offsets = [];
  collectPublicOffsets(layout, '', offsets);
  offsets.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  return {
    record: recordName,
    size: layout.size,
    offsets,
  };
}

/**
 * Compute the observation map for a set of root records under one assignment.
 * Returns Map<recordName, { record, size, offsets:[{path, offset}] }>.
 */
export function buildObservationMap(engine, recordNames) {
  const map = new Map();
  for (const name of recordNames) {
    const layout = engine.layoutOf(name);
    map.set(name, observeRecord(name, layout));
  }
  return map;
}

function sameOffsetList(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i].path !== b[i].path || a[i].offset !== b[i].offset) return false;
  }
  return true;
}

/** Exact match between an actual observation set and a published one. */
export function observationMatches(actual, published) {
  return (
    actual.record === published.record &&
    actual.size === published.size &&
    sameOffsetList(actual.offsets, published.offsets || [])
  );
}
