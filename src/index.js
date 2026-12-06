/**
 * Offline symbolication index.
 *
 * Model
 * -----
 * A build is identified by a pair (buildId, arch). For each pair exactly one
 * "main program" may be registered; it lists load segments, each with the
 * file range it occupies ([fileStart, fileEnd)) and the runtime base where
 * that segment is mapped at execution time:
 *
 *     runtime range = [runtimeBase, runtimeBase + (fileEnd - fileStart))
 *     runtime addr  -> file addr = fileStart + (runtimeAddr - runtimeBase)
 *
 * Debug companions ("units") are independent of the main program. They carry
 * an identity token (assumed to have been verified out-of-band) and describe
 * half-open link-time (file) address ranges plus inline call trees:
 *
 *     unit { unitId, identity, buildId, arch, ranges, roots }
 *     node { function, file, line, column?, range, children? }
 *
 * Only units whose buildId *and* arch equal the queried crash's buildId/arch
 * participate, and only when a matching main program exists.
 *
 * Resolution
 * ----------
 * A crash record is stored by symbolicating at record time and re-resolving
 * on demand, so companions that arrive late (supplements) are picked up when
 * the original record is re-queried.
 *
 * Every unit whose declared range covers the translated file address produces
 * a call chain (outermost first) by walking its inline tree. Chains are
 * compared by nesting: two chains are compatible only if the shorter chain is
 * an exact prefix (same function/file/line/column, frame by frame) of the
 * longer one. If every covering chain agrees this way, the longest chain is
 * the answer. If any covering verified unit yields an intersecting but
 * non-nestable interpretation, the result is `ambiguous` and *all*
 * interpretations are reported in registration order; a later-arriving file
 * never silently replaces an earlier one.
 */

import { IndexError, fail } from './errors.js';
import {
  hex,
  requireAddress,
  requireArch,
  requireObject,
  requireString,
} from './validate.js';
import {
  containedIn,
  findContaining,
  intervalToJson,
  intervalsOverlap,
} from './ranges.js';

function buildKey(buildId, arch) {
  return `${buildId}\u0000${arch}`;
}

function toInterval(raw, what) {
  const obj = requireObject(raw, what);
  return {
    start: requireAddress(obj.start, `${what}.start`),
    end: requireAddress(obj.end, `${what}.end`),
  };
}

const MAX_LINE_VALUE = BigInt(Number.MAX_SAFE_INTEGER);

function requireLine(value, what, { allowZero }) {
  const line = requireAddress(value, what);
  if (line > MAX_LINE_VALUE) {
    fail('INVALID_INPUT', `${what} exceeds the safe integer range`, { what });
  }
  if (line === 0n && !allowZero) {
    fail('INVALID_INPUT', `${what} must be 1-based`, { what });
  }
  return line;
}

function requireNodeRange(raw, what) {
  const interval = toInterval(raw, what);
  if (interval.start >= interval.end) {
    fail('INVALID_INPUT', `${what} must be a non-empty half-open interval`, {
      what,
      range: intervalToJson(interval),
    });
  }
  return interval;
}

/**
 * Recursively validate an inline-tree node. Returns a frozen, normalized node
 * whose child ranges are strictly inside the parent range and non-overlapping
 * with each other. Sibling overlaps are rejected: a single unit must never
 * contain two mutually exclusive explanations for the same address.
 */
function normalizeNode(raw, what, declaredRanges, depth) {
  const node = requireObject(raw, what);
  if (depth > 64) {
    fail('INVALID_INPUT', `${what} inline tree is deeper than 64 levels`, { what });
  }
  const functionName = requireString(node.function, `${what}.function`);
  const file = requireString(node.file, `${what}.file`);
  const line = requireLine(node.line, `${what}.line`, { allowZero: false });
  const range = requireNodeRange(node.range, `${what}.range`);
  if (!containedIn(range, declaredRanges)) {
    fail(
      'INVALID_INPUT',
      `${what}.range must lie within one of the unit's declared ranges`,
      { what, range: intervalToJson(range) },
    );
  }
  let column;
  if (node.column !== undefined) {
    column = requireLine(node.column, `${what}.column`, { allowZero: true });
  }
  const childInput = node.children ?? [];
  if (!Array.isArray(childInput)) {
    fail('INVALID_INPUT', `${what}.children must be an array when present`, { what });
  }
  const children = childInput.map((child, i) =>
    normalizeNode(child, `${what}.children[${i}]`, declaredRanges, depth + 1),
  );
  const sorted = [...children].sort((a, b) =>
    a.range.start < b.range.start ? -1 : a.range.start > b.range.start ? 1 : 0,
  );
  for (let i = 0; i < sorted.length; i += 1) {
    const child = sorted[i];
    // A child must be strictly narrower than its parent: an inline child
    // whose range equals the parent would produce a duplicate frame with no
    // additional source information.
    if (
      child.range.start < range.start ||
      child.range.end > range.end ||
      (child.range.start === range.start && child.range.end === range.end)
    ) {
      fail('INVALID_INPUT', `${what} has a child range outside or equal to its parent range`, {
        what,
        parentRange: intervalToJson(range),
        childRange: intervalToJson(child.range),
      });
    }
    if (i > 0 && intervalsOverlap(sorted[i - 1].range, child.range)) {
      fail('INVALID_INPUT', `${what} has overlapping sibling inline ranges`, {
        what,
        ranges: [intervalToJson(sorted[i - 1].range), intervalToJson(child.range)],
      });
    }
  }
  const normalized = { function: functionName, file, line, range };
  if (column !== undefined) {
    normalized.column = column;
  }
  normalized.children = sorted;
  return Object.freeze(normalized);
}

