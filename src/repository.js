import { randomId, sha256Canonical } from './canonical.js';
import { CHUNK_PROFILE_FORMAT, createQueryProof, rootDigestForParts } from './proof.js';
import {
  aggregateFromValues,
  concatStates,
  emptyState,
  normalizeIntegers,
  stateToDTO,
  stateToSummary,
} from './summary.js';

export const DEFAULT_CHUNK_SIZE = 8;
export const ORIENTATIONS = Object.freeze(['forward', 'reverse']);

function clonePart(part) {
  return { chunk: part.chunk, orientation: part.orientation };
}

function freezePart(part) {
  return Object.freeze(clonePart(part));
}

function flipOrientation(orientation) {
  if (orientation === 'forward') return 'reverse';
  if (orientation === 'reverse') return 'forward';
  throw new TypeError(`invalid orientation: ${String(orientation)}`);
}

function assertPosition(value, length, fieldName = 'position', { inclusiveEnd = true } = {}) {
  if (!Number.isInteger(value) || value < 0 || value > length + (inclusiveEnd ? 0 : -1)) {
    throw new RangeError(`${fieldName} must be an integer in [0, ${length}]`);
  }
}

/**
 * In-memory, content-addressed chunk version repository.
 *
 * Versions are immutable ordered part lists. A part references a chunk
 * checksum and an orientation. Reversing a spliced segment reverses both the
 * part order and every referenced chunk orientation; chunk payloads remain
 * shared.
 */
export class Repository {
  constructor(options = {}) {
    this.chunkSize = options.chunkSize ?? DEFAULT_CHUNK_SIZE;
    if (!Number.isInteger(this.chunkSize) || this.chunkSize < 1) {
      throw new RangeError('chunkSize must be a positive integer');
    }
    /** @type {Map<string, object>} checksum -> internal chunk record */
    this._chunks = new Map();
    /** @type {Map<string, object>} version id -> version record */
    this._versions = new Map();
    /** @type {Map<string, object>} segment id -> segment record */
    this._segments = new Map();
  }

  // -------------------------------------------------------------------------
  // Chunks
  // -------------------------------------------------------------------------

  addChunk(values) {
    const integers = normalizeIntegers(values);
    if (integers.length === 0) {
      throw new RangeError('a chunk must contain at least one sample');
    }

    const samplesDigest = sha256Canonical({
      format: 'integer-samples/v1',
      values: integers.map((value) => value.toString(10)),
    });
    const forward = aggregateFromValues(integers);
    const reverse = aggregateFromValues([...integers].reverse());

    // The profile contains the directional fold states needed to verify both
    // orientations without shipping raw samples in a query credential.
    const profile = {
      format: CHUNK_PROFILE_FORMAT,
      samplesDigest,
      length: integers.length,
      forward: stateToDTO(forward),
      reverse: stateToDTO(reverse),
    };
    const checksum = sha256Canonical(profile);

    const existing = this._chunks.get(checksum);
    if (existing) return this._publicChunk(existing);

    const summary = Object.freeze({ ...profile, checksum });
    const record = {
      checksum,
      samplesDigest,
      length: integers.length,
      values: integers,
      forward,
      reverse,
      summary,
    };
    this._chunks.set(checksum, record);
    return this._publicChunk(record);
  }

  _publicChunk(record) {
    return Object.freeze({
      checksum: record.checksum,
      samplesDigest: record.samplesDigest,
      length: record.length,
      summary: record.summary,
    });
  }

  getChunk(checksum) {
    const record = this._chunks.get(checksum);
    if (!record) throw new Error(`unknown chunk checksum: ${checksum}`);
    return this._publicChunk(record);
  }

  publicChunkChecksums(versionId = null) {
    if (versionId === null) return [...this._chunks.keys()].sort();
    const version = this.getVersion(versionId);
    return [...new Set(version.parts.map((part) => part.chunk))].sort();
  }

  _requireChunk(checksum) {
    const record = this._chunks.get(checksum);
    if (!record) throw new Error(`version references unknown chunk checksum: ${checksum}`);
    return record;
  }

  _partsFromValues(values, chunkSize) {
    const integers = normalizeIntegers(values);
    const size = chunkSize ?? this.chunkSize;
    if (!Number.isInteger(size) || size < 1) throw new RangeError('chunkSize must be a positive integer');
    const parts = [];
    for (let offset = 0; offset < integers.length; offset += size) {
      const chunk = this.addChunk(integers.slice(offset, offset + size));
      parts.push({ chunk: chunk.checksum, orientation: 'forward' });
    }
    return parts;
  }

  // -------------------------------------------------------------------------
  // Versions and segments
  // -------------------------------------------------------------------------

  createVersion(values, options = {}) {
    const parts = this._partsFromValues(values, options.chunkSize);
    return this._createVersion(parts, options.id);
  }

  createSegment(values, options = {}) {
    const parts = this._partsFromValues(values, options.chunkSize);
    return this._registerSegment({
      id: options.id,
      kind: 'literal',
      sourceVersionId: null,
      start: 0,
      end: parts.reduce((sum, part) => sum + this._requireChunk(part.chunk).length, 0),
      parts,
    });
  }

