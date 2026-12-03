/**
 * 邮件别名登录因素验证器 —— 公开 API 入口。
 *
 * 核心场景：团队邮件别名可换人、可转发到多个邮箱。
 * 仅当别名可达子图中的全部有效终点都映射到同一个已验证主体、
 * 且该主体就是申请主体时，才签发绑定发起时子图快照的挑战；
 * 外部目的地 / 空终点 / 可达环路 / 主体分裂一律停用因素。
 * 版本化变更事件驱动绑定失效：无关分支不影响旧挑战，
 * 任何相关改投（即使随后改回）都使旧挑战不可完成；
 * 别名再次分配给另一主体后，旧账号回包被拒绝，审计链保留变更依据。
 */

export { AliasFactorVerifier, VerifierError } from './verifier.js';
export {
  Reason,
  ReasonMessage,
  analyzeReachability,
  computeBinding,
  createGraphState,
  normalizeGraphInput,
  normalizeEndpointsInput,
} from './graph.js';
export { AuditLog } from './audit.js';
export {
  normalizeAddress,
  domainOf,
  canonicalJson,
  sha256Hex,
  hashChallengeCode,
} from './util.js';
