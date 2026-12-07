import { canonicalJSON, sha256Canonical } from './canonical.js';
import {
  TIE_RULE,
  concatStates,
  emptyState,
  stateFromDTO,
  stateToSummary,
  summaryToDTO,
} from './summary.js';

export const ROOT_FORMAT = 'version-root/v1';
export const PROOF_FORMAT = 'query-credential/v1';
export const CHUNK_PROFILE_FORMAT = 'integer-chunk-profile/v1';

export function rootDigestForParts(parts) {
  return sha256Canonical({
    format: ROOT_FORMAT,
    parts: parts.map((part) => ({
      checksum: part.chunk ?? part.checksum,
      orientation: part.orientation,
    })),
  });
}

export function createQueryProof({ subject, rootDigest, traversal, summary }) {
  return {
    format: PROOF_FORMAT,
    tieBreak: [...TIE_RULE],
    subject,
    rootDigest,
    result: summaryToDTO(summary),
    traversal,
  };
}

function normalizeChecksumSet(value) {
  if (value === undefined || value === null) return null;
  if (value instanceof Set) return new Set(value);
  if (value instanceof Map) return new Set([...value.keys()]);
  if (Array.isArray(value)) return new Set(value);
  if (typeof value === 'object') return new Set(Object.keys(value));
  return null;
}

function anchorChecksums(anchors) {
  if (!anchors || typeof anchors !== 'object') return null;
  const candidates = [
    anchors.chunkChecksums,
    anchors.blockChecksums,
    anchors.checksums,
    anchors.blocks,
  ];
  for (const candidate of candidates) {
    if (Array.isArray(candidate) && candidate.length > 0) return normalizeChecksumSet(candidate);
    if (candidate instanceof Set && candidate.size > 0) return new Set(candidate);
    if (candidate instanceof Map && candidate.size > 0) return new Set(candidate.keys());
    if (candidate && typeof candidate === 'object' && !Array.isArray(candidate)) {
      const keys = Object.keys(candidate);
      if (keys.length > 0) return new Set(keys);
    }
  }
  // An explicitly empty list is a valid anchor for an empty version.
  if (Array.isArray(anchors.chunkChecksums)) return new Set(anchors.chunkChecksums);
  if (anchors.chunkChecksums instanceof Set) return new Set(anchors.chunkChecksums);
  return null;
}

/**
 * Independently verify a query credential without accessing the repository.
 *
 * `anchors.rootDigest` is the published version root digest.
 * `anchors.chunkChecksums` is the published set/array of block checksums.
 *
 * The proof is checked in one pass: block profile checksums, root commitment,
 * fold recomputation, and equality with the claimed result.
 */
export function verifyQueryProof(proof, anchors = {}) {
  const errors = [];

  if (!proof || typeof proof !== 'object') {
    return { ok: false, errors: ['proof must be an object'], result: null, verifiedChunkCount: 0 };
  }
  if (proof.format !== PROOF_FORMAT) {
    errors.push(`unsupported proof format: ${String(proof.format)}`);
  }
  if (canonicalJSON(proof.tieBreak) !== canonicalJSON(TIE_RULE)) {
    errors.push('proof tie-break does not match earliest-start then shortest-length');
  }
  if (typeof proof.rootDigest !== 'string' || proof.rootDigest.length === 0) {
    errors.push('proof is missing rootDigest');
  }
  if (anchors.rootDigest && proof.rootDigest !== anchors.rootDigest) {
    errors.push('proof rootDigest does not match the published version root digest');
  }

  const trustedChecksums = anchorChecksums(anchors);
  if (trustedChecksums === null) {
    errors.push('anchors.chunkChecksums is required for independent block-checksum verification');
  }

  if (!Array.isArray(proof.traversal)) {
    errors.push('proof.traversal must be an array');
    return {
      ok: false,
      errors,
      result: null,
      recomputedResult: null,
      verifiedChunkCount: 0,
    };
  }

  const rootParts = [];
  let state = emptyState();
  let foldFailed = false;

  proof.traversal.forEach((item, index) => {
    const location = `traversal[${index}]`;
    if (!item || typeof item !== 'object') {
      errors.push(`${location} must be an object`);
      foldFailed = true;
      return;
    }

    const checksum = item.chunkChecksum;
    const orientation = item.orientation;
    if (typeof checksum !== 'string' || !/^[a-f0-9]{64}$/.test(checksum)) {
      errors.push(`${location} has an invalid chunkChecksum`);
      foldFailed = true;
    }
    if (orientation !== 'forward' && orientation !== 'reverse') {
      errors.push(`${location} has invalid orientation ${String(orientation)}`);
      foldFailed = true;
    }

    const profile = item.chunkSummary;
    if (!profile || typeof profile !== 'object') {
      errors.push(`${location} is missing chunkSummary`);
      foldFailed = true;
      return;
    }
    if (profile.format !== CHUNK_PROFILE_FORMAT) {
      errors.push(`${location} has an invalid chunk profile format`);
    }
    if (profile.checksum !== checksum) {
      errors.push(`${location}.chunkSummary.checksum does not match chunkChecksum`);
    }

    const { checksum: _includedChecksum, ...profileWithoutChecksum } = profile;
    const recomputedProfileChecksum = sha256Canonical(profileWithoutChecksum);
    if (checksum && recomputedProfileChecksum !== checksum) {
      errors.push(`${location} block checksum does not authenticate its chunk summary`);
    }
    if (trustedChecksums && checksum && !trustedChecksums.has(checksum)) {
      errors.push(`${location} block checksum is not among the published block checksums`);
    }

    try {
      const orientedState = stateFromDTO(profile[orientation]);
      if (profile.length !== orientedState.length) {
        errors.push(`${location} profile length disagrees with its ${orientation} state`);
      }
      state = concatStates(state, orientedState);
    } catch (error) {
      foldFailed = true;
      errors.push(`${location} cannot be folded: ${error.message}`);
    }

    if (typeof checksum === 'string' && orientation) {
      rootParts.push({ checksum, orientation });
    }
  });

  const recomputedRoot = rootDigestForParts(rootParts);
  if (proof.rootDigest && recomputedRoot !== proof.rootDigest) {
    errors.push('recomputed traversal root does not match proof.rootDigest');
  }
  if (anchors.rootDigest && recomputedRoot !== anchors.rootDigest) {
    errors.push('recomputed traversal root does not match the published root digest');
  }

  let recomputedSummary = null;
  let recomputedResultDTO = null;
  if (!foldFailed) {
    recomputedSummary = stateToSummary(state);
    recomputedResultDTO = summaryToDTO(recomputedSummary);
    if (canonicalJSON(recomputedResultDTO) !== canonicalJSON(proof.result)) {
      errors.push('recomputed query result does not match the credential result');
    }
  }

  return {
    ok: errors.length === 0,
    errors,
    rootDigest: proof.rootDigest ?? null,
    recomputedRootDigest: recomputedRoot,
    verifiedChunkCount: proof.traversal.length,
    result: recomputedSummary,
    resultJSON: recomputedResultDTO,
  };
}
