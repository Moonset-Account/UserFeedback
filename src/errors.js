/**
 * Typed error used for every rejected input, identity check, duplicate
 * registration and missing record. Callers can branch on `code`.
 */
export class IndexError extends Error {
  constructor(code, message, details) {
    super(message);
    this.name = 'IndexError';
    this.code = code;
    if (details !== undefined) {
      this.details = details;
    }
  }
}

export function fail(code, message, details) {
  throw new IndexError(code, message, details);
}
