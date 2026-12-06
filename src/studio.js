/**
 * Studio: the privacy-aware annotation publishing core.
 *
 * Domain model (all data is synthetic and in-memory):
 *
 *   Studio
 *    ├─ readers: Map<id, { id, groups[], roles[] }>
 *    ├─ annotations: Map<id, Annotation>
 *    │    Annotation = {
 *    │      id, author, kind: "annotation" | "reply",
 *    │      parentId (replies), derivedFrom (splits),
 *    │      currentAudience: string[],        // live ACL (auth changes mutate it)
 *    │      versions: [ AnnotationVersion ]   // immutable-ish version history
 *    │    }
 *    │    AnnotationVersion = {
 *    │      version, text (Unicode code points),
 *    │      audience: string[],               // policy snapshot of this version
 *    │      ops: [ SegmentOp ]
 *    │    }
 *    │    SegmentOp =
 *    │      { id, type:"acl",   start, end, audience }          // per-char grant
 *    │      { id, type:"quote", start, end, source: SourceRef } // copied chars + provenance
 *    │    SourceRef = { annotationId, version, start, end }
 *    └─ segmentPolicy: Map<rangeKey, audience[]>  // current per-segment auth overrides
 *
 * Rules implemented here:
 *  - Ordinary replies inherit the INTERSECTION of the parent chain's current
 *    audiences (a reply can only narrow).
 *  - Quoted characters are additionally checked against every source character
 *    constraint (source annotation chain + covering acl segment policies).
 *  - Every access decision uses CURRENT authorization state; citation links to
 *    old versions are therefore re-checked at render/resolve time.
 *  - Readers with the `auditor` role may traverse the full provenance chain.
 *  - Splitting preserves quote provenance, so copied characters cannot gain
 *    visibility by being moved into a new, broadly-audienceed annotation.
 */

import {
  AUDITOR_ROLE,
  evaluateConstraint,
  intersectAudiences,
  isAuditor,
  normalizeAudience,
  principalIds,
} from "./acl.js";
import { buildCitationHref, citationKey, normalizeSourceRef, parseCitationHref } from "./citation.js";
import { PrivacyStudioError, notFound, validationError } from "./errors.js";
import { charLength, sliceChars } from "./text.js";

const rangeKey = (annotationId, version, start, end) =>
  `${annotationId}|v${version}|${start}-${end}`;

function unionAudience(current, added) {
  return [...new Set([...(current ?? []), ...(added ?? [])])].sort();
}

function dedupeReasons(reasons) {
  const seen = new Set();
  const out = [];
  for (const reason of reasons) {
    const key = JSON.stringify(reason);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(reason);
    }
  }
  return out;
}

export class Studio {
  constructor() {
    this.readers = new Map();
    this.annotations = new Map();
    this.segmentPolicy = new Map();
    this.authLog = [];
    this.eventSeq = 0;
    this.annSeq = 0;
  }

  // ---------------------------------------------------------------- readers

  addReader(reader) {
    if (!reader || reader.id == null || String(reader.id).length === 0) {
      throw validationError("a reader requires a non-empty id");
    }
    const normalized = {
      id: String(reader.id),
      groups: [...new Set((reader.groups ?? []).map((g) => String(g)))],
      roles: [...new Set((reader.roles ?? []).map((r) => String(r)))],
    };
    this.readers.set(normalized.id, normalized);
    return normalized;
  }

  addReaders(readers) {
    for (const reader of readers ?? []) this.addReader(reader);
    return this;
  }

  /** Unknown ids are still valid principals (they match audience lists that name them). */
  getReader(readerId) {
    const id = String(readerId);
    return this.readers.get(id) ?? { id, groups: [], roles: [] };
  }

  // ------------------------------------------------------------- annotations

  _requireAnnotation(annotationId) {
    const id = String(annotationId);
    const ann = this.annotations.get(id);
    if (!ann) throw notFound(`annotation not found: ${id}`, { annotationId: id });
    return ann;
  }

