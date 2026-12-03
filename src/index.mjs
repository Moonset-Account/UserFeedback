// Injectable-layout front-end for a local credential input component.
//
// Design summary:
//   * A layout is a pure data table (id, modifier names, physical-key
//     definitions, combination rules). Layouts are registered in a registry
//     and validated/frozen at registration time.
//   * The component consumes down/up/layoutConfirmation/backspace/submit
//     events. A trusted layout confirmation is queued and only becomes
//     active when the next segment starts (i.e. after a submit).
//   * Credential text is kept only as a list of combination units. A
//     backspace removes exactly one unit (or cancels a pending dead key).
//   * At submit the units are concatenated, NFC-normalised, UTF-8 encoded,
//     and handed to the verification callback as a single Buffer argument.
//     Units are then wiped.
//   * The externally visible audit log records only authentication outcomes,
//     and each entry is only { layoutId, outcome }. It never contains
//     characters, character counts, byte lengths, event kinds or sequence
//     numbers, since a count or length is an oracle about the credential.

const LAYOUT_ID_RE = /^[A-Za-z0-9._-]{1,64}$/;
const PHYSICAL_KEY_RE = /^[A-Za-z0-9._-]{1,64}$/;
const MODIFIER_NAME_RE = /^[A-Za-z0-9_-]{1,32}$/;
const DEAD_MARK_RE = /^[A-Za-z0-9_-]{1,32}$/;

const MAX_OUTPUT_CODE_POINTS = 16;

const TOP_LEVEL_LAYOUT_FIELDS = new Set(['id', 'modifiers', 'keys', 'combinations']);
const KEY_DEF_FIELDS = new Set(['modifier', 'dead', 'output']);
const COMBINATION_FIELDS = new Set(['key', 'modifiers', 'dead', 'output']);

const EVENT_TYPES = new Set(['down', 'up', 'layoutConfirmation', 'backspace', 'submit']);

const TEXT_ENCODER = new TextEncoder();

/** Internal lookup tables for a validated layout. Never exposed. */
const LAYOUT_INTERNALS = new WeakMap();

export class LayoutError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'LayoutError';
    this.code = code;
  }
}

export class InputError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'InputError';
    this.code = code;
  }
}

// ---------------------------------------------------------------------------
// Validation helpers
// ---------------------------------------------------------------------------

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function layoutError(code, message) {
  return new LayoutError(code, message);
}

function inputError(code, message) {
  return new InputError(code, message);
}

function assertPattern(value, re, errorCode, field) {
  if (typeof value !== 'string' || !re.test(value)) {
    throw layoutError(errorCode, `${field} must match ${re}`);
  }
}

function assertKnownFields(object, allowed, errorCode, field) {
  for (const key of Object.keys(object)) {
    if (!allowed.has(key)) {
      throw layoutError(errorCode, `${field} contains unsupported field ${JSON.stringify(key)}`);
    }
  }
}

function isUnsafeCodePoint(cp) {
  if (cp < 0x20) return true; // C0 controls incl. NUL
  if (cp === 0x7f) return true; // DEL
  if (cp >= 0x80 && cp <= 0x9f) return true; // C1 controls
  if (cp >= 0xd800 && cp <= 0xdfff) return true; // lone surrogates
  return false;
}

function assertOutputString(value, field) {
  if (typeof value !== 'string' || value.length === 0) {
    throw layoutError('INVALID_OUTPUT', `${field} must be a non-empty string`);
  }
  let count = 0;
  for (const character of value) {
    count += 1;
    if (count > MAX_OUTPUT_CODE_POINTS) {
      throw layoutError(
        'OUTPUT_TOO_LONG',
        `${field} must be at most ${MAX_OUTPUT_CODE_POINTS} code points`,
      );
    }
    const cp = character.codePointAt(0);
    if (isUnsafeCodePoint(cp)) {
      throw layoutError('INVALID_OUTPUT', `${field} contains a control or surrogate code point`);
    }
  }
}

