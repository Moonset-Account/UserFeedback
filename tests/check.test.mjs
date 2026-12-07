import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  releaseCheck,
  deriveObservations,
  findFeasibleAssignments,
  validateSchema,
} from '../src/check.mjs';

const B = {
  u8: { kind: 'basic', name: 'u8', size: 1, align: 1 },
  u16: { kind: 'basic', name: 'u16', size: 2, align: 2 },
  u32: { kind: 'basic', name: 'u32', size: 4, align: 4 },
  u64: { kind: 'basic', name: 'u64', size: 8, align: 8 },
};

/** Device: public header/footer around a secret slot; S changes sizes/offsets. */
const DEVICE = {
  kind: 'record',
  name: 'Device',
  fields: [
    { name: 'id', type: 'u8', public: true },
    { name: 'slot', type: 'S', public: false },
    { name: 'seq', type: 'u8', public: true },
  ],
};

/** Telemetry: two records sharing secret T, embedded in different contexts. */
const TELEMETRY = {
  kind: 'record',
  name: 'Telemetry',
  fields: [
    { name: 'kind', type: 'u8', public: true },
    { name: 'value', type: 'T', public: false },
  ],
};
const REPORT = {
  kind: 'record',
  name: 'Report',
  fields: [
    { name: 'head', type: 'u16', public: true },
    { name: 'value', type: 'T', public: false },
    { name: 'crc', type: 'u8', public: true },
  ],
};

const baseRegistry = { ...B, Device: DEVICE, Telemetry: TELEMETRY, Report: REPORT };
const baseSecrets = {
  S: { candidates: ['u8', 'u32'] },
  T: { candidates: ['u16', 'u64'] },
};

const obs = (truth, records) => [
  ...deriveObservations({
    registry: baseRegistry,
    secrets: baseSecrets,
    truth,
    records,
  }).values(),
];

test('first release that pins a secret is blocked, with size-based excluding witnesses', () => {
  const release = obs({ S: 'u32', T: 'u16' }, ['Device']);
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release,
  });
  assert.equal(result.status, 'blocked');
  assert.deepEqual(result.possibleChoices.S, ['u32']);
  assert.deepEqual(result.previouslyPossibleChoices.S, ['u32', 'u8']);
  assert.deepEqual(result.possibleChoices.T, ['u16', 'u64']);
  assert.equal(result.feasibleAssignmentCount, 2); // T still free

  const detail = result.determined.find((d) => d.secret === 'S');
  assert.ok(detail);
  assert.equal(detail.choice, 'u32');
  assert.equal(detail.witnesses.length, 1);
  assert.equal(detail.witnesses[0].excludes, 'u8');
  // Total record length alone separates the two choices here.
  assert.deepEqual(detail.witnesses[0].observations, [
    { record: 'Device', kind: 'size', value: 12 },
  ]);
});

test('an ambiguous release stays allowed and lists every surviving choice', () => {
  // u8 and a 1-byte array of u8 are byte-identical in every observation.
  const registry = {
    ...B,
    Holder: {
      kind: 'record',
      fields: [
        { name: 'tag', type: 'u8', public: true },
        { name: 'body', type: 'H', public: false },
        { name: 'end', type: 'u8', public: true },
      ],
    },
  };
  const secrets = {
    H: {
      candidates: ['u8', { kind: 'array', element: 'u8', length: 1 }],
    },
  };
  const release = [
    ...deriveObservations({
      registry,
      secrets,
      truth: { H: 'u8' },
      records: ['Holder'],
    }).values(),
  ];
  const result = releaseCheck({ registry, secrets, published: [], release });
  assert.equal(result.status, 'allowed');
  assert.equal(result.possibleChoices.H.length, 2);
  assert.equal(result.determined.length, 0);
  assert.equal(result.feasibleAssignmentCount, 2);
});

