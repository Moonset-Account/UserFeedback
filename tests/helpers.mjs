/**
 * Shared synthetic-data helpers for the test suite.
 * No network, no external data: every fixture is defined inline.
 */

import { createStudio } from "../src/index.js";

/**
 * Find a needle in a string and return its half-open code-point range.
 * `occurrence` selects which occurrence (0-based).
 */
export function cpRange(text, needle, occurrence = 0) {
  const chars = Array.from(text);
  const needleChars = Array.from(needle);
  let hits = 0;
  for (let i = 0; i + needleChars.length <= chars.length; i += 1) {
    let match = true;
    for (let j = 0; j < needleChars.length; j += 1) {
      if (chars[i + j] !== needleChars[j]) {
        match = false;
        break;
      }
    }
    if (match) {
      if (hits === occurrence) return { start: i, end: i + needleChars.length };
      hits += 1;
    }
  }
  throw new Error(`cpRange: needle ${JSON.stringify(needle)} not found (occurrence ${occurrence}) in ${JSON.stringify(text)}`);
}

/** Assert a rendered view contains no trace of any forbidden substring. */
export function assertNoLeak(assert, view, forbiddenSubstrings) {
  for (const secret of forbiddenSubstrings) {
    assert.ok(
      !view.text?.includes(secret),
      `rendered text must not contain secret ${JSON.stringify(secret)}; got ${JSON.stringify(view.text)}`,
    );
  }
}

/**
 * Standard narrative fixture used across clause-focused tests:
 *
 *   O  original annotation with a character-restricted "ROOT-SECRET" segment
 *   S  middle annotation quoting O's secret
 *   R  top reply/annotation quoting S's secret
 *
 * Returns the studio plus handy ranges.
 */
export function buildChainFixture(overrides = {}) {
  const readers = overrides.readers ?? [
    { id: "alice", groups: ["sec"] },
    { id: "bob", groups: [] },
    { id: "auditor-1", roles: ["auditor"] },
  ];

  const oText = "原始版本：ROOT-SECRET 请勿外传";
  const oSecret = cpRange(oText, "ROOT-SECRET");
  const sText = "中转批注引用：ROOT-SECRET";
  const sSecret = cpRange(sText, "ROOT-SECRET");
  const rText = "顶层批注引用：ROOT-SECRET";
  const rSecret = cpRange(rText, "ROOT-SECRET");

  const studio = createStudio({
    readers,
    annotations: [
      {
        id: "O",
        author: "originator",
        audience: ["*"],
        text: oText,
        ops: [{ type: "acl", start: oSecret.start, end: oSecret.end, audience: ["sec"] }],
      },
      {
        id: "S",
        author: "middle",
        audience: ["*"],
        text: sText,
        ops: [
          {
            type: "quote",
            start: sSecret.start,
            end: sSecret.end,
            source: { annotationId: "O", version: 1, start: oSecret.start, end: oSecret.end },
          },
        ],
      },
      {
        id: "R",
        author: "top",
        audience: ["*"],
        text: rText,
        ops: [
          {
            type: "quote",
            start: rSecret.start,
            end: rSecret.end,
            source: { annotationId: "S", version: 1, start: sSecret.start, end: sSecret.end },
          },
        ],
      },
    ],
    authChanges: overrides.authChanges ?? [],
  });

  return {
    studio,
    ranges: { oSecret, sSecret, rSecret },
    texts: { oText, sText, rText },
  };
}