  getAnnotation(annotationId) {
    return this._requireAnnotation(annotationId);
  }

  listAnnotations() {
    return [...this.annotations.values()];
  }

  _getVersionRecord(ann, version = null) {
    if (version == null) return ann.versions[ann.versions.length - 1];
    const wanted = Number(version);
    const found = ann.versions.find((v) => v.version === wanted);
    if (!found) {
      throw notFound(`annotation ${ann.id} has no version ${wanted}`, {
        annotationId: ann.id,
        version: wanted,
        available: ann.versions.map((v) => v.version),
      });
    }
    return found;
  }

  getVersion(annotationId, version = null) {
    return this._getVersionRecord(this._requireAnnotation(annotationId), version);
  }

  // --------------------------------------------------------- segment ops

  _normalizeOps(annId, versionNumber, text, rawOps, resolveSources) {
    const length = charLength(text);
    return (rawOps ?? []).map((raw, index) => {
      if (!raw || typeof raw !== "object") {
        throw validationError(`segment op #${index} is not an object`, { annId, version: versionNumber });
      }
      const type = raw.type ?? raw.kind;
      const start = Number(raw.start);
      const end = Number(raw.end);
      if (
        !Number.isInteger(start) ||
        !Number.isInteger(end) ||
        start < 0 ||
        end <= start ||
        end > length
      ) {
        throw validationError(
          `invalid character range [${raw.start}, ${raw.end}) for ${annId} v${versionNumber} ` +
            `(text has ${length} code points)`,
          { annId, version: versionNumber, start: raw.start, end: raw.end, textLength: length },
        );
      }
      const id = `${annId}#v${versionNumber}#op${index}`;

      if (type === "acl") {
        const audience = normalizeAudience(raw.audience);
        if (!audience) {
          throw validationError(`acl segment ${id} requires a non-empty audience`, { opId: id });
        }
        return { id, type: "acl", start, end, audience };
      }

      if (type === "quote") {
        const sourceRaw = raw.source;
        if (!sourceRaw || sourceRaw.annotationId == null) {
          throw validationError(`quote segment ${id} requires { source: { annotationId, version, start, end } }`, {
            opId: id,
          });
        }
        let source;
        if (resolveSources) {
          const sourceAnn = this.annotations.get(String(sourceRaw.annotationId));
          if (!sourceAnn) {
            throw notFound(`quote source annotation not found: ${sourceRaw.annotationId}`, {
              opId: id,
              source: sourceRaw,
            });
          }
          const sourceVersionNo =
            sourceRaw.version ?? sourceAnn.versions[sourceAnn.versions.length - 1].version;
          const sourceVersion = this._getVersionRecord(sourceAnn, sourceVersionNo);
          const sourceLength = charLength(sourceVersion.text);
          const ss = Number(sourceRaw.start ?? 0);
          const se = Number(sourceRaw.end ?? sourceLength);
          if (!Number.isInteger(ss) || !Number.isInteger(se) || ss < 0 || se <= ss || se > sourceLength) {
            throw validationError(
              `quote source range [${sourceRaw.start}, ${sourceRaw.end}) invalid for ` +
                `${sourceAnn.id} v${sourceVersion.version} (${sourceLength} code points)`,
              { opId: id, source: sourceRaw },
            );
          }
          const targetSlice = sliceChars(text, start, end);
          const sourceSlice = sliceChars(sourceVersion.text, ss, se);
          if (targetSlice !== sourceSlice) {
            throw validationError(
              `quote segment ${id} copies ${annId} v${versionNumber} [${start},${end}) but the ` +
                `source ${sourceAnn.id} v${sourceVersion.version} [${ss},${se}) has different text`,
              {
                opId: id,
                targetText: targetSlice,
                sourceText: sourceSlice,
              },
            );
          }
          source = {
            annotationId: sourceAnn.id,
            version: sourceVersion.version,
            start: ss,
            end: se,
          };
        } else {
          source = {
            annotationId: String(sourceRaw.annotationId),
            version: sourceRaw.version == null ? null : Number(sourceRaw.version),
            start: sourceRaw.start == null ? null : Number(sourceRaw.start),
            end: sourceRaw.end == null ? null : Number(sourceRaw.end),
          };
        }
        return { id, type: "quote", start, end, source };
      }

      throw validationError(`unknown segment op type "${type}" (expected "acl" or "quote")`, {
        op: raw,
      });
    });
  }