test('sharing: a secret constrained in one record stays constrained in another', () => {
  // Publishing Telemetry with T=u64 pins T everywhere, including Report.
  const release = obs({ S: 'u8', T: 'u64' }, ['Telemetry']);
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release,
  });
  assert.equal(result.status, 'blocked');
  assert.deepEqual(result.possibleChoices.T, ['u64']);
  // S is untouched by this record.
  assert.deepEqual([...result.possibleChoices.S].sort(), ['u32', 'u8']);

  // The Report layout under T=u64 must itself be uniquely determined now:
  // evaluating Report leaves only one joint assignment.
  const follow = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: release,
    release: obs({ S: 'u8', T: 'u64' }, ['Report']),
  });
  // T was already pinned before this release, so no *new* determination occurs.
  assert.equal(follow.status, 'allowed');
  assert.deepEqual(follow.possibleChoices.T, ['u64']);
});

test('already-determined secrets are not re-reported on later releases', () => {
  const first = obs({ S: 'u32', T: 'u16' }, ['Device']);
  const blocked = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release: first,
  });
  assert.equal(blocked.status, 'blocked');

  // Simulate that the first release was nonetheless on record; the second
  // identical publication adds no information and must not block again.
  const repeat = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: first,
    release: first,
  });
  assert.equal(repeat.status, 'allowed');
  assert.equal(repeat.determined.length, 0);
  assert.deepEqual(repeat.previouslyPossibleChoices.S, ['u32']);
});

test('contradictory publications yield impossible rather than a false allowed', () => {
  const asU8 = obs({ S: 'u8', T: 'u16' }, ['Device']);
  const asU32 = obs({ S: 'u32', T: 'u16' }, ['Device']);
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: asU8,
    release: asU32,
  });
  assert.equal(result.status, 'impossible');
  assert.equal(result.feasibleAssignmentCount, 0);
  assert.deepEqual(result.possibleChoices.S, []);
});

test('impossible prior publications are reported independently', () => {
  const asU8 = obs({ S: 'u8', T: 'u16' }, ['Device']);
  const asU32 = obs({ S: 'u32', T: 'u16' }, ['Device']);
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [...asU8, ...asU32],
    release: asU8,
  });
  assert.equal(result.status, 'impossible');
  assert.match(result.reasons[0], /already published/);
});

test('offset witness alone can exclude an alternative when sizes coincide', () => {
  // Both candidates are 4-byte unions with alignment 4; their single public
  // sub-field sits at a different offset, so sizes coincide but offsets differ.
  const registry = {
    ...B,
    Packed: {
      kind: 'union',
      members: [
        {
          name: 'p',
          type: {
            kind: 'record',
            fields: [{ name: 'lo', type: 'u8', public: true }],
          },
        },
        { name: 'raw', type: 'u32' },
      ],
    },
    Aligned: {
      kind: 'union',
      members: [
        {
          name: 'a',
          type: {
            kind: 'record',
            fields: [
              { name: 'a1', type: 'u8', public: false },
              { name: 'a2', type: 'u8', public: false },
              { name: 'a3', type: 'u8', public: false },
              { name: 'hi', type: 'u8', public: true },
            ],
          },
        },
        { name: 'raw', type: 'u32' },
      ],
    },
    Frame: {
      kind: 'record',
      fields: [
        { name: 'marker', type: 'u8', public: true },
        { name: 'body', type: 'K', public: false },
      ],
    },
  };
  const secrets = { K: { candidates: ['Packed', 'Aligned'] } };
  const releasePacked = [
    ...deriveObservations({
      registry,
      secrets,
      truth: { K: 'Packed' },
      records: ['Frame'],
    }).values(),
  ];
  const releaseAligned = [
    ...deriveObservations({
      registry,
      secrets,
      truth: { K: 'Aligned' },
      records: ['Frame'],
    }).values(),
  ];
  // Same total size; the nested public fields land at different offsets.
  assert.equal(releasePacked[0].size, releaseAligned[0].size);
  assert.notDeepEqual(releasePacked[0].offsets, releaseAligned[0].offsets);

  const result = releaseCheck({
    registry,
    secrets,
    published: [],
    release: releaseAligned,
  });
  assert.equal(result.status, 'blocked');
  const detail = result.determined[0];
  assert.equal(detail.choice, 'Aligned');
  // Every witness must be an offset atom (size cannot separate them).
  for (const w of detail.witnesses) {
    assert.ok(w.observations.every((o) => o.kind === 'offset'));
    assert.deepEqual(
      w.observations.map((o) => o.path),
      ['body.a.hi'],
    );
  }
});

