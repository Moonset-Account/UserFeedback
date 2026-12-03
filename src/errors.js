// Error type and stable machine-readable codes for the mask-patch library.

export const ERROR_CODES = Object.freeze({
  PATCH_NOT_OBJECT: 'PATCH_NOT_OBJECT',
  MASK_NOT_ARRAY: 'MASK_NOT_ARRAY',
  MASK_PATH_NOT_STRING: 'MASK_PATH_NOT_STRING',
  VALUES_NOT_OBJECT: 'VALUES_NOT_OBJECT',
  VALUE_WITHOUT_MASK: 'VALUE_WITHOUT_MASK',
  PATH_SYNTAX: 'PATH_SYNTAX',
  PATH_EMPTY: 'PATH_EMPTY',
  PATH_DUPLICATE: 'PATH_DUPLICATE',
  KEY_COLLISION: 'KEY_COLLISION',
  PARENT_CHILD: 'PARENT_CHILD',
  PATH_UNKNOWN: 'PATH_UNKNOWN',
  PATH_TOO_DEEP: 'PATH_TOO_DEEP',
  SCHEMA_VIOLATION: 'SCHEMA_VIOLATION',
  BASE_INVALID: 'BASE_INVALID',
  COMPOSE_INVALID_PATCH: 'COMPOSE_INVALID_PATCH',
});

export class PatchError extends Error {
  /**
   * @param {keyof typeof ERROR_CODES | string} code
   * @param {string} message
   * @param {{ path?: string, index?: number, details?: unknown }} [meta]
   */
  constructor(code, message, meta = {}) {
    super(message);
    this.name = 'PatchError';
    this.code = code;
    if (meta.path !== undefined) this.path = meta.path;
    if (meta.index !== undefined) this.index = meta.index;
    if (meta.details !== undefined) this.details = meta.details;
  }
}
