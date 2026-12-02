// Navigation sessions: redirect chains vs. genuinely new navigations.
//
// A Navigation is one user-level navigation plus every server redirect it
// walks through. All hops share:
//   - the same sanitized start URL (the original document's URL, which stays
//     the referrer *source* across redirects, matching browser behavior),
//   - one sticky detail cap.
// A new navigation started from an intermediate page gets its own start URL,
// its own cap reset to 'full', and its own id/records — so callers can tell
// "redirect chain back to the original site" apart from "user clicked a link
// on the new page".

import { evaluateReferrer, POLICIES, REASONS } from './policy.mjs';
import { isSameOrigin, normalizeStartUrl, parseUrl } from './url.mjs';

export { POLICIES, REASONS };

let navigationSeq = 0;

export class Navigation {
  /**
   * @param {string|URL} startUrl
   * @param {string} initialPolicy
   * @param {object} [opts]
   * @param {string} [opts.trigger]   e.g. 'link-click', 'form-submit', 'script'
   * @param {string} [opts.parentId]  id of the navigation whose page started this one
   */
  constructor(startUrl, initialPolicy, opts = {}) {
    if (!POLICIES.includes(initialPolicy)) {
      throw new TypeError(`unknown referrer policy: ${String(initialPolicy)}`);
    }
    this.id = `nav-${++navigationSeq}`;
    this.startUrl = normalizeStartUrl(startUrl);
    this.startOrigin = this._originOf(this.startUrl);
    this.policy = initialPolicy;
    this.initialPolicy = initialPolicy;
    this.cap = 'full';
    this.trigger = opts.trigger ?? 'initial';
    this.parentId = opts.parentId ?? null;
    /** @type {Array<object>} every hop actually emitted, in order */
    this.hops = [];
  }

  _originOf(url) {
    return `${url.protocol}//${url.hostname}${url.port ? `:${url.port}` : ''}`;
  }

  _record(target, result, policyAtHop, nextPolicy) {
    const hopNo = this.hops.length + 1;
    const record = {
      navigationId: this.id,
      hop: hopNo,
      kind: hopNo === 1 ? 'initial-request' : 'redirect',
      trigger: this.trigger,
      parentId: this.parentId,
      startUrl: this.startUrl.href,
      targetUrl: target.href,
      policyAtHop,
      nextPolicy: nextPolicy ?? policyAtHop,
      emittedReferrer: result.value,
      level: result.level,
      reason: result.reason,
      reasonTrail: result.reasonTrail,
      policyReason: result.policyReason,
      capApplied: result.capApplied,
      sameOrigin: result.sameOrigin,
      tlsDowngrade: result.downgrade,
      capBeforeHop: this.cap,
      capAfterHop: result.nextCap,
      // Convenience flags for the "redirect back to original site" use case.
      backToStartOrigin: isSameOrigin(this.startUrl, target),
    };
    this.hops.push(record);
    return record;
  }

  /**
   * Emit the first request of this navigation.
   * @param {string|URL} targetUrl
   * @param {object} [opts]
   * @param {string} [opts.nextPolicy] policy set by the response (applies to hop 2)
   */
  start(targetUrl, opts = {}) {
    if (this.hops.length !== 0) {
      throw new Error('navigation already started; use followRedirect()');
    }
    if (opts.nextPolicy !== undefined && !POLICIES.includes(opts.nextPolicy)) {
      throw new TypeError(`unknown referrer policy: ${String(opts.nextPolicy)}`);
    }
    const target = parseUrl(targetUrl);
    const result = evaluateReferrer({
      startUrl: this.startUrl,
      targetUrl: target,
      policy: this.policy,
      cap: this.cap,
    });
    const record = this._record(target, result, this.policy, opts.nextPolicy);
    this.cap = result.nextCap;
    if (opts.nextPolicy !== undefined) {
      this.policy = opts.nextPolicy;
    }
    return record;
  }

