import { createHash } from 'node:crypto';

export const DEFAULT_DIGEST_ALGORITHM = 'sha256';

/**
 * Compute the document digest over the fully normalized text (NFC plus
 * continuous-whitespace folding). Chunking a document into a differently
 * shaped text tree does not change this digest; an edited later version
 * normally does.
 *
 * @param {string} foldedText normalized text produced by buildFolding
 * @param {object} [options]
 * @param {string} [options.algorithm='sha256'] hash algorithm accepted by node:crypto
 * @returns {{algorithm: string, value: string}}
 */
export function computeDigest(foldedText, options = {}) {
  const algorithm = options.algorithm ?? DEFAULT_DIGEST_ALGORITHM;
  const value = createHash(algorithm).update(foldedText, 'utf8').digest('hex');
  return { algorithm, value };
}

/**
 * @param {{algorithm: string, value: string}} a
 * @param {{algorithm: string, value: string}} b
 * @returns {boolean}
 */
export function sameDigest(a, b) {
  return Boolean(a && b) && a.algorithm === b.algorithm && a.value === b.value;
}
