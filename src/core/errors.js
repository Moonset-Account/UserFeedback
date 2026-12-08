// 诊断缓存域内的全部受控错误类型。错误码稳定，便于测试与界面精确核对。
export class DiagError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'DiagError';
    this.code = code;
  }
}

export class UnknownVersionError extends DiagError {
  constructor(message) {
    super('UNKNOWN_VERSION', message);
  }
}

export class InvalidKeyError extends DiagError {
  constructor(message) {
    super('INVALID_KEY', message);
  }
}

export class AccessDeniedError extends DiagError {
  constructor(message) {
    super('ACCESS_DENIED', message);
  }
}

export class StaleUnitError extends DiagError {
  constructor(message) {
    super('STALE_UNIT', message);
  }
}

export class OversizePayloadError extends DiagError {
  constructor(message) {
    super('OVERSIZE_PAYLOAD', message);
  }
}

export class ExternalReferenceError extends DiagError {
  constructor(message) {
    super('EXTERNAL_REFERENCE', message);
  }
}

export class VersionHeldError extends DiagError {
  constructor(message) {
    super('VERSION_HELD', message);
  }
}