test('witness subsets are minimal and actually exclude the alternative', () => {
  const release = obs({ S: 'u8', T: 'u64' }, ['Report']);
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release,
  });
  assert.equal(result.status, 'blocked');
  const detail = result.determined.find((d) => d.secret === 'T');
  assert.ok(detail);
  for (const witness of detail.witnesses) {
    // Re-verify: no assignment using the excluded choice survives the subset.
    const { feasible } = findFeasibleAssignments({
      registry: baseRegistry,
      secrets: baseSecrets,
      recordNames: ['Report'],
      published: [],
    });
    const altAssignments = feasible.filter(
      (e) => e.labels.T === witness.excludes,
    );
    assert.ok(altAssignments.length > 0, 'excluded choice must be genuinely possible a priori');
    for (const evaluated of altAssignments) {
      const survives = witness.observations.every((atom) => {
        const actual = evaluated.observations.get(atom.record);
        if (atom.kind === 'size') return actual.size === atom.value;
        const off = actual.offsets.find((o) => o.path === atom.path);
        return off && off.offset === atom.value;
      });
      assert.equal(survives, false, 'witness subset must rule the alternative out');
    }
  }
});

test('interleaved records jointly constrain correlated secrets', () => {
  // Device pins S; then Telemetry and Report jointly pin T.
  const step1 = obs({ S: 'u32', T: 'u16' }, ['Device']);
  const r1 = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release: step1,
  });
  assert.equal(r1.status, 'blocked');

  // Pretend step1 is public history. Telemetry u16 vs u64 differ in size.
  const step2 = obs({ S: 'u32', T: 'u16' }, ['Telemetry']);
  const r2 = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: step1,
    release: step2,
  });
  assert.equal(r2.status, 'blocked');
  assert.deepEqual(r2.possibleChoices, { S: ['u32'], T: ['u16'] });
  assert.equal(r2.feasibleAssignmentCount, 1);

  // Any further consistent release is allowed: nothing ambiguous remains.
  const step3 = obs({ S: 'u32', T: 'u16' }, ['Report']);
  const r3 = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [...step1, ...step2],
    release: step3,
  });
  assert.equal(r3.status, 'allowed');
});

test('multiple secrets determined in one release are all reported', () => {
  const release = obs({ S: 'u32', T: 'u64' }, ['Device', 'Telemetry']);
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release,
  });
  assert.equal(result.status, 'blocked');
  assert.deepEqual(result.determined.map((d) => d.secret).sort(), ['S', 'T']);
  assert.equal(result.feasibleAssignmentCount, 1);
});

test('nested records, unions and arrays participate in feasibility', () => {
  const registry = {
    ...B,
    Inner: {
      kind: 'record',
      fields: [
        { name: 'open', type: 'u8', public: true },
        { name: 'core', type: 'K', public: false },
      ],
    },
    Cell: {
      kind: 'record',
      fields: [{ name: 'tick', type: 'u8', public: true }],
    },
    Choice: {
      kind: 'union',
      members: [
        { name: 'a', type: 'u16' },
        { name: 'b', type: 'u32' },
      ],
    },
    Outer: {
      kind: 'record',
      fields: [
        { name: 'inner', type: 'Inner', public: true },
        { name: 'vec', type: { kind: 'array', element: 'Cell', length: 3 }, public: true },
        { name: 'either', type: 'Choice', public: false },
      ],
    },
  };
  const secrets = { K: { candidates: ['u8', 'u32'] } };
  const release = [
    ...deriveObservations({
      registry,
      secrets,
      truth: { K: 'u32' },
      records: ['Outer'],
    }).values(),
  ];
  const result = releaseCheck({ registry, secrets, published: [], release });
  assert.equal(result.status, 'blocked');
  assert.deepEqual(result.possibleChoices.K, ['u32']);
  // Public paths through the nested record and the fixed-length array.
  const paths = release[0].offsets.map((o) => o.path);
  assert.ok(paths.includes('inner.open'));
  assert.ok(paths.includes('vec[0].tick'));
  assert.ok(paths.includes('vec[2].tick'));
});

test('duplicate and structurally identical candidates are normalized', () => {
  // Referring to the same named type twice, and an inline expression with the
  // same structure, collapses to a single candidate.
  const secrets = {
    S: {
      candidates: [
        'u8',
        'u8',
        { kind: 'basic', name: 'u8', size: 1, align: 1 },
      ],
    },
  };
  const { secrets: normalized } = validateSchema({ registry: B, secrets });
  assert.equal(normalized.S.length, 1);
  assert.equal(normalized.S[0].label, 'u8');
});