  _addVersion(ann, versionSpec, { resolveSources = true } = {}) {
    const rawVersion = versionSpec.version;
    const versionNumber =
      rawVersion == null ? ann.versions.length + 1 : Number(rawVersion);
    if (!Number.isInteger(versionNumber) || versionNumber < 1) {
      throw validationError("version number must be a positive integer", { version: rawVersion });
    }
    if (ann.versions.some((v) => v.version === versionNumber)) {
      throw validationError(`annotation ${ann.id} already has version ${versionNumber}`, {
        annotationId: ann.id,
        version,
      });
    }
    const text = String(versionSpec.text ?? "");
    const ops = this._normalizeOps(ann.id, versionNumber, text, versionSpec.ops, resolveSources);

    let audience;
    if (versionSpec.audience == null) {
      audience = ann.currentAudience ? [...ann.currentAudience] : [];
    } else {
      audience = normalizeAudience(versionSpec.audience) ?? [];
    }

    const version = {
      version: versionNumber,
      text,
      audience,
      ops,
      createdAtSeq: ++this.eventSeq,
    };
    ann.versions.push(version);
    ann.versions.sort((a, b) => a.version - b.version);
    ann.currentAudience = [...audience];
    return version;
  }

  // ------------------------------------------------------------- publishing

  /**
   * Publish a versioned annotation (or a reply when `spec.kind === "reply"`).
   * For ordinary replies use {@link publishReply}, which computes the
   * intersection inheritance automatically.
   */
  createAnnotation(spec = {}, options = {}) {
    if (!spec || typeof spec !== "object") throw validationError("annotation spec must be an object");
    const resolveSources = options.resolveSources !== false;
    const id = spec.id != null && String(spec.id).length > 0 ? String(spec.id) : `ann-${++this.annSeq}`;
    if (this.annotations.has(id)) {
      throw validationError(`annotation id already exists: ${id}`, { annotationId: id });
    }
    const kind = spec.kind ?? "annotation";
    if (!["annotation", "reply"].includes(kind)) {
      throw validationError(`unknown annotation kind "${kind}"`);
    }
    let parentId = spec.parentId == null ? null : String(spec.parentId);
    if (kind === "reply") {
      if (!parentId) throw validationError("a reply requires parentId");
      this._requireAnnotation(parentId);
    } else if (parentId) {
      this._requireAnnotation(parentId);
    }
    const derivedFrom = spec.derivedFrom
      ? {
          annotationId: String(spec.derivedFrom.annotationId),
          version: Number(spec.derivedFrom.version),
        }
      : null;
    if (derivedFrom) this._requireAnnotation(derivedFrom.annotationId);

    const ann = {
      id,
      author: spec.author ?? "anonymous",
      kind,
      parentId,
      parentVersion: spec.parentVersion == null ? null : Number(spec.parentVersion),
      derivedFrom,
      versions: [],
      currentAudience: [],
      createdAtSeq: ++this.eventSeq,
    };
    this.annotations.set(id, ann);

    const versionSpecs = Array.isArray(spec.versions)
      ? spec.versions
      : [{ version: spec.version ?? 1, text: spec.text ?? "", audience: spec.audience, ops: spec.ops ?? [] }];

    if (versionSpecs.length === 0) {
      this._addVersion(ann, { text: "", audience: spec.audience ?? [] }, { resolveSources });
    } else {
      for (const versionSpec of versionSpecs) {
        this._addVersion(ann, versionSpec, { resolveSources });
      }
    }
    return ann;
  }

