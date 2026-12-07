// MigrationReplay: the public facade for one migrating key-space interval.
//
// It owns:
//   * the half-open split topology (two taking-over nodes);
//   * the canonical versioned operation log (any arrival order);
//   * the per-side received-log coverage reports;
//   * the split routing plan (cross-boundary deletes become two fragments);
//   * unified and per-side version-ordered replay;
//   * the publication gate, the highest common readable version and the exact
//     blocker intervals.

import { compareKeysDefault, compareVersionsDefault } from './compare.js';
import {
  buildTopology,
  routeKeyToSide,
  splitDeleteRange,
  keyInHalfOpenRange,
} from './keys.js';
import { normalizeLogRanges, assessReadiness, evaluateTarget } from './coverage.js';
import { normalizeOperation, replayOperations } from './replay.js';

const SIDES = /** @type {const} */ (['left', 'right']);

/**
 * Create a migration replay session.
 *
 * @param {object} input
 * @param {{start:unknown, end:unknown, split:unknown}} input.interval
 *        Half-open migrated interval [start, end) with its split boundary.
 * @param {Array<object>} [input.operations]
 *        Versioned point writes and range deletes in ARRIVAL order (any order).
 * @param {{left?: Array, right?: Array}} [input.received]
 *        Per-side received inclusive version ranges, e.g.
 *        `{ left: [[1,5],[8,10]], right: [{from:1,to:10}] }`.
 * @param {number} [input.versionStart]
 *        First log version; defaults to the minimum operation version (or 1).
 * @param {(a:unknown,b:unknown)=>-1|0|1} [input.compareKey]
 * @param {(a:number,b:number)=>-1|0|1} [input.compareVersion]
 * @param {'error'|'collect'} [input.outOfRange]
 *        What to do with point writes whose key is outside the interval.
 */
export class MigrationReplay {
  constructor(input = {}) {
    if (!input.interval) {
      throw new TypeError('MigrationReplay requires { interval: { start, end, split } }');
    }
    this.compareKey = input.compareKey ?? compareKeysDefault;
    this.compareVersion = input.compareVersion ?? compareVersionsDefault;
    this.outOfRange = input.outOfRange === 'collect' ? 'collect' : 'error';

    this.topology = buildTopology(input.interval, this.compareKey);

    this.operations = (input.operations ?? []).map((op, i) => normalizeOperation(op, i));
    const opVersions = this.operations.map((op) => op.version);
    this.versionStart = input.versionStart ?? (opVersions.length ? Math.min(...opVersions) : 1);
    this.logTip = opVersions.length ? Math.max(...opVersions) : this.versionStart;

    const received = input.received ?? {};
    /** @type {{left: {from:number,to:number}[], right: {from:number,to:number}[]}} */
    this.received = {
      left: normalizeLogRanges(received.left ?? []),
      right: normalizeLogRanges(received.right ?? []),
    };

    this.plan = this._buildPlan();
  }

  /**
   * Route every operation to its owning side and split cross-boundary range
   * deletes into per-side fragments. Each delete plan also lists the older
   * point writes (lower version) that each fragment physically covers.
   */
  _buildPlan() {
    /** @type {Record<'left'|'right', {puts: any[], deleteFragments: any[]}>} */
    const routes = {
      left: { puts: [], deleteFragments: [] },
      right: { puts: [], deleteFragments: [] },
    };
    /** @type {any[]} */
    const deletePlans = [];
    /** @type {any[]} */
    const unrouted = [];

    for (const op of this.operations) {
      if (op.kind === 'put') {
        const side = routeKeyToSide(op.key, this.topology, this.compareKey);
        if (side === null) {
          if (this.outOfRange === 'error') {
            throw new RangeError(
              `put at version ${op.version} key ${String(op.key)} is outside migrated interval ` +
                `[${String(this.topology.start)}, ${String(this.topology.end)})`
            );
          }
          unrouted.push(op);
          continue;
        }
        routes[side].puts.push(op);
      } else {
        const { crosses, fragments } = splitDeleteRange(
          { start: op.start, end: op.end },
          this.topology,
          this.compareKey
        );
        /** @type {any[]} */
        const fragmentPlans = [];
        for (const side of SIDES) {
          const fragmentRange = fragments[side];
          if (!fragmentRange) continue;
          const fragmentOp = {
            kind: 'deleteRange',
            version: op.version,
            start: fragmentRange.start,
            end: fragmentRange.end,
            side,
            sourceVersion: op.version,
          };
          routes[side].deleteFragments.push(fragmentOp);

          // "Each fragment covers the old point values on its side": enumerate
          // older (lower-version) point writes whose key lies in the fragment.
          const covers = this.operations
            .filter((p) => p.kind === 'put' && this.compareVersion(p.version, op.version) < 0)
            .filter((p) => keyInHalfOpenRange(p.key, fragmentRange, this.compareKey))
            .map((p) => ({ version: p.version, key: p.key, value: p.value }))
            .sort((a, b) => this.compareVersion(a.version, b.version));

          fragmentPlans.push({ side, range: { ...fragmentRange }, covers });
        }
        deletePlans.push({
          version: op.version,
          range: { start: op.start, end: op.end },
          crosses,
          fragments: fragmentPlans,
        });
      }
    }

    return { topology: this.topology, routes, deletePlans, unrouted };
  }

