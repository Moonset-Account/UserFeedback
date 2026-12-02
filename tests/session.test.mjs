import { test } from 'node:test';
import assert from 'node:assert/strict';

import { ReferrerNavigator, Navigation, REASONS } from '../src/index.mjs';

test('a redirect chain shares one navigation id and one sticky cap', () => {
  const nav = new ReferrerNavigator();
  const chain = nav.navigate(
    'https://shop.example/list?q=1#section',
    'https://ads.example/pixel',
    { policy: 'strict-origin-when-cross-origin' },
  );
  // hop 1: cross-origin -> origin only; cap drops to origin.
  assert.equal(chain.hops[0].emittedReferrer, 'https://shop.example/');
  assert.equal(chain.hops[0].capAfterHop, 'origin');

  // response switches to the loosest policy; cap still blocks the path.
  const hop2 = chain.followRedirect('https://cdn.example/track', {
    nextPolicy: 'unsafe-url',
  });
  assert.equal(hop2.emittedReferrer, 'https://shop.example/');
  assert.equal(hop2.level, 'origin');
  // cross-origin strict policy itself yields origin, so no cap reduction yet
  assert.equal(hop2.reason, REASONS.POLICY_CROSS_ORIGIN_ORIGIN);
  assert.equal(hop2.capApplied, false);
  assert.equal(hop2.policyAtHop, 'strict-origin-when-cross-origin');
  assert.equal(hop2.nextPolicy, 'unsafe-url');
  assert.equal(hop2.kind, 'redirect');
  assert.equal(chain.currentCap, 'origin');

  // hop 3 runs under unsafe-url same-origin: now the cap visibly bites.
  const hop3 = chain.followRedirect('https://shop.example/final');
  assert.equal(hop3.policyAtHop, 'unsafe-url');
  assert.equal(hop3.emittedReferrer, 'https://shop.example/');
  assert.equal(hop3.reason, REASONS.STICKY_CAP_REDUCED_TO_ORIGIN);
  assert.equal(hop3.capApplied, true);
  assert.equal(hop3.backToStartOrigin, true);
  assert.equal(hop3.sameOrigin, true);

  assert.equal(chain.hops.length, 3);
  assert.ok(chain.hops.every((h) => h.navigationId === chain.id));
  assert.deepEqual(
    chain.redirects().map((h) => h.hop),
    [2, 3],
  );
});

test('once cleared, no later loose policy can restore anything in the chain', () => {
  const chain = new Navigation('https://a.example/path', 'same-origin');
  chain.start('https://b.example/x', { nextPolicy: 'unsafe-url' });
  // same-origin policy cross-origin -> none, cap none.
  assert.equal(chain.hops[0].emittedReferrer, null);
  assert.equal(chain.currentCap, 'none');

  const hop2 = chain.followRedirect('https://a.example/welcome-back');
  assert.equal(hop2.policyAtHop, 'unsafe-url');
  assert.equal(hop2.emittedReferrer, null);
  assert.equal(hop2.reason, REASONS.STICKY_CAP_CLEARED);
  assert.equal(hop2.backToStartOrigin, true);
});

