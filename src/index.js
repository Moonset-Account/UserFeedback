// mask-patch: schema-driven partial updates for multi-version service-bus
// messages. Public API surface.

export { defineSchema } from './schema.js';
export { applyPatch, normalizePatch } from './apply.js';
export { composePatches, composePatchesForBase, diffMessages } from './compose.js';
export {
  parsePath,
  encodePath,
  analyzeMask,
  canonicalKey,
  isPrefix,
  segmentsEqual,
} from './path.js';
export { PatchError, ERROR_CODES } from './errors.js';

export const VERSION = '1.0.0';