  /**
   * Replay the FULL global log at `version` (default: the latest known
   * operation version). This is the version-ordered oracle view; it does not
   * apply the publication gate.
   */
  replay(version = this.logTip) {
    return replayOperations(this.operations, {
      atVersion: version,
      compareVersion: this.compareVersion,
      compareKey: this.compareKey,
      normalize: false,
    });
  }

  /**
   * Replay one node's own routed stream: its owned point writes plus the
   * delete fragments intersecting its half. The union of both side views equals
   * the unified replay because ownership is a disjoint partition and the split
   * fragments are exact intersections.
   */
  replaySide(side, version = this.logTip) {
    if (side !== 'left' && side !== 'right') {
      throw new RangeError(`Unknown side ${String(side)}; expected 'left' or 'right'`);
    }
    const route = this.plan.routes[side];
    const sideOps = [...route.puts, ...route.deleteFragments];
    return replayOperations(sideOps, {
      atVersion: version,
      compareVersion: this.compareVersion,
      compareKey: this.compareKey,
      normalize: false,
    });
  }

  /**
   * Frontier readiness report over the known log domain
   * [versionStart, logTip].
   *
   * `highestCommonVersion` is the highest gap-free common prefix version;
   * `blockers` are the exact first-gap intervals on the bottleneck side(s).
   * Full per-side gap lists are in `sides`.
   */
  status() {
    return assessReadiness({
      coverage: this.received,
      versionStart: this.versionStart,
      versionEnd: this.logTip,
    });
  }

  /**
   * Reader entry point for a historical version `targetVersion`.
   *
   * Returns the version-ordered view (computed from the supplied complete log)
   * together with the publication decision: `published` is true exactly when
   * both sides have no missing interval in [versionStart, targetVersion].
   * When false, `blockers` lists every exact gap interval blocking this target.
   * `highestCommonVersion` is the current gap-free common watermark.
   */
  read(targetVersion) {
    if (typeof targetVersion !== 'number' || !Number.isSafeInteger(targetVersion)) {
      throw new TypeError(`read(targetVersion) requires a safe integer, got ${String(targetVersion)}`);
    }
    if (targetVersion < this.versionStart) {
      throw new RangeError(`target version ${targetVersion} is before log start ${this.versionStart}`);
    }
    if (targetVersion > this.logTip) {
      throw new RangeError(
        `target version ${targetVersion} is beyond the known log tip ${this.logTip}; ` +
          'historical reads must be within [versionStart, logTip]'
      );
    }
    const view = this.replay(targetVersion);
    const sideViews = {
      left: this.replaySide('left', targetVersion),
      right: this.replaySide('right', targetVersion),
    };
    const target = evaluateTarget({
      coverage: this.received,
      targetVersion,
      versionStart: this.versionStart,
    });
    const frontier = this.status();
    return {
      requestedVersion: targetVersion,
      published: target.publishable,
      highestCommonVersion: frontier.highestCommonVersion,
      commonPrefixEnd: frontier.commonPrefixEnd,
      blockers: target.blockers,
      targetReport: target.report,
      frontier,
      view,
      sideViews,
    };
  }

  /**
   * Read at the highest version that is gap-free on both sides. When no
   * version in the domain is jointly covered, falls back to a gated read at
   * `versionStart` so the caller still receives exact prefix blockers.
   */
  readHighest() {
    const frontier = this.status();
    const target = frontier.highestCommonVersion ?? this.versionStart;
    return this.read(target);
  }
}

/**
 * Factory shorthand for `new MigrationReplay(input)`.
 * @param {ConstructorParameters<typeof MigrationReplay>[0]} input
 */
export function createMigrationReplay(input) {
  return new MigrationReplay(input);
}