  _createVersion(parts, id) {
    const normalizedParts = Array.isArray(parts) ? parts.map(freezePart) : [];
    Object.freeze(normalizedParts);
    for (const part of normalizedParts) {
      this._requireChunk(part.chunk);
      if (!ORIENTATIONS.includes(part.orientation)) {
        throw new TypeError(`invalid part orientation: ${part.orientation}`);
      }
    }

    const versionId = id ?? randomId('v');
    if (this._versions.has(versionId)) {
      throw new Error(`version id already exists: ${versionId}`);
    }

    const length = normalizedParts.reduce((total, part) => {
      return total + this._requireChunk(part.chunk).length;
    }, 0);
    const rootDigest = rootDigestForParts(normalizedParts);
    const version = Object.freeze({
      id: versionId,
      rootDigest,
      length,
      parts: normalizedParts,
    });
    this._versions.set(versionId, version);
    return version;
  }

  getVersion(versionId) {
    const version = this._versions.get(versionId);
    if (!version) throw new Error(`unknown version id: ${versionId}`);
    return version;
  }

  /** Return the logical integer sequence after applying all part orientations. */
  getLogicalValues(versionId) {
    return this._logicalParts(this.getVersion(versionId).parts);
  }

  /** Return the logical integer sequence represented by a registered segment. */
  getSegmentLogicalValues(segmentId) {
    return this._logicalParts(this.getSegment(segmentId).parts);
  }

  _logicalParts(parts) {
    const values = [];
    for (const part of parts) {
      const record = this._requireChunk(part.chunk);
      if (part.orientation === 'reverse') {
        for (let index = record.values.length - 1; index >= 0; index -= 1) {
          values.push(record.values[index]);
        }
      } else {
        values.push(...record.values);
      }
    }
    return values;
  }

  listVersions() {
    return [...this._versions.values()];
  }

  getSegment(segmentId) {
    const segment = this._segments.get(segmentId);
    if (!segment) throw new Error(`unknown segment id: ${segmentId}`);
    return segment;
  }

  listSegments() {
    return [...this._segments.values()];
  }

  _registerSegment(data) {
    const segmentId = data.id ?? randomId('seg');
    if (this._segments.has(segmentId)) {
      throw new Error(`segment id already exists: ${segmentId}`);
    }
    const parts = data.parts.map(freezePart);
    Object.freeze(parts);
    for (const part of parts) this._requireChunk(part.chunk);
    const segment = Object.freeze({
      id: segmentId,
      kind: data.kind ?? 'cut',
      sourceVersionId: data.sourceVersionId ?? null,
      start: data.start ?? 0,
      end: data.end ?? 0,
      length: data.end - (data.start ?? 0),
      rootDigest: rootDigestForParts(parts),
      parts,
    });
    this._segments.set(segmentId, segment);
    return segment;
  }

  _partsLength(parts) {
    return parts.reduce((total, part) => total + this._requireChunk(part.chunk).length, 0);
  }

  /**
   * Return a part list with a logical boundary at `offset`.
   * If the offset lies inside an oriented chunk, that chunk is split into two
   * new content-addressed forward chunks. The returned boundaryIndex is the
   * insertion index in the returned part array.
   */
  splitPartsAt(parts, offset) {
    if (!Number.isInteger(offset) || offset < 0) {
      throw new RangeError('split offset must be a non-negative integer');
    }
    const total = this._partsLength(parts);
    if (offset > total) throw new RangeError(`split offset ${offset} is beyond length ${total}`);

    const result = [];
    let consumed = 0;

    for (let index = 0; index < parts.length; index += 1) {
      const part = parts[index];
      const record = this._requireChunk(part.chunk);
      const chunkLength = record.length;

      if (offset === consumed) {
        return {
          parts: [...result, ...parts.slice(index).map(clonePart)],
          boundaryIndex: result.length,
        };
      }

      if (offset === consumed + chunkLength) {
        result.push(clonePart(part));
        consumed += chunkLength;
        continue;
      }

      if (offset > consumed && offset < consumed + chunkLength) {
        const localOffset = offset - consumed;
        const logicalValues = part.orientation === 'reverse'
          ? [...record.values].reverse()
          : record.values;
        const left = this.addChunk(logicalValues.slice(0, localOffset));
        const right = this.addChunk(logicalValues.slice(localOffset));

        const boundaryIndex = result.length + 1;
        result.push({ chunk: left.checksum, orientation: 'forward' });
        result.push({ chunk: right.checksum, orientation: 'forward' });

        return {
          parts: [...result, ...parts.slice(index + 1).map(clonePart)],
          boundaryIndex,
        };
      }

      // This whole part lies before the requested boundary.
      result.push(clonePart(part));
      consumed += chunkLength;
    }

    return {
      parts: parts.map(clonePart),
      boundaryIndex: parts.length,
    };
  }

