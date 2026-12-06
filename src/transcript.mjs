// Serialization / replay helpers for ordered transcripts.
// Transcripts are plain JSON-safe objects; serialize to text for storage or
// transport and parse back for verifyTranscript.

import { hashCanonical, canonicalStringify, canonicalize } from './canonical.mjs';
import { TRANSCRIPT_FORMAT, TRANSCRIPT_VERSION } from './spec.mjs';

export { canonicalStringify, canonicalize, hashCanonical };

/** Pretty JSON serialization with a trailing newline. */
export function serializeTranscript(transcript) {
  return `${JSON.stringify(transcript, null, 2)}\n`;
}

/** Parse transcript text; throws SyntaxError / Error on invalid input. */
export function parseTranscript(text) {
  const value = JSON.parse(text);
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('transcript text must parse to a JSON object');
  }
  return value;
}

/**
 * Stable fingerprint of the protocol-relevant content (header + ordered
 * steps). Useful for replay logs and for detecting any tampering.
 */
export function transcriptFingerprint(transcript) {
  return hashCanonical({
    format: transcript.format,
    version: transcript.version,
    specHash: transcript.spec?.specHash ?? null,
    claim: transcript.claim ?? null,
    steps: transcript.steps ?? null,
  });
}

/** Build an empty transcript envelope (mainly for tests / tooling). */
export function emptyTranscriptEnvelope(spec) {
  return {
    format: TRANSCRIPT_FORMAT,
    version: TRANSCRIPT_VERSION,
    spec,
    claim: null,
    challengePolicy: null,
    steps: [],
  };
}
