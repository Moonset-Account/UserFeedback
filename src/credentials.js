// Per-line width credentials.
//
// A line receipt is a self-contained, recomputable proof: it records the exact
// composed line string, the metric fingerprint, every width component with
// token-boundary attribution, and a SHA-256 digest over the canonical proof.
// `verifyLineReceipt` recomputes the measurement from `receipt.rendered` and
// re-checks the digest, so an independent reviewer can verify offline.

import { createHash } from 'node:crypto';
import {
  canonNumber,
  measureText,
  metricsFingerprint,
  normalizeMetrics,
  stableStringify,
} from './metrics.js';

const FIT_EPS = 1e-9;

function sha256(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

function annotateSpan(composed, start, length) {
  const owners = [];
  for (let p = start; p < start + length; p += 1) {
    owners.push(composed.owners[p]);
  }
  const tokenSpan = [...new Set(owners.map((o) => o.tokenIndex))].sort((a, b) => a - b);
  const internalWord = owners.every((o) => o.part === 'word') && tokenSpan.length === 1;
  return { tokenSpan, internalWord };
}

/**
 * Build a credential receipt for one laid-out line.
 *
 * @param {object} args
 * @param {number} args.lineIndex
 * @param {number[]} args.tokenIndices logical token indices contained in the line
 * @param {object} args.composed result of composeLine()
 * @param {object} args.measurement result of measureText() on the composed stream
 * @param {object} args.metrics normalized or raw metric table
 * @param {number} args.lineWidth configured measure
 */
export function buildLineReceipt({
  lineIndex,
  tokenIndices,
  composed,
  measurement,
  metrics,
  lineWidth,
}) {
  const m = normalizeMetrics(metrics);
  const lw = canonNumber(lineWidth);

  const rows = new Map();
  for (const ti of tokenIndices) {
    rows.set(ti, {
      tokenIndex: ti,
      text: '',
      baseWidth: 0,
      internalAdjustment: 0,
    });
  }

  let wordBaseWidth = 0;
  let glueBaseWidth = 0;
  measurement.chars.forEach((chEvent, pos) => {
    const owner = composed.owners[pos];
    if (!owner) throw new Error('composition/measurement length mismatch');
    const row = rows.get(owner.tokenIndex);
    if (!row) throw new Error(`char owner token ${owner.tokenIndex} not in line`);
    if (owner.part === 'word') {
      row.baseWidth = canonNumber(row.baseWidth + chEvent.width);
      wordBaseWidth = canonNumber(wordBaseWidth + chEvent.width);
    } else {
      glueBaseWidth = canonNumber(glueBaseWidth + chEvent.width);
    }
  });

  // Recover each row's rendered text from the composed word segments.
  for (const ti of tokenIndices) {
    const row = rows.get(ti);
    const wordChars = [];
    measurement.chars.forEach((chEvent, pos) => {
      const owner = composed.owners[pos];
      if (owner.tokenIndex === ti && owner.part === 'word') wordChars.push(chEvent.char);
    });
    row.text = wordChars.join('');
  }

  const annotatedKernings = measurement.kernings.map((k) => {
    const span = annotateSpan(composed, k.at, 2);
    return {
      ...k,
      tokenSpan: span.tokenSpan,
      boundary: !span.internalWord,
    };
  });

  const annotatedLigatures = measurement.ligatures.map((l) => {
    const span = annotateSpan(composed, l.at, l.length);
    return {
      ...l,
      tokenSpan: span.tokenSpan,
      boundary: !span.internalWord,
      crossesTokens: span.tokenSpan.length > 1,
    };
  });

  let internalAdjustmentTotal = 0;
  let boundaryAdjustmentTotal = 0;
  for (const k of annotatedKernings) {
    if (k.boundary) boundaryAdjustmentTotal = canonNumber(boundaryAdjustmentTotal + k.amount);
    else {
      internalAdjustmentTotal = canonNumber(internalAdjustmentTotal + k.amount);
      const row = rows.get(k.tokenSpan[0]);
      row.internalAdjustment = canonNumber(row.internalAdjustment + k.amount);
    }
  }
  for (const l of annotatedLigatures) {
    if (l.boundary) {
      boundaryAdjustmentTotal = canonNumber(boundaryAdjustmentTotal + l.adjustment);
    } else {
      internalAdjustmentTotal = canonNumber(internalAdjustmentTotal + l.adjustment);
      const row = rows.get(l.tokenSpan[0]);
      row.internalAdjustment = canonNumber(row.internalAdjustment + l.adjustment);
    }
  }

  const tokenWidths = [...rows.values()].map((r) => ({
    tokenIndex: r.tokenIndex,
    text: r.text,
    baseWidth: r.baseWidth,
    internalAdjustment: r.internalAdjustment,
    advance: canonNumber(r.baseWidth + r.internalAdjustment),
  }));

  const reconciliation = {
    wordBaseWidth,
    glueBaseWidth,
    internalAdjustmentTotal,
    boundaryAdjustmentTotal,
    recomputedWidth: canonNumber(
      wordBaseWidth + glueBaseWidth + internalAdjustmentTotal + boundaryAdjustmentTotal,
    ),
    measuredWidth: measurement.width,
    matches:
      Math.abs(
        canonNumber(
          wordBaseWidth + glueBaseWidth + internalAdjustmentTotal + boundaryAdjustmentTotal,
        ) - measurement.width,
      ) < 1e-6,
  };

  const boundaryKernings = annotatedKernings.filter((k) => k.boundary);
  const boundaryLigatures = annotatedLigatures.filter((l) => l.boundary);

  const proof = {
    v: 1,
    kind: 'standin-line-width-credential',
    lineIndex,
    lineWidth: lw,
    rendered: measurement.text,
    width: measurement.width,
    totals: {
      baseWidth: measurement.baseWidth,
      kerningTotal: measurement.kerningTotal,
      ligatureAdjustmentTotal: measurement.ligatureAdjustmentTotal,
    },
    reconciliation,
    tokenIndices: [...tokenIndices],
    tokenWidths,
    kernings: annotatedKernings,
    ligatures: annotatedLigatures,
    boundaryKernings,
    boundaryLigatures,
    metricsFingerprint: metricsFingerprint(m),
  };

  const canonical = stableStringify(proof);
  const digest = sha256(canonical);
  const width = measurement.width;

  return {
    lineIndex,
    tokenIndices: [...tokenIndices],
    rendered: measurement.text,
    width,
    lineWidth: lw,
    slack: canonNumber(lw - width),
    fits: width <= lw + FIT_EPS,
    baseWidth: measurement.baseWidth,
    kerningTotal: measurement.kerningTotal,
    ligatureAdjustmentTotal: measurement.ligatureAdjustmentTotal,
    tokenWidths,
    kernings: annotatedKernings,
    ligatures: annotatedLigatures,
    boundaryKernings,
    boundaryLigatures,
    reconciliation,
    proof,
    credential: { alg: 'sha256', digest, canonical },
  };
}

/**
 * Independently verify a receipt against a metric table: re-shape
 * `receipt.rendered`, compare the width, the metric fingerprint and the
 * canonical digest.
 */
export function verifyLineReceipt(receipt, metrics) {
  if (!receipt || typeof receipt !== 'object') {
    throw new TypeError('receipt must be a line receipt object');
  }
  const m = normalizeMetrics(metrics);
  const measured = measureText(receipt.rendered, m);
  const recomputedFingerprint = metricsFingerprint(m);
  const recomputedCanonical = stableStringify(receipt.proof);
  const recomputedDigest = sha256(recomputedCanonical);

  const widthOk = Math.abs(measured.width - receipt.width) < 1e-6;
  const fingerprintOk = receipt.proof?.metricsFingerprint === recomputedFingerprint;
  const digestOk = receipt.credential?.digest === recomputedDigest;
  const canonicalOk = receipt.credential?.canonical === recomputedCanonical;
  const reconciliationOk = receipt.reconciliation?.matches === true;

  return {
    ok: widthOk && fingerprintOk && digestOk && canonicalOk && reconciliationOk,
    widthOk,
    fingerprintOk,
    digestOk,
    canonicalOk,
    reconciliationOk,
    recomputedWidth: measured.width,
    recomputedDigest,
    recomputedFingerprint,
  };
}

/** Build the document-level manifest chaining all line credentials. */
export function buildManifest(lines) {
  const entries = lines.map((r) => ({
    lineIndex: r.lineIndex,
    tokenIndices: [...r.tokenIndices],
    width: r.width,
    fits: r.fits,
    digest: r.credential.digest,
  }));
  const payload = {
    v: 1,
    kind: 'standin-line-manifest',
    lineCount: lines.length,
    lines: entries,
  };
  const canonical = stableStringify(payload);
  return {
    alg: 'sha256',
    digest: sha256(canonical),
    canonical,
    lines: entries,
  };
}