function normalizeUnit(input) {
  const raw = requireObject(input, 'debugUnit');
  const unitId = requireString(raw.unitId, 'debugUnit.unitId');
  const buildId = requireString(raw.buildId, 'debugUnit.buildId');
  const arch = requireArch(raw.arch, 'debugUnit.arch');
  const identity = requireString(raw.identity, 'debugUnit.identity');

  const rangeInput = raw.ranges;
  if (!Array.isArray(rangeInput) || rangeInput.length === 0) {
    fail('INVALID_INPUT', 'debugUnit.ranges must be a non-empty array of intervals');
  }
  const declaredRanges = rangeInput.map((entry, i) => {
    const interval = toInterval(requireObject(entry, `debugUnit.ranges[${i}]`), `debugUnit.ranges[${i}]`);
    if (interval.start >= interval.end) {
      fail('INVALID_INPUT', `debugUnit.ranges[${i}] must be non-empty`, {
        range: intervalToJson(interval),
      });
    }
    return interval;
  });
  declaredRanges.sort((a, b) => (a.start < b.start ? -1 : a.start > b.start ? 1 : 0));
  for (let i = 1; i < declaredRanges.length; i += 1) {
    if (intervalsOverlap(declaredRanges[i - 1], declaredRanges[i])) {
      fail('INVALID_INPUT', 'debugUnit.ranges contains overlapping intervals', {
        ranges: [intervalToJson(declaredRanges[i - 1]), intervalToJson(declaredRanges[i])],
      });
    }
  }

  const rootsInput = raw.roots;
  if (!Array.isArray(rootsInput) || rootsInput.length === 0) {
    fail('INVALID_INPUT', 'debugUnit.roots must be a non-empty array of inline-tree roots');
  }
  const roots = rootsInput.map((root, i) =>
    normalizeNode(root, `debugUnit.roots[${i}]`, declaredRanges, 0),
  );
  const sortedRoots = [...roots].sort((a, b) =>
    a.range.start < b.range.start ? -1 : a.range.start > b.range.start ? 1 : 0,
  );
  for (let i = 1; i < sortedRoots.length; i += 1) {
    if (intervalsOverlap(sortedRoots[i - 1].range, sortedRoots[i].range)) {
      fail('INVALID_INPUT', 'debugUnit has overlapping root function ranges', {
        ranges: [intervalToJson(sortedRoots[i - 1].range), intervalToJson(sortedRoots[i].range)],
      });
    }
  }

  return {
    unitId,
    buildId,
    arch,
    identity,
    ranges: declaredRanges,
    // Roots are stored in canonical (range-sorted) order so that two files
    // describing the same tree compare equal regardless of input order.
    roots: sortedRoots,
    sequence: 0, // assigned at registration; orders interpretations
  };
}

function normalizeSegment(raw, what) {
  const seg = requireObject(raw, what);
  const fileStart = requireAddress(seg.fileStart, `${what}.fileStart`);
  const fileEnd = requireAddress(seg.fileEnd, `${what}.fileEnd`);
  if (fileStart >= fileEnd) {
    fail('INVALID_INPUT', `${what} must be a non-empty half-open file range`, {
      what,
      fileStart: hex(fileStart),
      fileEnd: hex(fileEnd),
    });
  }
  const runtimeBase = requireAddress(seg.runtimeBase, `${what}.runtimeBase`);
  const size = fileEnd - fileStart;
  if (runtimeBase + size > 1n << 64n) {
    fail('INVALID_INPUT', `${what} runtime range overflows the 64-bit address space`, { what });
  }
  let name;
  if (seg.name !== undefined) {
    name = requireString(seg.name, `${what}.name`);
  }
  return {
    name,
    fileStart,
    fileEnd,
    runtimeBase,
    runtimeEnd: runtimeBase + size,
    size,
  };
}

