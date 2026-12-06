/**
 * Typed errors for the privacy-aware annotation studio.
 * All failures are deterministic validation / access errors; the module never
 * performs network or filesystem access.
 */
export class PrivacyStudioError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = "PrivacyStudioError";
    this.code = code;
    this.details = details;
  }
}

export function notFound(message, details) {
  return new PrivacyStudioError("NOT_FOUND", message, details);
}

export function validationError(message, details) {
  return new PrivacyStudioError("VALIDATION", message, details);
}

/**
 * Returned (rather than thrown) when a reader is not authorised for a target.
 * `resolveCitation` uses this shape; callers that want exceptions can use
 * `requireResolvedCitation`.
 */
export function accessDenied(reasons, details = {}) {
  return {
    allowed: false,
    audit: false,
    code: "ACCESS_DENIED",
    denialReasons: reasons,
    ...details,
  };
}