function containsUnsafeCodePoint(value) {
  for (const character of value) {
    if (isUnsafeCodePoint(character.codePointAt(0))) return true;
  }
  return false;
}

function deepFreeze(value) {
  if (value !== null && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.freeze(value);
    for (const key of Object.keys(value)) {
      deepFreeze(value[key]);
    }
  }
  return value;
}

function sortedUniqueNames(names) {
  return [...new Set(names)].sort();
}

// ---------------------------------------------------------------------------
// Layout definition and registry
// ---------------------------------------------------------------------------

/**
 * Validate a layout specification and return a frozen, normalised layout
 * object. Calling this twice on the same already-defined object is idempotent.
 */
export function defineLayout(spec) {
  if (LAYOUT_INTERNALS.has(spec)) return spec;

  if (!isPlainObject(spec)) {
    throw layoutError('INVALID_LAYOUT', 'layout specification must be a plain object');
  }
  assertKnownFields(spec, TOP_LEVEL_LAYOUT_FIELDS, 'UNKNOWN_FIELD', 'layout');

  assertPattern(spec.id, LAYOUT_ID_RE, 'INVALID_LAYOUT_ID', 'layout.id');

  if (!Array.isArray(spec.modifiers)) {
    throw layoutError('INVALID_LAYOUT', 'layout.modifiers must be an array');
  }
  const modifierNames = [];
  for (const name of spec.modifiers) {
    assertPattern(name, MODIFIER_NAME_RE, 'INVALID_MODIFIER', 'layout.modifiers[]');
    if (modifierNames.includes(name)) {
      throw layoutError('DUPLICATE_MODIFIER', `modifier ${JSON.stringify(name)} is declared twice`);
    }
    modifierNames.push(name);
  }
  const modifierSet = new Set(modifierNames);

  if (!isPlainObject(spec.keys)) {
    throw layoutError('INVALID_LAYOUT', 'layout.keys must be a plain object');
  }
  if (Object.keys(spec.keys).length === 0) {
    throw layoutError('INVALID_LAYOUT', 'layout.keys must declare at least one physical key');
  }

  const keys = new Map();
  const deadMarks = new Set();
  for (const [token, rawDef] of Object.entries(spec.keys)) {
    assertPattern(token, PHYSICAL_KEY_RE, 'INVALID_PHYSICAL_KEY', 'layout.keys token');
    if (!isPlainObject(rawDef)) {
      throw layoutError('INVALID_KEY_DEFINITION', `definition for ${token} must be a plain object`);
    }
    assertKnownFields(rawDef, KEY_DEF_FIELDS, 'UNKNOWN_FIELD', `layout.keys.${token}`);
    const kinds = ['modifier', 'dead', 'output'].filter((name) => rawDef[name] !== undefined);
    if (kinds.length !== 1) {
      throw layoutError(
        'INVALID_KEY_DEFINITION',
        `definition for ${token} must have exactly one of modifier, dead, output`,
      );
    }
    const kind = kinds[0];
    if (kind === 'modifier') {
      assertPattern(rawDef.modifier, MODIFIER_NAME_RE, 'INVALID_MODIFIER', `layout.keys.${token}.modifier`);
      if (!modifierSet.has(rawDef.modifier)) {
        throw layoutError(
          'UNDECLARED_MODIFIER',
          `key ${token} uses undeclared modifier ${JSON.stringify(rawDef.modifier)}`,
        );
      }
      keys.set(token, { kind: 'modifier', modifier: rawDef.modifier });
    } else if (kind === 'dead') {
      assertPattern(rawDef.dead, DEAD_MARK_RE, 'INVALID_DEAD_MARK', `layout.keys.${token}.dead`);
      deadMarks.add(rawDef.dead);
      keys.set(token, { kind: 'dead', mark: rawDef.dead });
    } else {
      assertOutputString(rawDef.output, `layout.keys.${token}.output`);
      keys.set(token, { kind: 'output', output: rawDef.output });
    }
  }

  const rawCombinations = spec.combinations === undefined ? [] : spec.combinations;
  if (!Array.isArray(rawCombinations)) {
    throw layoutError('INVALID_LAYOUT', 'layout.combinations must be an array');
  }

  const combinationIndex = new Map(); // token -> Map(deadMark -> Map(modKey -> output))
  const publicCombinations = [];
  for (const raw of rawCombinations) {
    if (!isPlainObject(raw)) {
      throw layoutError('INVALID_COMBINATION', 'combination entries must be plain objects');
    }
    assertKnownFields(raw, COMBINATION_FIELDS, 'UNKNOWN_FIELD', 'layout.combinations[]');
    assertPattern(raw.key, PHYSICAL_KEY_RE, 'INVALID_PHYSICAL_KEY', 'combination.key');
    const keyDef = keys.get(raw.key);
    if (!keyDef) {
      throw layoutError('UNKNOWN_COMBINATION_KEY', `combination references unknown key ${raw.key}`);
    }
    if (keyDef.kind !== 'output') {
      throw layoutError('INVALID_COMBINATION_KEY', `combination key ${raw.key} is not an output key`);
    }

    const modifiers = raw.modifiers === undefined ? [] : raw.modifiers;
    if (!Array.isArray(modifiers)) {
      throw layoutError('INVALID_COMBINATION', 'combination.modifiers must be an array');
    }
    const usedModifiers = [];
    for (const name of modifiers) {
      assertPattern(name, MODIFIER_NAME_RE, 'INVALID_MODIFIER', 'combination.modifiers[]');
      if (!modifierSet.has(name)) {
        throw layoutError('UNDECLARED_MODIFIER', `combination uses undeclared modifier ${JSON.stringify(name)}`);
      }
      if (usedModifiers.includes(name)) {
        throw layoutError('DUPLICATE_MODIFIER', `combination repeats modifier ${JSON.stringify(name)}`);
      }
      usedModifiers.push(name);
    }

    let deadMark = null;
    if (raw.dead !== undefined) {
      assertPattern(raw.dead, DEAD_MARK_RE, 'INVALID_DEAD_MARK', 'combination.dead');
      if (!deadMarks.has(raw.dead)) {
        throw layoutError('UNKNOWN_DEAD_MARK', `combination references undeclared dead mark ${JSON.stringify(raw.dead)}`);
      }
      deadMark = raw.dead;
    }

    if (deadMark === null && usedModifiers.length === 0) {
      throw layoutError(
        'REDUNDANT_COMBINATION',
        `combination for ${raw.key} duplicates the base key output; define it on the key instead`,
      );
    }

    assertOutputString(raw.output, 'combination.output');

    const deadKeyName = deadMark === null ? '' : deadMark;
    const modKey = sortedUniqueNames(usedModifiers).join(',');
    let bucket = combinationIndex.get(raw.key);
    if (!bucket) {
      bucket = new Map();
      combinationIndex.set(raw.key, bucket);
    }
    let deadBucket = bucket.get(deadKeyName);
    if (!deadBucket) {
      deadBucket = new Map();
      bucket.set(deadKeyName, deadBucket);
    }
    if (deadBucket.has(modKey)) {
      throw layoutError(
        'DUPLICATE_COMBINATION',
        `combination for ${raw.key} with these modifiers/dead key is defined twice`,
      );
    }
    deadBucket.set(modKey, raw.output);

    publicCombinations.push({
      key: raw.key,
      ...(usedModifiers.length === 0 ? {} : { modifiers: [...usedModifiers] }),
      ...(deadMark === null ? {} : { dead: deadMark }),
      output: raw.output,
    });
  }

  const publicKeys = {};
  for (const [token, def] of keys) {
    publicKeys[token] =
      def.kind === 'modifier'
        ? { modifier: def.modifier }
        : def.kind === 'dead'
          ? { dead: def.mark }
          : { output: def.output };
  }

  const definition = deepFreeze({
    id: spec.id,
    modifiers: [...modifierNames],
    keys: publicKeys,
    combinations: publicCombinations,
  });

  LAYOUT_INTERNALS.set(definition, {
    id: spec.id,
    modifierNames: [...modifierNames],
    keys,
    deadMarks,
    combinationsByKey: combinationIndex,
  });

  return definition;
}