test('redirect back to the original site is distinguishable from a user click on the new page', () => {
  const navigator = new ReferrerNavigator();

  // Case A: server-side redirect chain returning to the start origin — one id.
  const chain = navigator.beginNavigation('https://shop.example/home', 'strict-origin-when-cross-origin');
  chain.start('https://login.example/enter');
  chain.followRedirect('https://shop.example/dashboard');
  const backViaRedirect = chain.hopsBackToStartOrigin();
  assert.equal(backViaRedirect.length, 1);
  assert.equal(backViaRedirect[0].kind, 'redirect');
  assert.equal(backViaRedirect[0].navigationId, chain.id);
  assert.equal(backViaRedirect[0].parentId, null);

  // Case B: user clicks a link on the delivered page — new navigation, new start.
  const click = navigator.beginFromPage(
    chain,
    'https://shop.example/dashboard',
    'strict-origin-when-cross-origin',
  );
  click.start('https://partner.example/deal');
  click.followRedirect('https://partner.example/confirmation');
  assert.notEqual(click.id, chain.id);
  assert.equal(click.parentId, chain.id);
  assert.equal(click.startUrl.href, 'https://shop.example/dashboard');
  assert.equal(click.hops[0].emittedReferrer, 'https://shop.example/');
  assert.equal(click.hops[0].kind, 'initial-request');
  assert.equal(click.hops[0].trigger, 'link-click');
  assert.equal(click.currentCap, 'origin');

  // Record-level separation: every hop of a redirect chain keeps the chain's
  // own id and no parent; the user click forms a separate, parented chain.
  assert.ok(
    chain.redirects().every((r) => r.navigationId === chain.id && r.parentId === null),
  );
  assert.deepEqual(
    navigator.userInitiatedRecords().map((r) => r.navigationId),
    [click.id, click.id],
  );
  assert.ok(
    navigator.userInitiatedRecords().every((r) => r.parentId === chain.id),
  );
  assert.equal(navigator.allRecords().length, 4);
  assert.equal(new Set(navigator.allRecords().map((r) => r.navigationId)).size, 2);
});

test('a new navigation resets the cap even after a fully cleared parent chain', () => {
  const parent = new Navigation('https://a.example/secret', 'no-referrer');
  parent.start('https://b.example/mid');
  assert.equal(parent.currentCap, 'none');

  const child = new ReferrerNavigator().beginFromPage(parent, 'https://b.example/mid', 'unsafe-url');
  child.start('https://c.example/landing');
  assert.equal(child.currentCap, 'full');
  assert.equal(child.hops[0].emittedReferrer, 'https://b.example/mid');
});

test('per-response policy changes apply to the next hop only', () => {
  const chain = new Navigation('https://a.example/p', 'unsafe-url');
  chain.start('https://a.example/1', { nextPolicy: 'origin' });
  assert.equal(chain.hops[0].emittedReferrer, 'https://a.example/p'); // hop1 used unsafe-url
  assert.equal(chain.currentCap, 'full');

  const hop2 = chain.followRedirect('https://a.example/2', { nextPolicy: 'no-referrer' });
  assert.equal(hop2.policyAtHop, 'origin');
  assert.equal(hop2.emittedReferrer, 'https://a.example/');
  assert.equal(chain.currentCap, 'origin');

  // no-referrer clears this hop and pushes the sticky cap all the way down.
  const hop3 = chain.followRedirect('https://a.example/3', { nextPolicy: 'unsafe-url' });
  assert.equal(hop3.policyAtHop, 'no-referrer');
  assert.equal(hop3.emittedReferrer, null);
  assert.equal(chain.currentCap, 'none');

  // the loosest policy cannot restore anything after the cap hit none.
  const hop4 = chain.followRedirect('https://a.example/4');
  assert.equal(hop4.policyAtHop, 'unsafe-url');
  assert.equal(hop4.emittedReferrer, null);
  assert.equal(hop4.reason, REASONS.STICKY_CAP_CLEARED);
});

test('TLS downgrade inside a redirect chain clears and sticks for later hops', () => {
  const chain = new Navigation('https://secure.example/p', 'unsafe-url');
  chain.start('https://secure.example/1', { nextPolicy: 'unsafe-url' });
  assert.equal(chain.hops[0].emittedReferrer, 'https://secure.example/p');

  const downgradeHop = chain.followRedirect('http://insecure.example/2');
  assert.equal(downgradeHop.tlsDowngrade, true);
  assert.equal(downgradeHop.emittedReferrer, null);
  assert.equal(downgradeHop.reason, REASONS.TLS_DOWNGRADE_CLEARED);
  assert.equal(chain.currentCap, 'none');

  // even upgrading back to https cannot restore the value
  const back = chain.followRedirect('https://secure.example/3');
  assert.equal(back.tlsDowngrade, false);
  assert.equal(back.emittedReferrer, null);
  assert.equal(back.reason, REASONS.STICKY_CAP_CLEARED);
});

