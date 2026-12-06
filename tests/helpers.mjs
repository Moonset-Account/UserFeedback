/**
 * Synthetic fixture helpers. Everything here is local, generated data — no
 * real binaries, symbols or crash logs are involved.
 */

export const HEX = (n) => `0x${BigInt(n).toString(16)}`;

/**
 * Build a main program descriptor. `segments` entries may use numbers or
 * bigints for fileStart/fileEnd/runtimeBase.
 */
export function program(buildId, arch, segments) {
  return {
    buildId,
    arch,
    segments: segments.map((seg, i) => ({
      name: seg.name ?? `seg${i}`,
      fileStart: seg.fileStart,
      fileEnd: seg.fileEnd,
      runtimeBase: seg.runtimeBase,
    })),
  };
}

/**
 * Build an inline-tree node. Ranges are supplied as [start, end) pairs of
 * numbers/bigints and converted to {start, end} objects.
 */
export function node(fn, file, line, range, children = [], column) {
  const out = {
    function: fn,
    file,
    line,
    range: { start: range[0], end: range[1] },
    children,
  };
  if (column !== undefined) {
    out.column = column;
  }
  return out;
}

export function unit(unitId, buildId, arch, identity, ranges, roots) {
  return {
    unitId,
    buildId,
    arch,
    identity,
    ranges: ranges.map(([start, end]) => ({ start, end })),
    roots,
  };
}

/**
 * A frequent two-segment program layout used across tests:
 *
 *   segment .text : file [0x1000, 0x3000) mapped at runtime 0x100000
 *   segment .data : file [0x8000, 0x9000) mapped at runtime 0x200000
 *
 * There is a deliberate runtime gap between the two: [0x102000, 0x200000).
 */
export const TWO_SEGMENTS = [
  { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
  { name: '.data', fileStart: 0x8000, fileEnd: 0x9000, runtimeBase: 0x200000 },
];

export function stdProgram(buildId = 'build-a', arch = 'x86_64') {
  return program(buildId, arch, TWO_SEGMENTS);
}

/** runtime address for a .text file address: runtimeBase + (file - fileStart). */
export function textRuntime(fileAddress) {
  return 0x100000n + (BigInt(fileAddress) - 0x1000n);
}

/** runtime address for a .data file address. */
export function dataRuntime(fileAddress) {
  return 0x200000n + (BigInt(fileAddress) - 0x8000n);
}