test('explicit duplicate labels are disambiguated instead of collapsing', () => {
  const secrets = {
    S: {
      candidates: [
        { kind: 'basic', name: 'same', size: 1, align: 1 },
        { kind: 'array', element: 'u8', length: 1, name: 'same' },
      ],
    },
  };
  const { secrets: normalized } = validateSchema({ registry: B, secrets });
  assert.equal(normalized.S.length, 2);
  assert.notEqual(normalized.S[0].label, normalized.S[1].label);
});

test('validation rejects unknown record references and bad truth', () => {
  assert.throws(
    () =>
      releaseCheck({
        registry: B,
        secrets: { S: { candidates: ['u8'] } },
        published: [],
        release: [{ record: 'Ghost', size: 1, offsets: [] }],
      }),
    /unknown record/,
  );
  assert.throws(
    () =>
      validateSchema({
        registry: B,
        secrets: { S: { candidates: ['u8', 'u16'] } },
        truth: { S: 'u32' },
      }),
    /not one of its candidates/,
  );
});

test('record-name releases require and honor the truth assignment', () => {
  assert.throws(
    () =>
      releaseCheck({
        registry: baseRegistry,
        secrets: baseSecrets,
        published: [],
        release: ['Device'],
      }),
    /truth assignment is required/,
  );
  const result = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release: ['Device'],
    truth: { S: 'u32', T: 'u16' },
  });
  assert.equal(result.status, 'blocked');
  assert.deepEqual(result.possibleChoices.S, ['u32']);
});

test('explicit observation objects and truth-derived releases are equivalent', () => {
  const truth = { S: 'u32', T: 'u16' };
  const explicit = obs(truth, ['Device']);
  const byName = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release: ['Device'],
    truth,
  });
  const byObs = releaseCheck({
    registry: baseRegistry,
    secrets: baseSecrets,
    published: [],
    release: explicit,
  });
  assert.equal(byName.status, byObs.status);
  assert.deepEqual(byName.possibleChoices, byObs.possibleChoices);
  assert.deepEqual(
    byName.determined[0].witnesses,
    byObs.determined[0].witnesses,
  );
});

test('a candidate may reference another secret name and still resolves per assignment', () => {
  const registry = {
    ...B,
    Holder: {
      kind: 'record',
      fields: [
        { name: 'tag', type: 'u8', public: true },
        { name: 'inner', type: 'Outer', public: false },
      ],
    },
  };
  const secrets = {
    Inner: { candidates: ['u8', 'u32'] },
    Outer: { candidates: ['Inner', 'u16'] },
  };
  const result = releaseCheck({
    registry,
    secrets,
    published: [],
    release: ['Holder'],
    truth: { Inner: 'u8', Outer: 'Inner' },
  });
  // Joint assignments: (u8,u8) and (u8,u16) match the truth observations;
  // the u32 branches do not, so Inner collapses to u8 and the release blocks.
  assert.equal(result.status, 'blocked');
  assert.deepEqual(result.possibleChoices.Inner, ['u8']);
});

test('a schema with no secrets treats every consistent release as allowed', () => {
  const release = obs({ S: 'u8', T: 'u16' }, ['Device']);
  // Strip secrets: resolve S/T concretely in the registry instead.
  const registry = {
    ...B,
    Device: {
      kind: 'record',
      fields: [
        { name: 'id', type: 'u8', public: true },
        { name: 'slot', type: 'u8', public: false },
        { name: 'seq', type: 'u8', public: true },
      ],
    },
  };
  const result = releaseCheck({ registry, secrets: {}, published: [], release });
  assert.equal(result.status, 'allowed');
  assert.deepEqual(result.possibleChoices, {});
  assert.equal(result.feasibleAssignmentCount, 1);

  // Without secrets, plain record names need no truth assignment either.
  const byName = releaseCheck({
    registry,
    secrets: {},
    published: [],
    release: ['Device'],
  });
  assert.equal(byName.status, 'allowed');
  assert.equal(byName.feasibleAssignmentCount, 1);
});