function normalizeProgram(input) {
  const raw = requireObject(input, 'mainProgram');
  const buildId = requireString(raw.buildId, 'mainProgram.buildId');
  const arch = requireArch(raw.arch, 'mainProgram.arch');
  if (!Array.isArray(raw.segments) || raw.segments.length === 0) {
    fail('INVALID_INPUT', 'mainProgram.segments must be a non-empty array');
  }
  const segments = raw.segments.map((seg, i) =>
    normalizeSegment(seg, `mainProgram.segments[${i}]`),
  );
  const byFile = [...segments].sort((a, b) =>
    a.fileStart < b.fileStart ? -1 : a.fileStart > b.fileStart ? 1 : 0,
  );
  const byRuntime = [...segments].sort((a, b) =>
    a.runtimeBase < b.runtimeBase ? -1 : a.runtimeBase > b.runtimeBase ? 1 : 0,
  );
  for (let i = 1; i < byFile.length; i += 1) {
    if (byFile[i - 1].fileEnd > byFile[i].fileStart) {
      fail('INVALID_INPUT', 'mainProgram has overlapping segment file ranges', {
        segments: [byFile[i - 1].fileStart, byFile[i].fileStart],
      });
    }
  }
  for (let i = 1; i < byRuntime.length; i += 1) {
    if (byRuntime[i - 1].runtimeEnd > byRuntime[i].runtimeBase) {
      fail('INVALID_INPUT', 'mainProgram has overlapping segment runtime ranges', {
        previous: hex(byRuntime[i - 1].runtimeBase),
        next: hex(byRuntime[i].runtimeBase),
      });
    }
  }
  return { buildId, arch, segments };
}

function segmentToJson(segment) {
  const json = {
    fileStart: hex(segment.fileStart),
    fileEnd: hex(segment.fileEnd),
    runtimeBase: hex(segment.runtimeBase),
    runtimeEnd: hex(segment.runtimeEnd),
  };
  if (segment.name !== undefined) {
    json.name = segment.name;
  }
  return json;
}

function nodeToFrame(node) {
  const frame = {
    function: node.function,
    file: node.file,
    line: Number(node.line),
    range: intervalToJson(node.range),
  };
  if (node.column !== undefined) {
    frame.column = Number(node.column);
  }
  return frame;
}

/**
 * Depth-first search of a tree for the deepest chain of ranges that all
 * contain `address`. Because sibling ranges are validated non-overlapping,
 * at most one child can contain the address; the chain is therefore unique
 * within one unit and one root.
 */
function walkChain(node, address, frames) {
  frames.push(nodeToFrame(node));
  for (const child of node.children) {
    if (child.range.start <= address && address < child.range.end) {
      walkChain(child, address, frames);
      return frames;
    }
  }
  return frames;
}

function chainSignature(frames) {
  return frames
    .map((f) => `${f.function}\u0000${f.file}\u0000${f.line}\u0000${f.column ?? ''}`)
    .join('\u0001');
}

function chainsNest(shorter, longer) {
  if (shorter.length > longer.length) {
    return false;
  }
  for (let i = 0; i < shorter.length; i += 1) {
    const a = shorter[i];
    const b = longer[i];
    if (
      a.function !== b.function ||
      a.file !== b.file ||
      a.line !== b.line ||
      (a.column ?? null) !== (b.column ?? null)
    ) {
      return false;
    }
  }
  return true;
}