/**
 * Create a registry of layouts. Layouts registered through it are validated
 * and frozen. Ids must be unique.
 */
export function createLayoutRegistry(initialLayouts = []) {
  if (!Array.isArray(initialLayouts)) {
    throw inputError('INVALID_OPTIONS', 'createLayoutRegistry: initialLayouts must be an array');
  }
  const layouts = new Map();

  const registry = Object.freeze({
    register(spec) {
      const layout = defineLayout(spec);
      if (layouts.has(layout.id)) {
        throw layoutError('DUPLICATE_LAYOUT', `layout id ${JSON.stringify(layout.id)} is already registered`);
      }
      layouts.set(layout.id, layout);
      return layout;
    },
    get(id) {
      return layouts.get(id);
    },
    has(id) {
      return layouts.has(id);
    },
    ids() {
      return Object.freeze([...layouts.keys()]);
    },
  });

  for (const spec of initialLayouts) {
    registry.register(spec);
  }

  return registry;
}

// ---------------------------------------------------------------------------
// Credential input component
// ---------------------------------------------------------------------------

function defaultTrustedConfirmation(event) {
  return event.trusted === true;
}

function requireEventKey(event) {
  if (typeof event.key !== 'string' || !PHYSICAL_KEY_RE.test(event.key)) {
    throw inputError('INVALID_EVENT', 'down/up event requires a valid physical key token');
  }
  return event.key;
}