  /**
   * Cut a half-open logical range [start, end) from a version. The source
   * version is never mutated. Returns the registered segment and the part
   * list for a new version with that range removed.
   */
  cutSegment(versionId, start, end, options = {}) {
    const version = this.getVersion(versionId);
    assertPosition(start, version.length, 'start');
    assertPosition(end, version.length, 'end');
    if (start >= end) throw new RangeError('cut range must be non-empty (start < end)');

    const atStart = this.splitPartsAt(version.parts, start);
    const atEnd = this.splitPartsAt(atStart.parts, end);

    const rangeParts = atEnd.parts.slice(atStart.boundaryIndex, atEnd.boundaryIndex).map(clonePart);
    const remainingParts = [
      ...atEnd.parts.slice(0, atStart.boundaryIndex),
      ...atEnd.parts.slice(atEnd.boundaryIndex),
    ].map(clonePart);

    const segment = this._registerSegment({
      id: options.segmentId ?? options.id,
      kind: 'cut',
      sourceVersionId: version.id,
      start,
      end,
      parts: rangeParts,
    });

    return { segment, remainingParts };
  }

  /** Cut a range and create the immutable version left after removal. */
  cutVersion(versionId, start, end, options = {}) {
    const { segment, remainingParts } = this.cutSegment(versionId, start, end, options);
    const version = this._createVersion(remainingParts, options.versionId ?? options.id);
    return { version, segment };
  }

  /** Insert raw integer samples at a logical position. */
  insertValues(versionId, index, values, options = {}) {
    const version = this.getVersion(versionId);
    assertPosition(index, version.length, 'insertion index');
    const integers = normalizeIntegers(values);
    if (integers.length === 0) return version;

    const split = this.splitPartsAt(version.parts, index);
    const insertedParts = this._partsFromValues(integers, options.chunkSize);
    const parts = [
      ...split.parts.slice(0, split.boundaryIndex),
      ...insertedParts,
      ...split.parts.slice(split.boundaryIndex),
    ];
    return this._createVersion(parts, options.id);
  }

  /** Splice a registered segment into a version at a logical position. */
  spliceSegment(targetVersionId, position, segmentId, options = {}) {
    const orientation = options.orientation ?? 'forward';
    if (!ORIENTATIONS.includes(orientation)) {
      throw new TypeError(`orientation must be one of ${ORIENTATIONS.join(', ')}`);
    }

    const target = this.getVersion(targetVersionId);
    const segment = this.getSegment(segmentId);
    assertPosition(position, target.length, 'splice position');

    const split = this.splitPartsAt(target.parts, position);
    let segmentParts = segment.parts.map(clonePart);
    if (orientation === 'reverse') {
      segmentParts = segmentParts.reverse().map((part) => ({
        chunk: part.chunk,
        orientation: flipOrientation(part.orientation),
      }));
    }

    const parts = [
      ...split.parts.slice(0, split.boundaryIndex),
      ...segmentParts,
      ...split.parts.slice(split.boundaryIndex),
    ];
    return this._createVersion(parts, options.id);
  }

  /**
   * Convenience workflow: cut [start,end) from source, create the source
   * version with the cut removed, and splice the segment (optionally reversed)
   * into target at `at`.
   */
  moveSegment(options) {
    const {
      sourceVersionId,
      start,
      end,
      targetVersionId,
      at,
      orientation = 'forward',
      cutVersionId,
      newTargetVersionId,
      segmentId,
    } = options;

    const cut = this.cutVersion(sourceVersionId, start, end, {
      segmentId,
      versionId: cutVersionId,
    });
    const targetVersion = this.spliceSegment(targetVersionId, at, cut.segment.id, {
      orientation,
      id: newTargetVersionId,
    });
    return {
      cutVersion: cut.version,
      segment: cut.segment,
      targetVersion,
    };
  }

  // -------------------------------------------------------------------------
  // Queries and credentials
  // -------------------------------------------------------------------------

  _buildQuery(subject, rootDigest, parts) {
    let state = emptyState();
    const traversal = [];

    parts.forEach((part, position) => {
      const record = this._requireChunk(part.chunk);
      const partState = part.orientation === 'reverse' ? record.reverse : record.forward;
      state = concatStates(state, partState);
      traversal.push({
        position,
        orientation: part.orientation,
        chunkChecksum: record.checksum,
        chunkSummary: record.summary,
      });
    });

    const summary = stateToSummary(state);
    const proof = createQueryProof({ subject, rootDigest, traversal, summary });
    return { summary, proof };
  }

  queryVersion(versionId) {
    const version = this.getVersion(versionId);
    const query = this._buildQuery(
      { kind: 'version', id: version.id },
      version.rootDigest,
      version.parts,
    );
    return { version, ...query };
  }

  querySegment(segmentId) {
    const segment = this.getSegment(segmentId);
    const query = this._buildQuery(
      { kind: 'segment', id: segment.id },
      segment.rootDigest,
      segment.parts,
    );
    return { segment, ...query };
  }

  /** Convenience anchors for the local repository; external verifier uses published values. */
  anchors(versionId = null) {
    return {
      rootDigest: versionId ? this.getVersion(versionId).rootDigest : null,
      chunkChecksums: this.publicChunkChecksums(versionId),
    };
  }
}