export function createSymbolicationIndex() {
  /** @type {Map<string, {program, key}>} */
  const programs = new Map();
  /** @type {Map<string, object>} unitId -> unit */
  const units = new Map();
  /** @type {Map<string, object>} recordId -> record */
  const records = new Map();
  let unitSequence = 0;
  let recordCounter = 0;

  function registerMainProgram(input) {
    const program = normalizeProgram(input);
    const key = buildKey(program.buildId, program.arch);
    if (programs.has(key)) {
      fail(
        'DUPLICATE_PROGRAM',
        `a main program for build ${program.buildId} and arch ${program.arch} is already registered`,
        { buildId: program.buildId, arch: program.arch },
      );
    }
    const stored = { key, ...program };
    programs.set(key, stored);
    return summarizeProgram(stored);
  }

  function summarizeProgram(program) {
    return {
      buildId: program.buildId,
      arch: program.arch,
      segments: program.segments.map(segmentToJson),
    };
  }

  function registerDebugUnit(input) {
    const unit = normalizeUnit(input);
    const existing = units.get(unit.unitId);
    if (existing) {
      // Never silently replace a previously registered file. Re-registering
      // the identical content is idempotent; anything else is a conflict,
      // even when the identity token matches.
      if (
        existing.buildId !== unit.buildId ||
        existing.arch !== unit.arch ||
        existing.identity !== unit.identity
      ) {
        fail(
          'UNIT_ID_CONFLICT',
          `unit ${unit.unitId} is already registered with a different identity or build`,
          {
            unitId: unit.unitId,
            existing: { buildId: existing.buildId, arch: existing.arch, identity: existing.identity },
            incoming: { buildId: unit.buildId, arch: unit.arch, identity: unit.identity },
          },
        );
      }
      if (!unitsEqual(existing, unit)) {
        fail(
          'UNIT_CONTENT_MISMATCH',
          `unit ${unit.unitId} was already registered with the same identity but different content`,
          { unitId: unit.unitId, identity: unit.identity },
        );
      }
      return summarizeUnit(existing);
    }
    unit.sequence = unitSequence;
    unitSequence += 1;
    units.set(unit.unitId, unit);
    return summarizeUnit(unit);
  }

  function summarizeUnit(unit) {
    return {
      unitId: unit.unitId,
      buildId: unit.buildId,
      arch: unit.arch,
      identity: unit.identity,
      ranges: unit.ranges.map(intervalToJson),
      rootCount: unit.roots.length,
    };
  }

  function listUnits(filter = {}) {
    const buildId = filter.buildId;
    const arch = filter.arch;
    const result = [];
    for (const unit of units.values()) {
      if (buildId !== undefined && unit.buildId !== buildId) continue;
      if (arch !== undefined && unit.arch !== arch) continue;
      result.push(summarizeUnit(unit));
    }
    return result;
  }

  function getUnit(unitId) {
    const unit = units.get(unitId);
    return unit === undefined ? null : summarizeUnit(unit);
  }

  function getProgram(buildId, arch) {
    requireString(buildId, 'buildId');
    requireArch(arch, 'arch');
    const program = programs.get(buildKey(buildId, arch));
    return program === undefined ? null : summarizeProgram(program);
  }

  function resolveAddress(buildId, arch, address, extra = {}) {
    const addr = requireAddress(address, 'address');
    const base = {
      buildId,
      arch,
      address: hex(addr),
      ...extra,
    };
    const program = programs.get(buildKey(buildId, arch));
    if (program === undefined) {
      return { ...base, status: 'unmapped', reason: 'NO_PROGRAM' };
    }
    const segment = program.segments.find(
      (seg) => seg.runtimeBase <= addr && addr < seg.runtimeEnd,
    );
    if (segment === undefined) {
      // Address falls in a gap between load segments (a cross-segment hole),
      // or outside the mapped image entirely.
      return {
        ...base,
        status: 'unmapped',
        reason: 'NO_SEGMENT',
        segments: program.segments.map(segmentToJson),
      };
    }
    const fileAddress = segment.fileStart + (addr - segment.runtimeBase);
    const lookup = {
      segment: segmentToJson(segment),
      fileAddress: hex(fileAddress),
    };

    const covering = [];
    for (const unit of units.values()) {
      if (unit.buildId !== buildId || unit.arch !== arch) continue;
      if (!findContaining(unit.ranges, fileAddress)) continue;
      for (const root of unit.roots) {
        if (root.range.start <= fileAddress && fileAddress < root.range.end) {
          covering.push({ unit, frames: walkChain(root, fileAddress, []) });
        }
      }
    }

    if (covering.length === 0) {
      return {
        ...base,
        ...lookup,
        status: 'unmapped',
        reason: 'NO_DEBUG_INFO',
      };
    }

    covering.sort((a, b) => a.unit.sequence - b.unit.sequence);

    // Group identical chains so a duplicate companion (same content, other
    // unit id) does not masquerade as a second interpretation.
    const groups = [];
    for (const entry of covering) {
      const signature = chainSignature(entry.frames);
      const group = groups.find((g) => g.signature === signature);
      if (group === undefined) {
        groups.push({
          signature,
          frames: entry.frames,
          units: [{ unitId: entry.unit.unitId, identity: entry.unit.identity }],
        });
      } else {
        group.units.push({ unitId: entry.unit.unitId, identity: entry.unit.identity });
      }
    }

    if (groups.length === 1) {
      const group = groups[0];
      return {
        ...base,
        ...lookup,
        status: 'resolved',
        inline: group.frames.length > 1,
        frames: group.frames,
        units: group.units,
      };
    }

    // Multiple distinct chains: accept only if every pair nests. Otherwise
    // keep both (all) interpretations rather than preferring the newest.
    let nestable = true;
    for (let i = 0; i < groups.length && nestable; i += 1) {
      for (let j = 0; j < groups.length; j += 1) {
        if (i === j) continue;
        if (
          !chainsNest(groups[i].frames, groups[j].frames) &&
          !chainsNest(groups[j].frames, groups[i].frames)
        ) {
          nestable = false;
          break;
        }
      }
    }

    if (nestable) {
      let longest = groups[0];
      for (const group of groups) {
        if (group.frames.length > longest.frames.length) {
          longest = group;
        }
      }
      const agreeingUnits = [];
      for (const group of groups) {
        for (const unit of group.units) {
          if (!agreeingUnits.some((u) => u.unitId === unit.unitId)) {
            agreeingUnits.push(unit);
          }
        }
      }
      return {
        ...base,
        ...lookup,
        status: 'resolved',
        inline: longest.frames.length > 1,
        frames: longest.frames,
        units: agreeingUnits,
      };
    }

    return {
      ...base,
      ...lookup,
      status: 'ambiguous',
      reason: 'CONFLICTING_INTERPRETATIONS',
      interpretations: groups.map((group) => ({
        frames: group.frames,
        units: group.units,
      })),
    };
  }

  function symbolicate(input) {
    const raw = requireObject(input, 'query');
    const buildId = requireString(raw.buildId, 'query.buildId');
    const arch = requireArch(raw.arch, 'query.arch');
    return resolveAddress(buildId, arch, raw.address);
  }

  function recordCrash(input) {
    const raw = requireObject(input, 'crash');
    const buildId = requireString(raw.buildId, 'crash.buildId');
    const arch = requireArch(raw.arch, 'crash.arch');
    const address = requireAddress(raw.address, 'crash.address');
    let id;
    if (raw.crashId === undefined) {
      id = `crash-${recordCounter}`;
      recordCounter += 1;
      while (records.has(id)) {
        id = `crash-${recordCounter}`;
        recordCounter += 1;
      }
    } else {
      id = requireString(raw.crashId, 'crash.crashId');
      if (records.has(id)) {
        fail('DUPLICATE_RECORD', `crash record ${id} already exists`, { crashId: id });
      }
    }
    const record = {
      id,
      buildId,
      arch,
      address,
      sequence: records.size,
    };
    records.set(id, record);
    return {
      recordId: id,
      buildId,
      arch,
      address: hex(address),
      result: resolveAddress(buildId, arch, address, { recordId: id }),
    };
  }

  function resolveRecord(recordId) {
    const id = requireString(recordId, 'recordId');
    const record = records.get(id);
    if (record === undefined) {
      fail('UNKNOWN_RECORD', `no crash record with id ${id}`, { recordId: id });
    }
    return resolveAddress(record.buildId, record.arch, record.address, { recordId: id });
  }

  function listRecords() {
    return [...records.values()].map((record) => ({
      recordId: record.id,
      buildId: record.buildId,
      arch: record.arch,
      address: hex(record.address),
    }));
  }

  return {
    registerMainProgram,
    registerDebugUnit,
    getProgram,
    getUnit,
    listUnits,
    symbolicate,
    recordCrash,
    resolveRecord,
    listRecords,
  };
}

function unitContentKey(unit) {
  return JSON.stringify({
    unitId: unit.unitId,
    buildId: unit.buildId,
    arch: unit.arch,
    identity: unit.identity,
    ranges: unit.ranges.map((r) => [r.start.toString(16), r.end.toString(16)]),
    roots: unit.roots.map(nodeContentKey),
  });
}

function nodeContentKey(node) {
  return {
    function: node.function,
    file: node.file,
    line: node.line.toString(10),
    column: node.column === undefined ? null : node.column.toString(10),
    range: [node.range.start.toString(16), node.range.end.toString(16)],
    children: node.children.map(nodeContentKey),
  };
}

function unitsEqual(a, b) {
  return unitContentKey(a) === unitContentKey(b);
}

export { IndexError };
export default createSymbolicationIndex;