test('relative redirect locations resolve against the previous hop target', () => {
  const chain = new Navigation('https://a.example/start', 'unsafe-url');
  chain.start('https://b.example/dir/page');
  const hop2 = chain.followRedirect('../other?z=2');
  assert.equal(hop2.targetUrl, 'https://b.example/other?z=2');

  const hop3 = chain.followRedirect('/absolute/path');
  assert.equal(hop3.targetUrl, 'https://b.example/absolute/path');
});

test('referrer source stays the original start URL across the whole chain', () => {
  const chain = new Navigation('https://start.example/origin/path?k=v', 'unsafe-url');
  chain.start('https://mid.example/a');
  chain.followRedirect('https://end.example/b');
  assert.ok(
    chain.hops.every((h) => h.startUrl === 'https://start.example/origin/path?k=v'),
  );
  assert.equal(chain.hops[1].emittedReferrer, 'https://start.example/origin/path?k=v');
});

test('userinfo/fragment on the start address never leak into emitted values', () => {
  const chain = new Navigation(
    'https://user:pw@a.example/p#frag',
    'unsafe-url',
  );
  chain.start('https://b.example/x');
  assert.equal(chain.startUrl.href, 'https://a.example/p');
  assert.equal(chain.hops[0].emittedReferrer, 'https://a.example/p');
});

test('default navigator policy is strict-origin-when-cross-origin', () => {
  const navigator = new ReferrerNavigator();
  const nav = navigator.navigate('https://a.example/p', 'https://b.example/');
  assert.equal(nav.initialPolicy, 'strict-origin-when-cross-origin');
  assert.equal(nav.hops[0].emittedReferrer, 'https://a.example/');
});

test('lifecycle and validation errors', () => {
  const nav = new Navigation('https://a.example/', 'origin');
  assert.throws(() => nav.followRedirect('https://b.example/'), /call start\(\)/);
  nav.start('https://b.example/');
  assert.throws(() => nav.start('https://c.example/'), /already started/);
  assert.throws(
    () => nav.followRedirect('https://c.example/', { nextPolicy: 'nope' }),
    /unknown referrer policy/,
  );
  assert.throws(
    () => new Navigation('https://a.example/', 'nope'),
    /unknown referrer policy/,
  );
  assert.throws(
    () => new ReferrerNavigator('nope'),
    /unknown referrer policy/,
  );
  assert.throws(
    () => new ReferrerNavigator().beginFromPage({}, 'https://a.example/'),
    /Navigation instance/,
  );
});

test('end-to-end mixed chain records every hop with reasons and caps', () => {
  const chain = new Navigation('https://a.example/page?x=1', 'strict-origin-when-cross-origin');
  chain.start('https://a.example/same', { nextPolicy: 'origin' });           // full, cap full
  chain.followRedirect('https://b.example/cross', { nextPolicy: 'unsafe-url' }); // origin, cap origin
  chain.followRedirect('https://a.example/back');                            // capped to origin

  assert.deepEqual(
    chain.hops.map((h) => h.emittedReferrer),
    [
      'https://a.example/page?x=1',
      'https://a.example/',
      'https://a.example/',
    ],
  );
  assert.deepEqual(
    chain.hops.map((h) => h.reason),
    [
      REASONS.POLICY_SAME_ORIGIN_FULL,
      REASONS.POLICY_ORIGIN_ONLY,
      REASONS.STICKY_CAP_REDUCED_TO_ORIGIN,
    ],
  );
  assert.deepEqual(
    chain.hops.map((h) => h.capAfterHop),
    ['full', 'origin', 'origin'],
  );
});
