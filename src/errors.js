// 统一的错误类型与错误码。
// 所有由模型抛出的、可被调用方按 code 分支处理的错误都使用 SigningProxyError。

export const ERROR_CODES = Object.freeze({
  /** 入参/策略结构不合法 */
  VALIDATION: 'VALIDATION_ERROR',
  /** 一次性会话编号重复 */
  DUPLICATE_SESSION: 'DUPLICATE_SESSION',
  /** 父会话尚未提交（违反“依次建立”） */
  UNKNOWN_PARENT: 'UNKNOWN_PARENT',
  /** 签名请求引用的叶子会话不存在 */
  UNKNOWN_SESSION: 'UNKNOWN_SESSION',
  /** 密钥所有者策略拒绝（起止主机/账号/跳数不匹配） */
  POLICY_DENIED: 'POLICY_DENIED',
  /** 末跳用途不在可签用途清单内 */
  PURPOSE_NOT_ALLOWED: 'PURPOSE_NOT_ALLOWED',
  /** 某中转绑定断开/被撤销，后代链路失去资格 */
  CHAIN_BROKEN: 'CHAIN_BROKEN',
  /** 验证回调明确回包不通过 */
  VERIFICATION_REJECTED: 'VERIFICATION_REJECTED',
  /** 验证回调抛错或返回非法结果 */
  VERIFICATION_FAILED: 'VERIFICATION_FAILED',
  /** 绑定使用的公钥标识已轮换/未登记（底层公钥变更） */
  KEY_NOT_ACTIVE: 'KEY_NOT_ACTIVE',
  /** 签名请求显式指定的目的地与链尾主机不一致 */
  DESTINATION_MISMATCH: 'DESTINATION_MISMATCH',
  /** 签名器执行失败 */
  SIGNING_FAILED: 'SIGNING_FAILED',
});

export class SigningProxyError extends Error {
  /**
   * @param {string} code 取自 ERROR_CODES
   * @param {string} message 人类可读说明（中文）
   * @param {Record<string, unknown>} [details] 结构化上下文
   */
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'SigningProxyError';
    this.code = code;
    this.details = details;
  }
}
