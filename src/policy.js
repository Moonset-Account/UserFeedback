// 密钥所有者下发的目的地受限策略：
// 每一跳声明允许的起止主机（以公钥标识表示）与账号；
// 末跳额外声明可签的请求用途清单。
//
// 策略示例（两级代理 -> 维护机 + 两级代理 + 签名端点，共 3 跳）：
// {
//   hops: [
//     { id: 'm->p1', from: { keyId: 'key-<M>' },  to: { keyId: 'key-<P1>' }, accounts: ['maint-op'] },
//     { id: 'p1->p2', from: { keyId: 'key-<P1>' }, to: { keyId: 'key-<P2>' }, accounts: ['p1-svc'] },
//     { id: 'p2->s',  from: { keyId: 'key-<P2>' }, to: { keyId: 'key-<S>' },  accounts: ['p2-svc'],
//       purposes: ['maintenance.release', 'maintenance.diagnose'] },
//   ],
// }
//
// 链路绑定 B0..Bn 按父会话依次链接，B_i 对应路径上第 i 个主机节点；
// 第 i 条策略跳（0 基）校验 B_i -> B_{i+1}：
//   - hop.from.keyId === B_i.hostKeyId        （起点主机公钥标识）
//   - hop.to.keyId   === B_{i+1}.hostKeyId    （终点主机公钥标识）
//   - hop.accounts 包含 B_{i+1}.remoteUser    （终点会话上的远端账号）
// 别名（alias）只是显示标签，绝不参与授权判断。

import { ERROR_CODES, SigningProxyError } from './errors.js';

function invalidPolicy(message) {
  return new SigningProxyError(ERROR_CODES.VALIDATION, `策略无效: ${message}`);
}

function normalizeEndpoint(endpoint, path) {
  if (!endpoint || typeof endpoint !== 'object' || Array.isArray(endpoint)) {
    throw invalidPolicy(`${path} 必须是 { keyId } 对象`);
  }
  if (typeof endpoint.keyId !== 'string' || endpoint.keyId.trim() === '') {
    throw invalidPolicy(`${path}.keyId 必须是非空字符串（主机公钥标识）`);
  }
  return { keyId: endpoint.keyId };
}

function normalizeHop(hop, index) {
  if (!hop || typeof hop !== 'object' || Array.isArray(hop)) {
    throw invalidPolicy(`hops[${index}] 必须是对象`);
  }
  const from = normalizeEndpoint(hop.from, `hops[${index}].from`);
  const to = normalizeEndpoint(hop.to, `hops[${index}].to`);

  if (
    !Array.isArray(hop.accounts) ||
    hop.accounts.length === 0 ||
    hop.accounts.some(
      (account) => typeof account !== 'string' || account.trim() === '',
    )
  ) {
    throw invalidPolicy(
      `hops[${index}].accounts 必须是非空字符串数组（允许的远端账号）`,
    );
  }

  const normalized = {
    id: typeof hop.id === 'string' && hop.id ? hop.id : `hop-${index + 1}`,
    index,
    from,
    to,
    accounts: [...hop.accounts],
  };

  if (hop.purposes !== undefined) {
    if (
      !Array.isArray(hop.purposes) ||
      hop.purposes.length === 0 ||
      hop.purposes.some(
        (purpose) => typeof purpose !== 'string' || purpose.trim() === '',
      )
    ) {
      throw invalidPolicy(
        `hops[${index}].purposes 必须是非空字符串数组（可签请求用途）`,
      );
    }
    normalized.purposes = [...hop.purposes];
  }

  return normalized;
}

/**
 * 校验并规范化策略对象。末跳必须显式声明 purposes。
 * @param {unknown} policy
 * @returns {{ version: number, hops: Array<object> }}
 */
export function normalizePolicy(policy) {
  if (!policy || typeof policy !== 'object' || Array.isArray(policy)) {
    throw invalidPolicy('顶层必须是对象 { hops: [...] }');
  }
  if (!Array.isArray(policy.hops) || policy.hops.length === 0) {
    throw invalidPolicy('hops 必须是非空数组（每一跳一条规则）');
  }
  const hops = policy.hops.map(normalizeHop);
  const lastHop = hops[hops.length - 1];
  if (!Array.isArray(lastHop.purposes) || lastHop.purposes.length === 0) {
    throw invalidPolicy(
      `末跳 ${lastHop.id} 必须声明 purposes（末跳可签的请求用途清单）`,
    );
  }
  return { version: policy.version ?? 1, hops };
}

/**
 * 评估单跳策略与相邻两个绑定是否匹配。
 * @param {object} hop 已规范化的跳规则
 * @param {{hostKeyId:string, remoteUser:string}} fromBinding 起点节点绑定
 * @param {{hostKeyId:string, remoteUser:string}} toBinding 终点节点绑定
 * @returns {null | { code: string, message: string, details: object }}
 */
export function evaluateHop(hop, fromBinding, toBinding) {
  const problems = [];

  if (fromBinding.hostKeyId !== hop.from.keyId) {
    problems.push(
      `起点主机公钥标识不匹配: 策略允许 ${hop.from.keyId}，绑定为 ${fromBinding.hostKeyId}`,
    );
  }
  if (toBinding.hostKeyId !== hop.to.keyId) {
    problems.push(
      `终点主机公钥标识不匹配: 策略允许 ${hop.to.keyId}，绑定为 ${toBinding.hostKeyId}`,
    );
  }
  if (!hop.accounts.includes(toBinding.remoteUser)) {
    problems.push(
      `账号 ${JSON.stringify(toBinding.remoteUser)} 不在允许清单 [${hop.accounts.join(', ')}] 内`,
    );
  }

  if (problems.length === 0) return null;

  return {
    code: ERROR_CODES.POLICY_DENIED,
    message: `策略跳 ${hop.id} 拒绝该会话绑定: ${problems.join('；')}`,
    details: {
      hopId: hop.id,
      problems,
      expected: {
        fromKeyId: hop.from.keyId,
        toKeyId: hop.to.keyId,
        accounts: [...hop.accounts],
      },
      actual: {
        fromKeyId: fromBinding.hostKeyId,
        toKeyId: toBinding.hostKeyId,
        remoteUser: toBinding.remoteUser,
      },
    },
  };
}
