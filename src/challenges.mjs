// Independent per-round challenge derivation.
//
// The protocol needs one independent-looking field element per round, issued
// by the verifier AFTER seeing that round's polynomial. In this offline,
// replayable library the challenge oracle is a deterministic SHA-256 stream
// keyed by (prime, spec fingerprint, caller seed, round number). Distinct
// round labels are domain-separated, so the derived values behave as
// independent uniform F_p elements for synthetic test data. Callers that
// want a fresh interactive-style stream can pass a random `seed` (or supply
// their own `challengeSource` / fixed `challenges` to the generator).

import { createHash, randomBytes } from 'node:crypto';

const DOMAIN = 'finite-field-sumcheck/challenge/v1';

/** A fresh random hex seed (128 bits by default). */
export function randomSeed(bytes = 16) {
  return randomBytes(bytes).toString('hex');
}

/**
 * Map a 32-byte digest uniformly into F_p with rejection sampling so the
 * modular bias is exactly avoided. Returns null when the draw must be
 * rejected (extremely rare for small primes).
 */
export function digestToField(digest, p) {
  const prime = BigInt(p);
  const x = BigInt(`0x${digest.toString('hex')}`);
  const span = 1n << 256n;
  const limit = span - (span % prime); // largest multiple boundary below 2^256
  if (x >= limit) return null;
  return Number(x % prime);
}

/** Derive the challenge for a 1-based round number. */
export function deriveChallenge({ prime, seed, specHash, round }) {
  let counter = 0;
  for (;;) {
    const h = createHash('sha256');
    h.update(DOMAIN, 'utf8');
    h.update('\0', 'utf8');
    h.update(String(prime), 'utf8');
    h.update('\0', 'utf8');
    h.update(specHash ?? '', 'utf8');
    h.update('\0', 'utf8');
    h.update(String(seed ?? ''), 'utf8');
    h.update('\0', 'utf8');
    h.update(String(round), 'utf8');
    h.update('\0', 'utf8');
    h.update(String(counter), 'utf8');
    const value = digestToField(h.digest(), prime);
    if (value !== null) return value;
    counter += 1;
  }
}

/**
 * Create a challenge source `(roundIndex0Based) => fieldElement`.
 * The same parameters always reproduce the same ordered challenge vector,
 * which is what makes generated transcripts replayable byte-for-byte.
 */
export function createSeededChallengeSource({ prime, seed, specHash }) {
  return (roundIndex) =>
    deriveChallenge({ prime, seed, specHash, round: roundIndex + 1 });
}