  /** Append a new immutable-ish version; omitted audience keeps the current policy. */
  appendVersion(annotationId, versionSpec = {}) {
    const ann = this._requireAnnotation(annotationId);
    return this._addVersion(ann, versionSpec);
  }

  /**
   * Publish an ordinary reply. Its effective audience is the intersection of
   * the author-declared ceiling (if any) and the parent chain's CURRENT
   * effective audience, so a reply can never widen the parent's visibility.
   */
  publishReply(spec = {}) {
    if (spec.parentId == null) throw validationError("publishReply requires parentId");
    const parent = this._requireAnnotation(spec.parentId);
    const parentEffective = this.effectiveAudience(parent.id);
    const declared = normalizeAudience(spec.audience);
    const audience =
      declared == null ? [...parentEffective] : intersectAudiences(declared, parentEffective);
    return this.createAnnotation({
      ...spec,
      kind: "reply",
      audience,
      parentId: parent.id,
      parentVersion: spec.parentVersion ?? parent.versions[parent.versions.length - 1].version,
    });
  }

  /**
   * Split character ranges of an existing version into new annotations.
   *
   * Independently written ranges become ordinary new annotations with their
   * own audience. Ranges carrying quote ops keep those source references
   * (offset-remapped), so the copied characters remain bound to every source
   * authorization constraint — splitting never widens them. Segment acl ops
   * are carried with their current effective audience.
   *
   * Piece ranges must be inside the version, non-empty and pairwise disjoint,
   * and must not cut through a segment operation boundary.
   */
  splitAnnotation(spec = {}) {
    const source = this._requireAnnotation(spec.annotationId);
    const sourceVersion = this._getVersionRecord(
      source,
      spec.version ?? source.versions[source.versions.length - 1].version,
    );
    const pieces = spec.pieces ?? [];
    if (!Array.isArray(pieces) || pieces.length === 0) {
      throw validationError("splitAnnotation requires a non-empty pieces array");
    }
    const textLength = charLength(sourceVersion.text);
    const ranges = pieces.map((piece, index) => {
      const start = Number(piece.start);
      const end = Number(piece.end);
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > textLength) {
        throw validationError(`split piece #${index} has invalid range [${piece.start},${piece.end}]`, {
          annotationId: source.id,
          version: sourceVersion.version,
          textLength,
        });
      }
      return { start, end };
    });
    const ordered = [...ranges].sort((a, b) => a.start - b.start || a.end - b.end);
    for (let i = 1; i < ordered.length; i += 1) {
      if (ordered[i].start < ordered[i - 1].end) {
        throw validationError("split pieces must be disjoint", { ranges });
      }
    }

