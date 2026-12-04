"""密钥托管平台离线迁移：规划、回放与最终迁移凭证库。

本包只实现题面规定的防御性判断：

* 复制只能收紧权限（用途集合只能取交）；
* 普通导入即使把 ``sensitive`` 标记置真也不继承两项历史证明；
* 只有设备/可信域双方互认，且封套绑定源对象、版本、接收模板的受信导入
  才能继承历史证明；
* 规划在满足目标应用必需用途的前提下求总代价最低的迁移链，并逐跳给出
  可证属性；
* 回放时识别旧封套重放、同名不同版本、中途收紧掉必需用途等情形，
  任一成立都不得签出最终迁移凭证。

仅使用 Python 标准库（hmac/hashlib/json/dataclasses/enum），所有密码学
构件均为本地合成的 HMAC-SHA256 完整性 MAC，用于离线合成数据验证，
不是生产级 PKI。
"""

from .errors import (
    CredentialRefused,
    MigrationError,
    NoFeasibleChain,
    ReplayError,
)
from .model import (
    GENESIS_HASH,
    ImportKind,
    KeyObject,
    KeyRing,
    ObjectRef,
    RecipientTemplate,
    RefusalCode,
    TrustDomain,
    TrustRegistry,
    Device,
    Usage,
    WrapChannel,
    HistoricalProof,
    REQUIRED_PROOF_KINDS,
    PROOF_SENSITIVE_SINCE_CREATION,
    PROOF_NO_PLAINTEXT_EXPORT,
)
from .codec import canonical_json, canonical_bytes
from .proofs import (
    issue_historical_proof,
    verify_historical_proof,
    issue_required_proofs,
)
from .envelope import (
    Envelope,
    ImportStep,
    MigrationChain,
    ChainBuilder,
    seal_envelope,
    envelope_digest,
)
from .planner import MigrationRequest, MigrationPlan, PlannedHop, plan_migration
from .replay import ReplayLedger, ReplayVerifier, ReplayReport, HopAttestation, Refusal
from .credential import MigrationAuthority, MigrationCredential
from .synthetic import SyntheticWorld, build_default_world, build_world_with_topology

__version__ = "1.0.0"

__all__ = [
    # errors
    "MigrationError",
    "NoFeasibleChain",
    "CredentialRefused",
    "ReplayError",
    # model
    "Usage",
    "ImportKind",
    "RefusalCode",
    "ObjectRef",
    "HistoricalProof",
    "KeyObject",
    "RecipientTemplate",
    "Device",
    "TrustDomain",
    "TrustRegistry",
    "WrapChannel",
    "KeyRing",
    "GENESIS_HASH",
    "REQUIRED_PROOF_KINDS",
    "PROOF_SENSITIVE_SINCE_CREATION",
    "PROOF_NO_PLAINTEXT_EXPORT",
    # codec / proofs
    "canonical_json",
    "canonical_bytes",
    "envelope_digest",
    "issue_historical_proof",
    "verify_historical_proof",
    "issue_required_proofs",
    # envelope / chain
    "Envelope",
    "ImportStep",
    "MigrationChain",
    "ChainBuilder",
    "seal_envelope",
    # planner
    "MigrationRequest",
    "MigrationPlan",
    "PlannedHop",
    "plan_migration",
    # replay
    "ReplayLedger",
    "ReplayVerifier",
    "ReplayReport",
    "HopAttestation",
    "Refusal",
    # credential
    "MigrationAuthority",
    "MigrationCredential",
    # synthetic
    "SyntheticWorld",
    "build_default_world",
    "build_world_with_topology",
    "__version__",
]
