import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  POLICIES,
  REASONS,
  evaluateReferrer,
} from '../src/policy.mjs';
import {
  normalizeStartUrl,
  isSameOrigin,
  isTlsDowngrade,
  effectivePort,
  parseUrl,
} from '../src/url.mjs';

test('start URL normalization strips userinfo and fragment, keeps query and path', () => {
  const u = normalizeStartUrl('https://user:pass@shop.example:443/a/b?x=1#frag');
  assert.equal(u.href, 'https://shop.example/a/b?x=1');
  assert.equal(u.username, '');
  assert.equal(u.password, '');
  assert.equal(u.hash, '');
  assert.equal(u.search, '?x=1');
});

test('host is lowercased/punycode-encoded and default ports collapse', () => {
  const a = parseUrl('https://A.Example.COM:443/');
  const b = parseUrl('https://a.example.com/');
  assert.equal(a.hostname, 'a.example.com');
  assert.equal(effectivePort(a), '443');
  assert.equal(effectivePort(b), '443');
  assert.ok(isSameOrigin(a, b));

  const idn1 = parseUrl('https://例え.jp/');
  const idn2 = parseUrl('https://xn--r8jz45g.jp/');
  assert.equal(idn1.hostname, 'xn--r8jz45g.jp');
  assert.ok(isSameOrigin(idn1, idn2));
});

test('same origin requires matching scheme, host and effective port', () => {
  const base = parseUrl('https://shop.example:8443/path');
  assert.ok(isSameOrigin(base, parseUrl('https://shop.example:8443/other')));
  assert.ok(!isSameOrigin(base, parseUrl('http://shop.example:8443/path'))); // scheme
  assert.ok(!isSameOrigin(base, parseUrl('https://other.example:8443/path'))); // host
  assert.ok(!isSameOrigin(base, parseUrl('https://shop.example:9443/path'))); // port
  // default-port equivalents
  assert.ok(isSameOrigin(parseUrl('http://h:80/'), parseUrl('http://h/')));
});

test('TLS downgrade detection covers https/wss -> http/ws only', () => {
  assert.ok(isTlsDowngrade(parseUrl('https://a/'), parseUrl('http://a/')));
  assert.ok(isTlsDowngrade(parseUrl('wss://a/'), parseUrl('ws://a/')));
  assert.ok(!isTlsDowngrade(parseUrl('http://a/'), parseUrl('https://a/'))); // upgrade
  assert.ok(!isTlsDowngrade(parseUrl('https://a/'), parseUrl('https://b/')));
});

test('unsafe-url sends the full sanitized URL', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p/a?x=1#f',
    targetUrl: 'https://b.example/',
    policy: 'unsafe-url',
  });
  assert.equal(r.level, 'full');
  assert.equal(r.value, 'https://a.example/p/a?x=1');
  assert.equal(r.reason, REASONS.POLICY_FULL_URL);
  assert.equal(r.nextCap, 'full');
});

test('origin always sends only the origin, even same-origin', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p?x=1',
    targetUrl: 'https://a.example/other',
    policy: 'origin',
  });
  assert.equal(r.level, 'origin');
  assert.equal(r.value, 'https://a.example/');
  assert.equal(r.reason, REASONS.POLICY_ORIGIN_ONLY);
  assert.equal(r.nextCap, 'origin');
});

test('same-origin policy: full on same origin, nothing cross-origin', () => {
  const same = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://a.example/q',
    policy: 'same-origin',
  });
  assert.equal(same.level, 'full');
  assert.equal(same.value, 'https://a.example/p');
  assert.equal(same.reason, REASONS.POLICY_SAME_ORIGIN_FULL);

  const cross = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://b.example/q',
    policy: 'same-origin',
  });
  assert.equal(cross.level, 'none');
  assert.equal(cross.value, null);
  assert.equal(cross.reason, REASONS.POLICY_SAME_ORIGIN_CLEARED_CROSS_ORIGIN);
});

test('strict-origin-when-cross-origin: full same-origin, origin cross-origin', () => {
  const same = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://a.example/q',
    policy: 'strict-origin-when-cross-origin',
  });
  assert.equal(same.level, 'full');
  assert.equal(same.value, 'https://a.example/p');

  const cross = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://b.example/q',
    policy: 'strict-origin-when-cross-origin',
  });
  assert.equal(cross.level, 'origin');
  assert.equal(cross.value, 'https://a.example/');
  assert.equal(cross.reason, REASONS.POLICY_CROSS_ORIGIN_ORIGIN);
});

test('no-referrer never sends anything', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://a.example/q',
    policy: 'no-referrer',
  });
  assert.equal(r.level, 'none');
  assert.equal(r.value, null);
  assert.equal(r.reason, REASONS.POLICY_NO_REFERRER);
  assert.equal(r.nextCap, 'none');
});

test('TLS downgrade clears even under unsafe-url and records the trail', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'http://b.example/q',
    policy: 'unsafe-url',
  });
  assert.equal(r.value, null);
  assert.equal(r.level, 'none');
  assert.equal(r.downgrade, true);
  assert.equal(r.reason, REASONS.TLS_DOWNGRADE_CLEARED);
  assert.deepEqual(r.reasonTrail, [
    REASONS.POLICY_FULL_URL,
    REASONS.TLS_DOWNGRADE_CLEARED,
  ]);
  assert.equal(r.nextCap, 'none');
});

test('sticky cap: origin cap suppresses a later full-URL policy', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p?x=1',
    targetUrl: 'https://a.example/q',
    policy: 'unsafe-url',
    cap: 'origin',
  });
  assert.equal(r.level, 'origin');
  assert.equal(r.value, 'https://a.example/');
  assert.equal(r.reason, REASONS.STICKY_CAP_REDUCED_TO_ORIGIN);
  assert.equal(r.capApplied, true);
  assert.equal(r.nextCap, 'origin');
});

test('sticky cap: none cap stays empty under any looser policy', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://a.example/q',
    policy: 'unsafe-url',
    cap: 'none',
  });
  assert.equal(r.level, 'none');
  assert.equal(r.value, null);
  assert.equal(r.reason, REASONS.STICKY_CAP_CLEARED);
  assert.equal(r.nextCap, 'none');
});

test('a full cap never downgrades an origin-level policy result', () => {
  const r = evaluateReferrer({
    startUrl: 'https://a.example/p',
    targetUrl: 'https://b.example/',
    policy: 'origin',
    cap: 'full',
  });
  assert.equal(r.level, 'origin');
  assert.equal(r.capApplied, false);
  assert.equal(r.nextCap, 'origin');
});

test('invalid policy, cap and URL inputs throw', () => {
  assert.throws(
    () => evaluateReferrer({ startUrl: 'https://a/', targetUrl: 'https://b/', policy: 'bogus' }),
    /unknown referrer policy/,
  );
  assert.throws(
    () =>
      evaluateReferrer({
        startUrl: 'https://a/',
        targetUrl: 'https://b/',
        policy: 'origin',
        cap: 'maybe',
      }),
    /cap must be/,
  );
  assert.throws(() => parseUrl('not a url'), /Invalid URL/);
  assert.throws(() => parseUrl('file:///etc/hosts'), /unsupported non-navigable scheme/);
});

test('all five required policies are exported', () => {
  assert.deepEqual([...POLICIES].sort(), [
    'no-referrer',
    'origin',
    'same-origin',
    'strict-origin-when-cross-origin',
    'unsafe-url',
  ].sort());
});