    const created = [];
    pieces.forEach((piece, index) => {
      const { start, end } = ranges[index];
      const pieceText = sliceChars(sourceVersion.text, start, end);
      const carriedOps = [];
      for (const op of sourceVersion.ops) {
        const contained = op.start >= start && op.end <= end;
        const overlaps = op.start < end && op.end > start;
        if (!contained && overlaps) {
          throw validationError(
            `split piece [${start},${end}) cuts through segment op ${op.id} [${op.start},${op.end}); ` +
              "split along segment boundaries or split the segment together",
            { piece: { start, end }, op: { id: op.id, start: op.start, end: op.end, type: op.type } },
          );
        }
        if (!contained) continue;
        if (op.type === "acl") {
          const key = rangeKey(source.id, sourceVersion.version, op.start, op.end);
          const effective = this.segmentPolicy.get(key) ?? op.audience;
          carriedOps.push({
            type: "acl",
            start: op.start - start,
            end: op.end - start,
            audience: [...effective],
          });
        } else {
          carriedOps.push({
            type: "quote",
            start: op.start - start,
            end: op.end - start,
            source: { ...op.source },
          });
        }
      }

      const pieceAudience =
        normalizeAudience(piece.audience ?? spec.audience) ?? [...source.currentAudience];
      const newAnnotation = this.createAnnotation({
        id: piece.id ?? (spec.idPrefix ? `${spec.idPrefix}-${index + 1}` : undefined),
        author: piece.author ?? spec.author ?? source.author,
        text: pieceText,
        audience: pieceAudience,
        ops: carriedOps,
        derivedFrom: { annotationId: source.id, version: sourceVersion.version },
      });
      created.push(newAnnotation);
    });
    return created;
  }

  // -------------------------------------------------------- auth changes

  _normalizeAuthChange(change) {
    if (!change || typeof change !== "object") throw validationError("auth change must be an object");
    const type = change.type ?? change.op;
    if (!["grant", "revoke", "set"].includes(type)) {
      throw validationError(`auth change type must be grant|revoke|set, got "${type}"`);
    }
    let target = change.target;
    if (!target) {
      if (change.segment) {
        target = { kind: "segment", ...change.segment };
      } else if (change.annotationId != null) {
        target = { kind: "annotation", annotationId: change.annotationId };
      }
    }
    if (!target || typeof target !== "object") {
      throw validationError("auth change requires target (annotation or segment)");
    }

    // Segment targets carry an annotationId too, so classify by kind/shape FIRST.
    if (target.kind === "segment" || (target.version != null && target.start != null && target.end != null)) {
      const annotationId = String(target.annotationId);
      const version = Number(target.version);
      const start = Number(target.start);
      const end = Number(target.end);
      if (target.annotationId == null || !Number.isInteger(version) || !Number.isInteger(start) || !Number.isInteger(end) || end <= start) {
        throw validationError("segment auth target requires { annotationId, version, start, end }");
      }
      return {
        type,
        target: { kind: "segment", annotationId, version, start, end },
        subjects: normalizeAudience(change.subjects),
        audience: normalizeAudience(change.audience),
        note: change.note ?? null,
      };
    }

    if (target.kind === "annotation" || target.annotationId != null || target.id != null) {
      return {
        type,
        target: { kind: "annotation", annotationId: String(target.annotationId ?? target.id) },
        subjects: normalizeAudience(change.subjects),
        audience: normalizeAudience(change.audience),
        note: change.note ?? null,
      };
    }
    throw validationError(`unknown auth target kind "${target.kind}"`);
  }

  /** Apply a grant / revoke / set authorization change against CURRENT state. */
  applyAuthChange(change) {
    const normalized = this._normalizeAuthChange(change);
    if (normalized.type !== "set" && !normalized.subjects) {
      throw validationError(`${normalized.type} auth change requires non-empty subjects`);
    }
    if (normalized.type === "set" && !normalized.audience) {
      throw validationError("set auth change requires non-empty audience");
    }
    const record = { seq: ++this.eventSeq, ...normalized };
    this.authLog.push(record);

    const { target } = normalized;
    if (target.kind === "annotation") {
      const ann = this._requireAnnotation(target.annotationId);
      if (normalized.type === "grant") {
        ann.currentAudience = unionAudience(ann.currentAudience, normalized.subjects);
      } else if (normalized.type === "revoke") {
        ann.currentAudience = ann.currentAudience.filter((p) => !normalized.subjects.includes(p));
      } else {
        ann.currentAudience = [...normalized.audience];
      }
      return record;
    }

    const key = rangeKey(target.annotationId, target.version, target.start, target.end);
    const ann = this._requireAnnotation(target.annotationId);
    const version = this._getVersionRecord(ann, target.version);
    const matchingOp = version.ops.find(
      (op) =>
        op.type === "acl" && op.start === target.start && op.end === target.end,
    );
    if (!matchingOp) {
      throw validationError(
        `segment auth change targets [${target.start},${target.end}) of ${target.annotationId} ` +
          `v${target.version}, which has no acl segment operation at that exact range`,
        { target },
      );
    }
    const current = this.segmentPolicy.get(key) ?? [...matchingOp.audience];
    let next;
    if (normalized.type === "grant") next = unionAudience(current, normalized.subjects);
    else if (normalized.type === "revoke") next = current.filter((p) => !normalized.subjects.includes(p));
    else next = [...normalized.audience];
    this.segmentPolicy.set(key, next);
    return record;
  }

  // ------------------------------------------------------------- access

  /** Annotation chain from this annotation up through reply parents. */
  _chain(ann) {
    const chain = [];
    const seen = new Set();
    let current = ann;
    while (current) {
      if (seen.has(current.id)) break;
      seen.add(current.id);
      chain.push(current);
      current = current.parentId ? this.annotations.get(current.parentId) ?? null : null;
    }
    return chain;
  }

  /**
   * Current effective audience of an annotation: intersection of the live
   * audiences of every node on its reply chain. This is the "visible crowd
   * intersection" rule, evaluated at decision time.
   */
  effectiveAudience(annotationId) {
    const ann = this._requireAnnotation(annotationId);
    return intersectAudiences(...this._chain(ann).map((node) => node.currentAudience));
  }

  /** Whole-annotation access for a reader (chain intersection + auditor role). */
  checkAnnotationAccess(annotationId, readerId) {
    const reader = this.getReader(readerId);
    if (isAuditor(reader)) return { allowed: true, audit: true, reasons: [] };
    const principals = principalIds(reader);
    const ann = this._requireAnnotation(annotationId);
    const reasons = [];
    for (const node of this._chain(ann)) {
      const reason = evaluateConstraint(node.currentAudience, principals, {
        kind: "chain-audience",
        annotationId: node.id,
        nodeKind: node.kind,
      });
      if (reason) reasons.push(reason);
    }
    return { allowed: reasons.length === 0, audit: false, reasons: dedupeReasons(reasons) };
  }

  /**
   * Access decision for ONE code point of a specific version:
   * annotation chain policy + every covering acl segment policy (current).
   */
  evaluateVersionChar(annotationId, versionNumber, index, readerId) {
    const reader = this.getReader(readerId);
    if (isAuditor(reader)) return { allowed: true, audit: true, reasons: [] };
    const principals = principalIds(reader);
    const ann = this._requireAnnotation(annotationId);
    const version = this._getVersionRecord(ann, versionNumber);
    const reasons = [];

    for (const node of this._chain(ann)) {
      const reason = evaluateConstraint(node.currentAudience, principals, {
        kind: "chain-audience",
        annotationId: node.id,
        nodeKind: node.kind,
      });
      if (reason) reasons.push(reason);
    }

    for (const op of version.ops) {
      if (op.type !== "acl" || index < op.start || index >= op.end) continue;
      const key = rangeKey(annotationId, version.version, op.start, op.end);
      const policy = this.segmentPolicy.get(key) ?? op.audience;
      const reason = evaluateConstraint(policy, principals, {
        kind: "segment-acl",
        annotationId,
        version: version.version,
        opId: op.id,
        start: op.start,
        end: op.end,
      });
      if (reason) reasons.push(reason);
    }
    return { allowed: reasons.length === 0, audit: false, reasons: dedupeReasons(reasons) };
  }

  /** Evaluate every code point of a pinned source range; aggregate runs. */
  evaluateSourceRange(refLike, readerId) {
    const ref = normalizeSourceRef(refLike);
    const ann = this._requireAnnotation(ref.annotationId);
    const version = this._getVersionRecord(ann, ref.version);
    const length = charLength(version.text);
    if (
      !Number.isInteger(ref.start) ||
      !Number.isInteger(ref.end) ||
      ref.start < 0 ||
      ref.end > length ||
      ref.start > ref.end
    ) {
      throw validationError(`source range out of bounds: ${citationKey(ref)} (text length ${length})`, {
        ref,
        textLength: length,
      });
    }

    const reader = this.getReader(readerId);
    const audit = isAuditor(reader);
    const charResults = [];
    const reasons = [];
    const allowedRuns = [];
    const deniedRuns = [];
    let runStart = null;
    let runAllowed = null;

    const flushRun = (end) => {
      if (runStart == null) return;
      (runAllowed ? allowedRuns : deniedRuns).push({ start: runStart, end });
      runStart = null;
    };

    for (let index = ref.start; index < ref.end; index += 1) {
      const result = this.evaluateVersionChar(ref.annotationId, version.version, index, readerId);
      charResults.push({ index, allowed: result.allowed, reasons: result.reasons });
      for (const reason of result.reasons) reasons.push(reason);
      if (runStart == null) {
        runStart = index;
        runAllowed = result.allowed;
      } else if (runAllowed !== result.allowed) {
        flushRun(index);
        runStart = index;
        runAllowed = result.allowed;
      }
    }
    flushRun(ref.end);

    return {
      ref,
      audit,
      allowed: audit || charResults.every((c) => c.allowed),
      reasons: dedupeReasons(reasons),
      charResults,
      visibleRanges: allowedRuns,
      redactedRanges: deniedRuns,
    };
  }

  /**
   * Re-check a citation link against CURRENT permissions and resolve it.
   * Accepts a source ref, a render citation object ({ source }), or a href.
   */
  resolveCitation(readerId, target) {
    let ref;
    if (typeof target === "string") {
      ref = parseCitationHref(target);
    } else if (target && target.source) {
      ref = normalizeSourceRef(target.source);
    } else {
      ref = normalizeSourceRef(target);
    }
    const evaluation = this.evaluateSourceRange(ref, readerId);
    const ann = this._requireAnnotation(ref.annotationId);
    const version = this._getVersionRecord(ann, ref.version);

    if (!evaluation.allowed) {
      return {
        allowed: false,
        audit: evaluation.audit,
        code: "ACCESS_DENIED",
        source: ref,
        denialReasons: evaluation.reasons,
        visibleRanges: evaluation.visibleRanges,
        redactedRanges: evaluation.redactedRanges,
      };
    }
    return {
      allowed: true,
      audit: evaluation.audit,
      code: "OK",
      source: ref,
      href: buildCitationHref(ref),
      quotedText: sliceChars(version.text, ref.start, ref.end),
      annotation: {
        id: ann.id,
        author: ann.author,
        kind: ann.kind,
        currentVersion: ann.versions[ann.versions.length - 1].version,
      },
      version: { version: version.version },
    };
  }

  /**
   * Follow provenance from a range (typically a citation span in a quoting
   * version) through quote ops to the original version.
   *
   * Auditors receive every node and its text; other readers receive structural
   * nodes with per-node current access flags and redacted text where denied.
   */
  traceProvenance(readerId, refLike) {
    const reader = this.getReader(readerId);
    const audit = isAuditor(reader);
    const initial = refLike ?? {};
    const startAnn = this._requireAnnotation(initial.annotationId);
    const startVersion = this._getVersionRecord(startAnn, initial.version ?? null);
    const textLength = charLength(startVersion.text);
    const initialRef = {
      annotationId: startAnn.id,
      version: startVersion.version,
      start: initial.start ?? 0,
      end: initial.end ?? textLength,
    };

    const chain = [];
    const visited = new Set();

    const visit = (ref) => {
      const key = citationKey(ref);
      if (visited.has(key)) {
        chain.push({
          annotationId: ref.annotationId,
          version: ref.version,
          range: { start: ref.start, end: ref.end },
          cycle: true,
          access: { allowed: false, audit, reasons: [{ kind: "provenance-cycle" }] },
          text: null,
          furtherSources: [],
        });
        return;
      }
      visited.add(key);

      const ann = this._requireAnnotation(ref.annotationId);
      const version = this._getVersionRecord(ann, ref.version);
      const evaluation = this.evaluateSourceRange(ref, readerId);
      const node = {
        annotationId: ann.id,
        author: ann.author,
        kind: ann.kind,
        version: version.version,
        range: { start: ref.start, end: ref.end },
        cycle: false,
        access: {
          allowed: evaluation.allowed,
          audit: evaluation.audit,
          reasons: evaluation.reasons,
        },
        text: evaluation.allowed ? sliceChars(version.text, ref.start, ref.end) : null,
        furtherSources: [],
      };
      chain.push(node);

      for (const op of version.ops) {
        if (op.type !== "quote") continue;
        const overlaps = ref.start < op.end && op.start < ref.end;
        if (!overlaps) continue;
        node.furtherSources.push(citationKey(op.source));
        visit(op.source);
      }
    };

    visit(initialRef);
    const root = chain[chain.length - 1];
    return { readerId: reader.id, audit, chain, root };
  }
}