function freezeResult(value) {
  return Object.freeze(value);
}

/**
 * Create the credential input front-end.
 *
 * options:
 *   registry                - from createLayoutRegistry()
 *   initialLayoutId         - id of the layout used for the initial segment
 *   verify(bytes)           - verification callback; receives one Buffer
 *   trustedConfirmation(ev) - optional gate for layout confirmations;
 *                             defaults to requiring event.trusted === true
 */
export function createCredentialInput(options) {
  if (!isPlainObject(options)) {
    throw inputError('INVALID_OPTIONS', 'createCredentialInput requires an options object');
  }
  const { registry, initialLayoutId, verify, trustedConfirmation = defaultTrustedConfirmation } =
    options;

  if (
    !registry ||
    typeof registry.get !== 'function' ||
    typeof registry.has !== 'function'
  ) {
    throw inputError('INVALID_OPTIONS', 'registry must be created by createLayoutRegistry');
  }
  if (typeof verify !== 'function') {
    throw inputError('INVALID_OPTIONS', 'verify must be a function');
  }
  if (typeof trustedConfirmation !== 'function') {
    throw inputError('INVALID_OPTIONS', 'trustedConfirmation must be a function');
  }
  if (typeof initialLayoutId !== 'string' || !registry.has(initialLayoutId)) {
    throw inputError('UNKNOWN_LAYOUT', 'initialLayoutId must reference a registered layout');
  }

  let activeLayoutId = initialLayoutId;
  let pendingLayoutId = null;
  /** @type {{ mark: string, modifiers: string[] } | null} */
  let pendingDead = null;
  /** Physical tokens currently held down; used for modifiers and auto-repeat. */
  const heldKeys = new Set();
  /** Combination units already produced. Never exposed; wiped at submit. */
  const units = [];

  const audit = [];

  // The externally visible audit entry is deliberately minimal: the layout
  // code in force for an authentication outcome and whether that outcome was
  // completed or cancelled. Event kind, sequence number, character counts and
  // byte lengths are all excluded, because a count or length is an oracle
  // about the credential.
  function record(layoutId, outcome) {
    audit.push(Object.freeze({ layoutId, outcome }));
  }

  function internalsFor(layoutId) {
    return LAYOUT_INTERNALS.get(registry.get(layoutId));
  }

  function activeInternals() {
    return internalsFor(activeLayoutId);
  }

  function heldModifierNames(int) {
    const names = [];
    for (const token of heldKeys) {
      const def = int.keys.get(token);
      if (def && def.kind === 'modifier') names.push(def.modifier);
    }
    return sortedUniqueNames(names);
  }

  function effectiveModifiers(int) {
    const anchor = pendingDead === null ? [] : pendingDead.modifiers;
    return sortedUniqueNames([...anchor, ...heldModifierNames(int)]);
  }

  function clearCredential() {
    units.length = 0;
    pendingDead = null;
  }

  function endSegment() {
    if (pendingLayoutId !== null) {
      activeLayoutId = pendingLayoutId;
      pendingLayoutId = null;
    }
  }

  function handleDown(token) {
    const int = activeInternals();
    const def = int.keys.get(token);
    if (!def) {
      // Unknown physical keys are ignored entirely: they produce nothing,
      // break nothing, and keep a pending dead key intact.
      return freezeResult({ accepted: false, action: 'unknownKey' });
    }

    if (def.kind === 'modifier') {
      const wasHeld = heldKeys.has(token);
      heldKeys.add(token);
      return freezeResult({
        accepted: true,
        action: wasHeld ? 'modifierRepeat' : 'modifierDown',
      });
    }

    if (heldKeys.has(token)) {
      // Auto-repeat of an already-held output or dead key: keep the key held
      // but do not produce another unit from this down event.
      return freezeResult({ accepted: false, action: 'repeatIgnored' });
    }

    heldKeys.add(token);

    if (def.kind === 'dead') {
      // Pressing a dead key starts (or replaces) a pending composition.
      pendingDead = Object.freeze({
        mark: def.mark,
        modifiers: Object.freeze(heldModifierNames(int)),
      });
      return freezeResult({ accepted: true, action: 'deadKeySet' });
    }

    // Output key: resolve against pending dead key + modifiers.
    const deadMark = pendingDead === null ? null : pendingDead.mark;
    const mods = effectiveModifiers(int);
    const bucket = int.combinationsByKey.get(token);
    const modKey = mods.join(',');

    let value;
    let matchedPendingCombo = false;
    if (deadMark !== null && bucket) {
      const deadBucket = bucket.get(deadMark);
      if (deadBucket) {
        value = deadBucket.get(modKey);
        if (value !== undefined) {
          matchedPendingCombo = true;
        } else {
          // Dead-key combinations declared without modifiers apply to the
          // mark regardless of currently held modifiers.
          value = deadBucket.get('');
          if (value !== undefined) matchedPendingCombo = true;
        }
      }
    }
    if (value === undefined && bucket) {
      const plainBucket = bucket.get('');
      if (plainBucket) value = plainBucket.get(modKey);
    }
    if (value === undefined) value = def.output;

    if (deadMark !== null) pendingDead = null;
    units.push(value);

    return freezeResult({
      accepted: true,
      action: 'unitAdded',
      deadFallback: deadMark !== null && !matchedPendingCombo,
    });
  }

  function handleUp(token) {
    const wasHeld = heldKeys.delete(token);
    return freezeResult({ accepted: true, action: wasHeld ? 'released' : 'noop' });
  }

  // Backspace and key events are edit actions, not authentication outcomes,
  // so they produce no audit entry at all. Auditing every backspace would
  // leak the number of edits (and therefore the credential length).
  function handleBackspace() {
    if (pendingDead !== null) {
      // An uncomposed dead key is cancelled first and removes no unit.
      pendingDead = null;
      return freezeResult({ accepted: true, action: 'deadKeyCancelled' });
    }
    if (units.length > 0) {
      units.pop(); // exactly one combination unit
      return freezeResult({ accepted: true, action: 'unitRemoved' });
    }
    return freezeResult({ accepted: true, action: 'empty' });
  }

  function handleLayoutConfirmation(event) {
    if (typeof event.layoutId !== 'string' || !LAYOUT_ID_RE.test(event.layoutId)) {
      throw inputError('INVALID_EVENT', 'layoutConfirmation requires a valid layoutId');
    }
    const layoutId = event.layoutId;
    if (!registry.has(layoutId)) {
      throw inputError('UNKNOWN_LAYOUT', `layout ${JSON.stringify(layoutId)} is not registered`);
    }

    // If the trust gate itself throws, the error propagates and no state on
    // this component has changed yet.
    const trusted = Boolean(trustedConfirmation(event));

    if (!trusted) {
      record(layoutId, 'cancelled');
      return freezeResult({ accepted: false, action: 'rejected' });
    }

    if (layoutId === activeLayoutId) {
      // Confirming the active layout also withdraws any queued switch.
      pendingLayoutId = null;
      record(layoutId, 'cancelled');
      return freezeResult({ accepted: true, action: 'layoutUnchanged' });
    }

    pendingLayoutId = layoutId;
    record(layoutId, 'completed');
    return freezeResult({ accepted: true, action: 'layoutQueued' });
  }

  function normalizeUnitsToBytes() {
    const normalized = units.join('').normalize('NFC');
    if (containsUnsafeCodePoint(normalized)) {
      // Defence in depth: layout outputs are validated, and NFC cannot
      // introduce controls, but refuse to hand unsafe bytes to verification.
      throw inputError('UNSAFE_OUTPUT', 'normalised credential contains unsafe code points');
    }
    return Buffer.from(TEXT_ENCODER.encode(normalized));
  }

  function handleSubmit() {
    if (pendingDead !== null) {
      // Refuse to submit a credential that still has an uncomposed dead key.
      record(activeLayoutId, 'cancelled');
      return freezeResult({ accepted: false, action: 'deadKeyPending' });
    }

    const bytes = normalizeUnitsToBytes();
    const submittedLayoutId = activeLayoutId;

    let verified;
    try {
      // The callback receives exactly one argument: the normalised bytes.
      verified = Boolean(verify(bytes));
    } catch (error) {
      clearCredential();
      endSegment();
      record(submittedLayoutId, 'cancelled');
      throw error;
    }

    clearCredential();
    endSegment();
    record(submittedLayoutId, verified ? 'completed' : 'cancelled');
    return freezeResult({ accepted: true, action: 'submitted', verified });
  }

  function dispatch(event) {
    if (!isPlainObject(event)) {
      throw inputError('INVALID_EVENT', 'event must be a plain object');
    }
    if (typeof event.type !== 'string' || !EVENT_TYPES.has(event.type)) {
      throw inputError('INVALID_EVENT', 'event.type is not recognised');
    }
    switch (event.type) {
      case 'down':
        return handleDown(requireEventKey(event));
      case 'up':
        return handleUp(requireEventKey(event));
      case 'layoutConfirmation':
        return handleLayoutConfirmation(event);
      case 'backspace':
        return handleBackspace();
      case 'submit':
        return handleSubmit();
      /* c8 ignore next */
      default:
        throw inputError('INVALID_EVENT', 'event.type is not recognised');
    }
  }

  function status() {
    return Object.freeze({
      activeLayoutId,
      pendingLayoutId,
      pendingDeadKey: pendingDead !== null,
    });
  }

  function getAuditLog() {
    return Object.freeze([...audit]);
  }

  return Object.freeze({ dispatch, status, getAuditLog });
}
