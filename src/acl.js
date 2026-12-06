/**
 * Authorization (audience) primitives.
 *
 * An audience is a list of principal names. A principal name may be:
 *   - a reader id            ("alice")
 *   - a group id the reader belongs to ("reviewers")
 *   - a role id the reader carries    ("auditor")
 *   - "*"                    every known/anonymous reader
 *
 * Access is grant-based: an empty audience grants nothing. When several
 * constraints apply to the same characters (reply inheritance chain,
 * annotation policy plus per-character segment policies), the reader must
 * satisfy EVERY constraint; equivalently the effective audience is the
 * intersection of the constrained audiences.
 */

export const EVERYONE = "*";
export const AUDITOR_ROLE = "auditor";

/** The full set of principal names a reader presents. */
export function principalIds(reader) {
  const principals = new Set();
  if (!reader) return principals;
  if (reader.id != null) principals.add(String(reader.id));
  for (const group of reader.groups ?? []) principals.add(String(group));
  for (const role of reader.roles ?? []) principals.add(String(role));
  return principals;
}

/** Normalize an audience declaration to a sorted-unique string array. */
export function normalizeAudience(audience) {
  if (audience == null) return null;
  const list = Array.isArray(audience) ? audience : [audience];
  const normalized = list
    .filter((p) => p != null && String(p).length > 0)
    .map((p) => String(p));
  return [...new Set(normalized)].sort();
}

/**
 * Does `principals` (Set from {@link principalIds}) satisfy `audience`?
 * Audience may be null/undefined (treated as "no explicit policy" by callers
 * that resolve inheritance) or an array (grant list).
 */
export function audienceAllows(audience, principals) {
  if (!Array.isArray(audience) || audience.length === 0) return false;
  if (audience.includes(EVERYONE)) return true;
  for (const principal of audience) {
    if (principals.has(String(principal))) return true;
  }
  return false;
}

/** True when the reader carries the auditor role (mandated audit trace). */
export function isAuditor(reader) {
  return Boolean(reader && Array.isArray(reader.roles) && reader.roles.includes(AUDITOR_ROLE));
}

/**
 * Intersect any number of audiences. `null` audiences are ignored (they mean
 * "no constraint of their own"). The result is a sorted unique array; with no
 * constraints at all the result is `[]` (deny-by-default) unless the caller
 * treats the absence specially.
 */
export function intersectAudiences(...audiences) {
  const sets = audiences
    .filter((a) => a != null)
    .map((a) => new Set(Array.isArray(a) ? a : [a]));
  if (sets.length === 0) return [];
  let acc = sets[0];
  for (const next of sets.slice(1)) {
    acc = new Set([...acc].filter((principal) => next.has(principal)));
  }
  return [...acc].sort();
}

/**
 * Evaluate one constraint and return a denial reason (or null when allowed).
 */
export function evaluateConstraint(audience, principals, reason) {
  if (audienceAllows(audience, principals)) return null;
  return { ...reason, audience: Array.isArray(audience) ? [...audience] : audience ?? null };
}
