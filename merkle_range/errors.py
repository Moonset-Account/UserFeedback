"""统一异常类型。"""


class MerkleRangeError(Exception):
    """本包所有异常的基类。"""


class VerificationError(MerkleRangeError):
    """复核失败：根不匹配、完整性缺失、越权字段、续读凭据非法等。"""


class TokenError(MerkleRangeError):
    """续读凭据无法解析或绑定关系被破坏。"""


class UnknownVersionError(MerkleRangeError):
    """请求的版本根不在本单位封存登记册中。"""
