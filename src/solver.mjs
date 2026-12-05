// solver.mjs
//
// Deterministic integer-share allocation over guarantee letters.
//
// A `letter` exposes:
//   id        {string}
//   guarantor {string}
//   domain    {string}  administrative domain of the guarantor
//   expiresAt {number}  last window in which the letter is usable
//   available {number}  currently free integer shares (via the map)
//
// An application `requirement` exposes:
//   shares   {number} total integer shares required
//   domains  {number} number of DISTINCT administrative domains required
//
// The same guarantor may issue several letters: letters are individual
// instruments, so two letters from one guarantor count once for the
// distinct-domain requirement but independently for share capacity.
//
// Allocation order (deterministic, earliest-expiring capacity first):
//   expiresAt asc, guarantor asc, id asc
//
// `allocate` mutates the provided `available` map and returns the chosen
// [{ letterId, guarantor, domain, shares }] entries, or null when the
// requirement cannot be satisfied (leaving the map unchanged).
// `canAllocate` only checks feasibility.

function sortedLetters(letters) {
  return [...letters].sort((a, b) => {
    if (a.expiresAt !== b.expiresAt) return a.expiresAt - b.expiresAt;
    if (a.guarantor !== b.guarantor) return a.guarantor < b.guarantor ? -1 : 1;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

function totalAvailable(letters, available) {
  let sum = 0;
  for (const letter of letters) sum += available.get(letter.id) ?? 0;
  return sum;
}

function distinctDomains(letters, available) {
  const domains = new Set();
  for (const letter of letters) {
    if ((available.get(letter.id) ?? 0) > 0) domains.add(letter.domain);
  }
  return domains.size;
}

// Backtracking assignment of `need` shares using at least `needDomains`
// distinct domains.  Domains actually contributing shares are tracked via
// the `picked` entries so that skipping a letter (take = 0) never credits
// its domain.  When `mutate` is false the availability map is never written
// (feasibility probe); when true the canonical assignment is recorded.
function backtrack(letters, index, need, needDomains, available, picked, mutate) {
  if (need === 0) {
    return needDomains <= 0;
  }
  if (index >= letters.length) return false;

  const letter = letters[index];
  const cap = available.get(letter.id) ?? 0;

  // Remaining letters (including this one) cannot cover the share demand.
  let remainingCapacity = cap;
  for (let j = index + 1; j < letters.length; j++) {
    remainingCapacity += available.get(letters[j].id) ?? 0;
  }
  if (remainingCapacity < need) return false;

  const usedDomains = new Set(picked.map((piece) => piece.domain));

  // Try taking as many shares as possible from this letter first.  Taking
  // zero is explored last, which yields the canonical allocation that drains
  // early-expiring letters first.
  const takeMax = Math.min(cap, need);
  for (let take = takeMax; take >= 0; take--) {
    const nextNeed = need - take;
    const addsDomain = take > 0 && !usedDomains.has(letter.domain);
    const nextDomainNeed = addsDomain ? needDomains - 1 : needDomains;

    // Domain pruning: distinct domains still reachable from later letters.
    if (nextDomainNeed > 0) {
      const reachable = new Set();
      for (let j = index + 1; j < letters.length; j++) {
        const other = letters[j];
        if ((available.get(other.id) ?? 0) > 0) reachable.add(other.domain);
      }
      if (nextDomainNeed > reachable.size) continue;
    }

    if (mutate && take > 0) {
      available.set(letter.id, cap - take);
      picked.push({
        letterId: letter.id,
        guarantor: letter.guarantor,
        domain: letter.domain,
        shares: take,
      });
    }

    if (
      backtrack(
        letters,
        index + 1,
        nextNeed,
        nextDomainNeed,
        available,
        picked,
        mutate,
      )
    ) {
      return true;
    }

    if (mutate && take > 0) {
      available.set(letter.id, cap);
      picked.pop();
    }
  }
  return false;
}

/**
 * Feasibility check without mutating availability.
 */
export function canAllocate(letters, available, requirement) {
  const usable = sortedLetters(
    letters.filter((l) => (available.get(l.id) ?? 0) > 0),
  );
  if (totalAvailable(usable, available) < requirement.shares) return false;
  if (distinctDomains(usable, available) < requirement.domains) return false;
  return backtrack(
    usable,
    0,
    requirement.shares,
    requirement.domains,
    available,
    [],
    false,
  );
}

/**
 * Produce the canonical deterministic allocation and consume the shares.
 * Returns null (and changes nothing) when the requirement is infeasible.
 */
export function allocate(letters, available, requirement) {
  const usable = sortedLetters(
    letters.filter((l) => (available.get(l.id) ?? 0) > 0),
  );
  if (totalAvailable(usable, available) < requirement.shares) return null;
  if (distinctDomains(usable, available) < requirement.domains) return null;

  const picked = [];
  const ok = backtrack(
    usable,
    0,
    requirement.shares,
    requirement.domains,
    available,
    picked,
    true,
  );
  if (!ok) return null;
  return picked;
}

/**
 * Can a group of applications (typically all pending applications of one
 * applicant, which share that applicant's letter pool) be served together?
 * Applications are served in the given order on the SAME pool.
 */
export function canAllocateGroup(letters, available, requirements) {
  const probe = new Map(available);
  for (const requirement of requirements) {
    const picked = allocate(letters, probe, requirement);
    if (picked === null) return false;
  }
  return true;
}