  /**
   * Follow a server redirect. `location` may be relative (resolved against the
   * previous hop target). The response may again change the next hop's policy.
   * @param {string|URL} location
   * @param {object} [opts]
   * @param {string} [opts.nextPolicy] policy delivered on this response
   */
  followRedirect(location, opts = {}) {
    if (this.hops.length === 0) {
      throw new Error('call start() before followRedirect()');
    }
    if (opts.nextPolicy !== undefined && !POLICIES.includes(opts.nextPolicy)) {
      throw new TypeError(`unknown referrer policy: ${String(opts.nextPolicy)}`);
    }
    const previousTarget = parseUrl(this.hops[this.hops.length - 1].targetUrl);
    const target = parseUrl(location, previousTarget);
    const result = evaluateReferrer({
      startUrl: this.startUrl,
      targetUrl: target,
      policy: this.policy,
      cap: this.cap,
    });
    const record = this._record(target, result, this.policy, opts.nextPolicy);
    this.cap = result.nextCap;
    if (opts.nextPolicy !== undefined) {
      this.policy = opts.nextPolicy;
    }
    return record;
  }

  get currentCap() {
    return this.cap;
  }

  /** Redirect-chain records of this navigation (hops 2..n). */
  redirects() {
    return this.hops.filter((h) => h.kind === 'redirect');
  }

  /** Hops whose target landed back on the navigation's start origin. */
  hopsBackToStartOrigin() {
    return this.hops.filter((h) => h.backToStartOrigin);
  }
}

/**
 * Top-level controlled navigator. It owns all navigation records so callers
 * can distinguish redirect chains (same navigationId) from new navigations
 * (new navigationId, parentId linking them).
 */
export class ReferrerNavigator {
  /** @param {string} [defaultPolicy] policy for navigations that don't name one */
  constructor(defaultPolicy = 'strict-origin-when-cross-origin') {
    if (!POLICIES.includes(defaultPolicy)) {
      throw new TypeError(`unknown referrer policy: ${String(defaultPolicy)}`);
    }
    this.defaultPolicy = defaultPolicy;
    /** @type {Navigation[]} */
    this.navigations = [];
  }

  /**
   * Begin a brand-new navigation. When started "from" an existing navigation
   * (e.g. the user clicks a link on a page reached by redirect), pass it as
   * `from` — the new navigation's start is the new page, the cap resets, and
   * the parent relationship is recorded.
   */
  beginNavigation(startUrl, policy = this.defaultPolicy, opts = {}) {
    const nav = new Navigation(startUrl, policy, opts);
    this.navigations.push(nav);
    return nav;
  }

  /**
   * Convenience: a full first hop. Equivalent to beginNavigation(...).start(...).
   */
  navigate(startUrl, targetUrl, { policy = this.defaultPolicy, trigger = 'initial', nextPolicy } = {}) {
    const nav = this.beginNavigation(startUrl, policy, { trigger });
    nav.start(targetUrl, nextPolicy === undefined ? undefined : { nextPolicy });
    return nav;
  }

  /**
   * Start a genuinely new navigation from a page that an existing navigation
   * delivered (a user click on the intermediate page, not a server redirect).
   */
  beginFromPage(parentNavigation, startUrl, policy = this.defaultPolicy, { trigger = 'link-click' } = {}) {
    if (!(parentNavigation instanceof Navigation)) {
      throw new TypeError('parentNavigation must be a Navigation instance');
    }
    return this.beginNavigation(startUrl, policy, { trigger, parentId: parentNavigation.id });
  }

  /** Flat list of every hop record across all navigations, in emission order. */
  allRecords() {
    return this.navigations.flatMap((n) => n.hops);
  }

  /** Records belonging to redirect chains only (not first requests). */
  redirectRecords() {
    return this.allRecords().filter((r) => r.kind === 'redirect');
  }

  /** Records of new navigations started by user action on an intermediate page. */
  userInitiatedRecords() {
    return this.allRecords().filter((r) => r.parentId !== null);
  }
}
