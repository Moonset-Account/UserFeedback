#!/usr/bin/env node
// Offline, synthetic demo of the multicast-tree fragmenter.
// Run: node examples/scenario.mjs
//
// Scenario (the pitfall described in the task statement):
//   A 16-byte frame, each fragment has a 2-byte header and the last fragment
//   is aligned to a 4-byte boundary (wire length rounded up).
//
//   src --trunk cap 8  w1--> hub
//                             |-- wide  cap 16 w1 --> rWide
//                             |-- narrow cap 4  w1 --> rNarrow (narrow link near leaf)
//
// Naive "source slices at the global minimum cap (4)" puts 4 fragments on every
// edge. The exact optimizer keeps a coarse source partition at the trunk cap
// (boundary 8) and refines only the narrow leaf edge.

import { solveMulticastTree } from '../src/index.js';

const request = {
  frame: { size: 16, headerSize: 2, alignment: 4, alignmentBase: 'wire' },
  tree: {
    root: 'src',
    nodes: ['src', 'hub', 'rWide', 'rNarrow'],
    receivers: ['rWide', 'rNarrow'],
    edges: [
      { id: 'trunk', from: 'src', to: 'hub', maxPayload: 8, weight: 1 },
      { id: 'wide', from: 'hub', to: 'rWide', maxPayload: 16, weight: 1 },
      { id: 'narrow', from: 'hub', to: 'rNarrow', maxPayload: 4, weight: 1 },
    ],
  },
};

const result = solveMulticastTree(request);

const fmt = (n) => String(n).padStart(3);

console.log('Multicast tree fragmentation — synthetic scenario');
console.log('Frame:', JSON.stringify(result.frame), ' masks enumerated:', result.maskCount);
console.log('Source boundaries (common B0):', result.sourceBoundaries.join(' '));
console.log('');
console.log('edge    cap w  boundaries                 frags  hdr  pad  wire  cost');
for (const p of result.edgePlans) {
  console.log(
    `${p.edgeId.padEnd(6)} ${String(p.maxPayload).padStart(2)} ${String(p.weight).padStart(1)}  `
    + `[${p.boundaries.join(',')}]`.padEnd(26)
    + `${String(p.fragmentCount).padStart(4)}  ${String(p.headerBytes).padStart(3)}  `
    + `${String(p.paddingBytes).padStart(3)}  ${fmt(p.wireBytes)}  ${fmt(p.cost)}`,
  );
}
console.log('');
console.log(`Optimum total cost (weighted actual bytes): ${result.totalCost}`);
console.log(`  total wire bytes across edges:            ${result.totalWireBytes}`);
console.log(`  total header bytes across edges:          ${result.totalHeaderBytes}`);
console.log(`  total alignment padding across edges:     ${result.totalPaddingBytes}`);
console.log('');
console.log(`Naive uniform global-min-cap baseline:      ${result.baseline.totalCost}`
  + ` (boundaries [${result.baseline.sourceBoundaries.join(',')}])`);
console.log(`Savings from hierarchical refinement:       ${result.baseline.savingsVsUniform}`
  + ` (${(result.baseline.savingsRatio * 100).toFixed(1)}% lower than naive)`);
console.log('');
console.log('All receivers reconstruct the 16-byte frame; tests/ cover reassembly.');
