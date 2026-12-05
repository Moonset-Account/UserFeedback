// ESM resolve hook that redirects the two built-in test imports to the local
// shim. All application imports and other built-ins resolve normally.
// Used only by tools/run-tests.mjs on Node runtimes without node:test.
import { pathToFileURL } from 'node:url';

const SHIMS = {
  'node:test': new URL('./node-test.mjs', import.meta.url),
  'node:assert/strict': new URL('./assert-strict.mjs', import.meta.url),
};

export async function resolve(specifier, context, nextResolve) {
  if (Object.prototype.hasOwnProperty.call(SHIMS, specifier)) {
    return { url: SHIMS[specifier].href, shortCircuit: true };
  }
  return nextResolve(specifier, context);
}

export { pathToFileURL };
