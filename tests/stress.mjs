// Offline randomized stress check (not part of the unit-test suite).
// Generates synthetic directories/records, brute-forces every perfect
// matching per batch, and cross-checks every public decision invariant.
//
// Run: node tests/stress.mjs
import {
  buildBatchView,
  batchMembers,
  createStore,
  decideBatch,
  decideView,
  evaluateAll,
  evaluateExpiry,
} from '../src/index.mjs';

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function bruteForceMatchings(view) {
  const results = [];
  const used = new Set();
  const current = new Map();
  const visit = (i) => {
    if (i === view.left.length) {
      results.push(new Map(current));
      return;
    }
    const account = view.left[i];
    for (const subject of view.adj.get(account) ?? []) {
      if (used.has(subject)) continue;
      used.add(subject);
      current.set(account, subject);
      visit(i + 1);
      current.delete(account);
      used.delete(subject);
    }
  };
  visit(0);
  return results;
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const SEED = Number(process.env.STRESS_SEED ?? 987654321);
const ITERATIONS = Number(process.env.STRESS_ITERATIONS ?? 400);
const rand = mulberry32(SEED);
let checkedBatches = 0;
let checkedExpiries = 0;

for (let iter = 0; iter < ITERATIONS; iter += 1) {
  const nAccounts = 1 + Math.floor(rand() * 6);
  const nSubjects = 1 + Math.floor(rand() * (nAccounts + 2));
  const accounts = Array.from({ length: nAccounts }, (_, i) => ({
    id: `a${i}`,
    deprecated: rand() < 0.12,
  }));
  const subjects = Array.from({ length: nSubjects }, (_, i) => ({ id: `s${i}` }));
  const activeAccounts = accounts.filter((a) => !a.deprecated).map((a) => a.id);

  const nBatches = 1 + Math.floor(rand() * 3);
  const records = [];
  let rid = 0;
  for (const accountId of activeAccounts) {
    for (let b = 0; b < nBatches; b += 1) {
      // Each account gets 0..min(3, nSubjects) attestations in each batch.
      const degree = Math.min(subjects.length, Math.floor(rand() * 4));
      const shuffled = [...subjects].sort(() => rand() - 0.5);
      for (let k = 0; k < degree; k += 1) {
        records.push({
          id: `r${rid++}`,
          accountId,
          subjectId: shuffled[k].id,
          batch: `B${b}`,
          expiresAt: 100 + Math.floor(rand() * 3) * 50,
        });
      }
    }
  }

  const store = createStore({ accounts, subjects, records });
  const decisions = evaluateAll(store, 50);

  for (const decision of decisions) {
    checkedBatches += 1;
    // Rebuild the active view for independent brute-force enumeration.
    const view = {
      left: decision.leftAccounts,
      right: subjects.map((s) => s.id),
      adj: new Map(decision.edges.map((e) => [e.accountId, e.candidates])),
    };
    const all = bruteForceMatchings(view);

    if (decision.status === 'infeasible') {
      assert(all.length === 0, `iter ${iter}: infeasible but brute force found matchings`);
      assert(decision.autoEnabled.length === 0, `iter ${iter}: infeasible enabled bindings`);
      assert(decision.alternatives === null, `iter ${iter}: infeasible had alternatives`);
      continue;
    }
    if (decision.status === 'empty') {
      assert(view.left.length === 0, `iter ${iter}: empty status with accounts`);
      continue;
    }

    assert(all.length >= 1, `iter ${iter}: feasible status but no brute matching`);
    const counts = new Map();
    for (const m of all) {
      for (const [a, s] of m) counts.set(`${a}->${s}`, (counts.get(`${a}->${s}`) ?? 0) + 1);
    }
    const bruteForced = new Set(
      [...counts].filter(([, n]) => n === all.length).map(([key]) => key),
    );
    const libForced = new Set(
      decision.autoEnabled.map((b) => `${b.accountId}->${b.subjectId}`),
    );
    assert(
      [...libForced].sort().join('|') === [...bruteForced].sort().join('|'),
      `iter ${iter}: forced mismatch ${JSON.stringify([...libForced])} vs ${JSON.stringify([...bruteForced])}`,
    );

    if (decision.status === 'unique') {
      assert(all.length === 1, `iter ${iter}: unique but brute force found ${all.length}`);
      assert(decision.alternatives === null, `iter ${iter}: unique had alternatives`);
    } else {
      assert(all.length >= 2, `iter ${iter}: ambiguous with one matching`);
      const { schemeA, schemeB } = decision.alternatives;
      const legal = (scheme) => {
        if (scheme.length !== view.left.length) return false;
        const usedSubjects = new Set();
        for (const { accountId, subjectId } of scheme) {
          if (!(view.adj.get(accountId) ?? []).includes(subjectId)) return false;
          if (usedSubjects.has(subjectId)) return false;
          usedSubjects.add(subjectId);
        }
        return true;
      };
      assert(legal(schemeA), `iter ${iter}: schemeA illegal`);
      assert(legal(schemeB), `iter ${iter}: schemeB illegal`);
      assert(
        JSON.stringify(schemeA) !== JSON.stringify(schemeB),
        `iter ${iter}: two schemes identical`,
      );
      // Every auto-enabled forced binding must appear in both schemes.
      for (const binding of decision.autoEnabled) {
        for (const scheme of [schemeA, schemeB]) {
          const hit = scheme.find((x) => x.accountId === binding.accountId);
          assert(hit && hit.subjectId === binding.subjectId,
            `iter ${iter}: forced binding missing from a scheme`);
        }
      }
    }
  }

  // Expiry reinterpretation on every record: after-removal decision must
  // equal a direct decision on the reduced store, and other batches must be
  // byte-identical to independently computed decisions.
  for (const record of records) {
    const now = 50;
    const result = evaluateExpiry(store, record.id, now);
    const reduced = {
      ...store,
      records: new Map([...store.records].filter(([id]) => id !== record.id)),
    };
    // Pin membership exactly as evaluateExpiry does, then decide the same view.
    const members = batchMembers(store, record.batch);
    const direct = decideView(buildBatchView(reduced, record.batch, now, members));
    assert(
      JSON.stringify(result.after) === JSON.stringify(direct),
      `iter ${iter}: expiry after-decision differs from reduced-store decision`,
    );
    for (const other of result.otherBatches) {
      const directOther = decideBatch(store, other.batch, now);
      assert(
        JSON.stringify(other) === JSON.stringify(directOther),
        `iter ${iter}: sibling batch changed during scoped expiry`,
      );
    }
    // guaranteesLost must be exactly the forced set difference.
    const beforeKeys = new Set(result.before.autoEnabled.map((b) => `${b.accountId}->${b.subjectId}`));
    const afterKeys = new Set(result.after.autoEnabled.map((b) => `${b.accountId}->${b.subjectId}`));
    const expectedLost = [...beforeKeys].filter((k) => !afterKeys.has(k)).sort();
    const actualLost = result.guaranteesLost.map((b) => `${b.accountId}->${b.subjectId}`).sort();
    assert(
      JSON.stringify(expectedLost) === JSON.stringify(actualLost),
      `iter ${iter}: guaranteesLost mismatch`,
    );
    checkedExpiries += 1;
  }
}

console.log(`stress OK (seed ${SEED}): ${ITERATIONS} iterations, ${checkedBatches} batch decisions, ${checkedExpiries} expiry reinterpretations`);