/**
 * Resolve quote ops that were structurally normalized before all annotations
 * existed (declarative scenarios may list sources after the quoting annotation).
 * Pins omitted source versions to the source's latest version and enforces that
 * the copied characters are exactly the referenced source range.
 */
Studio.prototype._resolveDeferredQuotes = function resolveDeferredQuotes(annotations) {
  for (const ann of annotations) {
    for (const version of ann.versions) {
      for (const op of version.ops) {
        if (op.type !== "quote") continue;
        const raw = op.source;
        const sourceAnn = this.annotations.get(String(raw.annotationId));
        if (!sourceAnn) {
          throw notFound(`quote source annotation not found: ${raw.annotationId}`, {
            opId: op.id,
            source: raw,
          });
        }
        const sourceVersionNo = raw.version ?? sourceAnn.versions[sourceAnn.versions.length - 1].version;
        const sourceVersion = this._getVersionRecord(sourceAnn, sourceVersionNo);
        const sourceLength = charLength(sourceVersion.text);
        const ss = raw.start ?? 0;
        const se = raw.end ?? sourceLength;
        if (!Number.isInteger(ss) || !Number.isInteger(se) || ss < 0 || se <= ss || se > sourceLength) {
          throw validationError(
            `quote source range [${raw.start}, ${raw.end}) invalid for ${sourceAnn.id} ` +
              `v${sourceVersion.version} (${sourceLength} code points)`,
            { opId: op.id, source: raw },
          );
        }
        const targetSlice = sliceChars(version.text, op.start, op.end);
        const sourceSlice = sliceChars(sourceVersion.text, ss, se);
        if (targetSlice !== sourceSlice) {
          throw validationError(
            `quote segment ${op.id} copies ${ann.id} v${version.version} [${op.start},${op.end}) ` +
              `but the source ${sourceAnn.id} v${sourceVersion.version} [${ss},${se}) has different text`,
            { opId: op.id, targetText: targetSlice, sourceText: sourceSlice },
          );
        }
        op.source = { annotationId: sourceAnn.id, version: sourceVersion.version, start: ss, end: se };
      }
    }
  }
};

/**
 * Build a studio and optionally ingest a declarative scenario:
 *   { readers: [...], annotations: [...], authChanges: [...] }
 */
export function createStudio(input = {}) {
  const studio = new Studio();
  if (input.readers) studio.addReaders(input.readers);

  // Phase 1: create every annotation/version with structural op validation only,
  // so forward references between annotations are allowed.
  const created = [];
  for (const spec of input.annotations ?? []) {
    created.push(studio.createAnnotation(spec, { resolveSources: false }));
  }
  // Phase 2: resolve and truth-check all quote provenance now that all ids exist.
  studio._resolveDeferredQuotes(created);

  // Phase 3: apply the authorization-change ledger in declaration order.
  for (const change of input.authChanges ?? []) {
    studio.applyAuthChange(change);
  }
  return studio;
}

export { PrivacyStudioError, AUDITOR_ROLE };
