// Shared synthetic layouts and input factory for the test suite.

import { createLayoutRegistry, createCredentialInput } from '../src/index.mjs';

// Two layouts that map several of the same physical key tokens to different
// characters, so layout switching is observable in the submitted bytes.
export const US_LAYOUT = {
  id: 'us-qwerty',
  modifiers: ['shift', 'altgr'],
  keys: {
    'shift-l': { modifier: 'shift' },
    'altgr-l': { modifier: 'altgr' },
    'key-a': { output: 'a' },
    'key-s': { output: 's' },
    'key-e': { output: 'e' },
    'key-q': { output: 'q' },
    'key-accent': { output: '́' },
    'dead-acute': { dead: 'acute' },
    'dead-circumflex': { dead: 'circumflex' },
  },
  combinations: [
    { key: 'key-a', modifiers: ['shift'], output: 'A' },
    { key: 'key-s', modifiers: ['shift'], output: 'S' },
    { key: 'key-q', modifiers: ['altgr'], output: '@' },
    { key: 'key-e', dead: 'acute', output: 'é' },
    { key: 'key-a', dead: 'acute', output: 'á' },
    { key: 'key-e', dead: 'circumflex', output: 'ê' },
  ],
};

export const AZ_LAYOUT = {
  id: 'azerty',
  modifiers: ['shift'],
  keys: {
    'shift-l': { modifier: 'shift' },
    'key-q': { output: 'a' },
    'key-s': { output: 's' },
    'key-w': { output: 'z' },
    'key-m': { output: ',' },
    'dead-cedilla': { dead: 'cedilla' },
  },
  combinations: [
    { key: 'key-q', modifiers: ['shift'], output: 'A' },
    { key: 'key-s', dead: 'cedilla', output: 'Ş' },
  ],
};

// A third layout used to prove that a later confirmation replaces an earlier
// queued one rather than merging with it.
export const THIRD_LAYOUT = {
  id: 'third-layout',
  modifiers: [],
  keys: {
    'key-a': { output: 'ß' },
    'key-q': { output: 'x' },
  },
};

export const LEAK_LAYOUT = {
  id: 'lxq',
  modifiers: [],
  keys: {
    'kz': { output: 'W' },
    'kd': { dead: 'qm' },
    'kf': { output: '$' },
  },
  combinations: [{ key: 'kf', dead: 'qm', output: 'é' }],
};

export const down = (key) => ({ type: 'down', key });
export const up = (key) => ({ type: 'up', key });
export const backspace = () => ({ type: 'backspace' });
export const submit = () => ({ type: 'submit' });
export const confirmLayout = (layoutId, extra = {}) => ({
  type: 'layoutConfirmation',
  layoutId,
  trusted: true,
  ...extra,
});
export const untrustedLayout = (layoutId) => ({
  type: 'layoutConfirmation',
  layoutId,
  trusted: false,
});

/** Tap a key: down followed by up. */
export function press(key) {
  return [down(key), up(key)];
}

/** Tap several keys. */
export function typeKeys(...keys) {
  return keys.flatMap((key) => press(key));
}

/**
 * Build a component plus a recording verification callback.
 *
 * `verify` may be supplied to control the verification result; every call is
 * recorded with argument count, Buffer-ness and a copy of the submitted bytes.
 * The recording wrapper always forwards exactly one argument.
 */
export function makeInput({
  layouts = [US_LAYOUT, AZ_LAYOUT],
  initialLayoutId = 'us-qwerty',
  verify,
  trustedConfirmation,
} = {}) {
  const registry = createLayoutRegistry(layouts);
  const calls = [];

  const input = createCredentialInput({
    registry,
    initialLayoutId,
    verify(bytes) {
      calls.push({
        argCount: arguments.length,
        isBuffer: Buffer.isBuffer(bytes),
        bytes: Buffer.from(bytes),
      });
      if (verify === undefined) return true;
      return Boolean(verify(bytes));
    },
    ...(trustedConfirmation === undefined ? {} : { trustedConfirmation }),
  });

  return {
    input,
    registry,
    calls,
    dispatch(...events) {
      return events.map((event) => input.dispatch(event));
    },
  };
}

export function hex(buffer) {
  return Buffer.from(buffer).toString('hex');
}

