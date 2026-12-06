#!/usr/bin/env node
// Offline demo: the adjacency-ligature scenario.
// Run from the workspace root:  node examples/demo.mjs
// No network access and no third-party dependencies.
//
// This mirrors test/adjacency-ligature.test.js and uses the exact hand-verified
// widths: every character advances 100 units; the "ff" ligature has advance
// 140 (adjustment -60). The two name tokens are directly adjacent (sep: ''),
// so "af" + "fc" compose to "affc" and the cross-boundary "ff" ligature fires.

import { planSubstitution, verifyPlanCredentials } from '../src/index.js';

const metrics = {
  defaultCharWidth: 100,
  charWidths: { ' ': 100 },
  ligatures: [{ id: 'ff-cross-boundary', pattern: 'ff', width: 140, priority: 10 }],
};

const request = {
  body: [
    { id: 'nora', text: 'Nora', sep: '' },
    { id: 'owen', text: 'Owen' },
    { id: 'z-word', text: 'z' },
    { id: 'q-word', text: 'q' },
  ],
  names: [
    { id: 'n1', text: 'Nora' },
    { id: 'n2', text: 'Owen' },
  ],
  candidates: ['af', 'fc', 'dddddd'],
  layout: { lineWidth: 350 },
  originalLineEnds: [1, 3],
};

const plan = planSubstitution(request);

if (!plan.ok) {
  console.error('No feasible plan:', plan.diagnostics.message);
  process.exitCode = 1;
} else {
  const verification = verifyPlanCredentials(plan, metrics);
  console.log('Selected assignment:');
  for (const a of plan.assignment) {
    console.log(`  ${a.nameId} -> ${a.pseudonym} (${a.replacementCharacters} replacement chars)`);
  }
  console.log('Total replacement characters:', plan.cost.totalReplacementChars);
  console.log('Vendor-facing fictional text (reproduced line breaks):');
  console.log(plan.fictionalText.split('\n').map((line) => `  | ${line}`).join('\n'));
  console.log('Per-line width credentials:');
  for (const line of plan.lines) {
    const cross = line.boundaryLigatures.map(
      (l) => `${l.ruleId}@tokens[${l.tokenSpan.join(',')}] adjustment=${l.adjustment}`,
    );
    console.log(
      `  line ${line.lineIndex}: width=${line.width}/${line.lineWidth} slack=${line.slack} ` +
        `digest=${line.credential.digest.slice(0, 12)}… crossLigatures=[${cross.join('; ')}]`,
    );
  }
  console.log('Credential verification:', verification.ok ? 'PASS' : 'FAIL');
  console.log('Manifest digest:', plan.manifest.digest);
}
