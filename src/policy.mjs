// Referrer-Policy strategy evaluation for a single hop.
//
// Five rules are supported (task wording -> standard policy name):
//   'unsafe-url'                    完整地址 (full URL, always)
//   'origin'                        仅源 (origin only, always)
//   'same-origin'                   同源时完整，跨源不发送
//   'strict-origin-when-cross-origin' 同源完整、跨源仅源（浏览器默认）
//   'no-referrer'                   完全关闭
//
// Two invariants sit on top of the per-policy table:
//   1. HTTPS/WSS -> HTTP/WS downgrade always clears the value.
//   2. A navigation carries a "cap" that only moves toward less detail. Once a
//      previous hop emitted origin-only or nothing, a later looser policy
//      cannot bring the path/query back.

import {
  isSameOrigin,
  isTlsDowngrade,
  normalizeStartUrl,
  parseUrl,
  serializeForEmission,
} from './url.mjs';

export const POLICIES = Object.freeze([
  'no-referrer',
  'origin',
  'same-origin',
  'strict-origin-when-cross-origin',
  'unsafe-url',
]);

// Detail ranking used for the sticky cap: full > origin > none.
const RANK = { none: 0, origin: 1, full: 2 };

export const REASONS = Object.freeze({
  POLICY_NO_REFERRER: 'policy-no-referrer',
  POLICY_ORIGIN_ONLY: 'policy-origin-only',
  POLICY_SAME_ORIGIN_FULL: 'policy-same-origin-full',
  POLICY_SAME_ORIGIN_CLEARED_CROSS_ORIGIN: 'policy-same-origin-cleared-cross-origin',
  POLICY_CROSS_ORIGIN_ORIGIN: 'policy-cross-origin-origin',
  POLICY_FULL_URL: 'policy-full-url',
  TLS_DOWNGRADE_CLEARED: 'tls-downgrade-cleared',
  STICKY_CAP_REDUCED_TO_ORIGIN: 'sticky-cap-reduced-to-origin',
  STICKY_CAP_CLEARED: 'sticky-cap-cleared',
});

function rankOf(level) {
  if (level === 'full') return RANK.full;
  if (level === 'origin') return RANK.origin;
  return RANK.none;
}

/** What a policy alone would send for this hop, before downgrade/cap checks. */
function policyLevel(policy, sameOrigin) {
  switch (policy) {
    case 'no-referrer':
      return { level: 'none', reason: REASONS.POLICY_NO_REFERRER };
    case 'origin':
      return { level: 'origin', reason: REASONS.POLICY_ORIGIN_ONLY };
    case 'same-origin':
      return sameOrigin
        ? { level: 'full', reason: REASONS.POLICY_SAME_ORIGIN_FULL }
        : { level: 'none', reason: REASONS.POLICY_SAME_ORIGIN_CLEARED_CROSS_ORIGIN };
    case 'strict-origin-when-cross-origin':
      return sameOrigin
        ? { level: 'full', reason: REASONS.POLICY_SAME_ORIGIN_FULL }
        : { level: 'origin', reason: REASONS.POLICY_CROSS_ORIGIN_ORIGIN };
    case 'unsafe-url':
      return { level: 'full', reason: REASONS.POLICY_FULL_URL };
    default:
      throw new TypeError(`unknown referrer policy: ${String(policy)}`);
  }
}

/**
 * Evaluate the referrer actually emitted on one hop.
 *
 * @param {object} args
 * @param {string|URL} args.startUrl      sanitized navigation start (referrer source)
 * @param {string|URL} args.targetUrl     this hop's destination
 * @param {string} args.policy            one of POLICIES
 * @param {('full'|'origin'|'none')} args.cap  most detail still allowed by the navigation
 * @returns {{value: string|null, level: string, reason: string, policyReason: string,
 *            downgrade: boolean, sameOrigin: boolean, nextCap: string}}
 */
export function evaluateReferrer({ startUrl, targetUrl, policy, cap = 'full' }) {
  if (!POLICIES.includes(policy)) {
    throw new TypeError(`unknown referrer policy: ${String(policy)}`);
  }
  if (!['full', 'origin', 'none'].includes(cap)) {
    throw new TypeError(`cap must be full | origin | none, got ${String(cap)}`);
  }

  const start = startUrl instanceof URL ? new URL(startUrl.href) : normalizeStartUrl(startUrl);
  const target = parseUrl(targetUrl);
  const sameOrigin = isSameOrigin(start, target);

  const policyResult = policyLevel(policy, sameOrigin);
  let level = policyResult.level;
  const reasonTrail = [policyResult.reason];

  // Rule 1: encrypted -> plaintext always clears.
  const downgrade = isTlsDowngrade(start, target);
  if (downgrade && level !== 'none') {
    level = 'none';
    reasonTrail.push(REASONS.TLS_DOWNGRADE_CLEARED);
  }

  // Rule 2: sticky cap; once reduced, looser policies cannot restore detail.
  let capApplied = false;
  if (rankOf(level) > rankOf(cap)) {
    capApplied = true;
    level = cap;
    if (cap === 'origin') reasonTrail.push(REASONS.STICKY_CAP_REDUCED_TO_ORIGIN);
    else reasonTrail.push(REASONS.STICKY_CAP_CLEARED);
  }

  const value = level === 'none' ? null : serializeForEmission(start, level);
  const nextCap = rankOf(level) < rankOf(cap) ? level : cap;

  return {
    value,
    level,
    reason: reasonTrail[reasonTrail.length - 1],
    reasonTrail,
    policyReason: policyResult.reason,
    downgrade,
    capApplied,
    sameOrigin,
    nextCap,
  };
}
