# Injectable-layout credential input

A small Node.js (24.15.0, ESM, no dependencies) front-end for a local
credential input component. It accepts a table-driven keyboard layout, turns
`down` / `up` / `layoutConfirmation` / `backspace` / `submit` events into a
credential, and hands the normalised bytes to a verification callback.

The same physical keys can produce different characters on different
layouts, so the component tracks which layout was trusted and applies it at a
segment boundary — never in the middle of a credential being edited.

## What it guarantees

- **Injectable layouts.** Layouts are plain data, validated and frozen at
  registration time. Two layouts can map the same physical token to different
  output.
- **Combination units.** Each successful key press appends exactly one unit to
  the credential. A dead key plus its following key compose into a single unit.
- **Backspace = one unit.** A backspace removes exactly one produced unit. An
  uncomposed dead key is cancellable and removes no text.
- **Trusted confirmations apply at the next segment.** A confirmation is queued
  ("pending") and only takes effect when the next credential segment begins
  (i.e. after a `submit`). The in-progress credential keeps using the layout
  it started with.
- **Normalised bytes only.** At submit, units are concatenated, normalised to
  Unicode **NFC**, UTF-8 encoded, and passed as a single `Buffer` argument.
  Nothing else goes to the verifier.
- **Content-free audit.** The audit log exposes only `{ layoutId, outcome }`
  per authentication outcome, where `outcome` is `completed` or `cancelled`.
  It never records characters, character counts, byte lengths, key taps or
  backspaces.

## Running the tests

```
node --test tests/*.test.mjs
```

or `npm test` (which runs the same command). Requires Node 24.15.0. No
third-party dependencies are used.

## Install / import

There is no build step and no install step. Import straight from the source:

```js
import {
  defineLayout,
  createLayoutRegistry,
  createCredentialInput,
} from './src/index.mjs';
```

## Public API

### `defineLayout(spec) -> layout`

Validates a layout specification and returns a deeply frozen, normalised
layout definition. Calling it again on an already-defined layout returns the
same object. Throws `LayoutError` with a `code` on invalid input.

Layout specification:

```js
{
  id: 'us-qwerty',                 // [A-Za-z0-9._-]{1,64}
  modifiers: ['shift', 'altgr'],   // names usable as modifiers
  keys: {
    'shift-l':   { modifier: 'shift' },   // a modifier key
    'dead-acute': { dead: 'acute' },      // a dead key with a mark name
    'key-a':     { output: 'a' },         // an ordinary output key
    'key-accent':{ output: '́' },    // combining marks are allowed
  },
  combinations: [                  // optional
    { key: 'key-a', modifiers: ['shift'], output: 'A' },
    { key: 'key-e', dead: 'acute', output: 'é' },
  ],
}
```

Rules enforced by validation:

- Every key definition has **exactly one** of `modifier`, `dead`, `output`.
- `modifier` names must be declared in `modifiers`; `dead` marks referenced by
  a combination must be declared by some key.
- Outputs are non-empty strings, at most 16 code points, and may not contain
  C0/C1 control characters or lone surrogates.
- A combination must add information: it needs at least one modifier or a dead
  mark, and (key, modifiers, dead mark) must be unique.
- Combination keys must be output keys.
- Unknown fields are rejected (`UNKNOWN_FIELD`).

Error codes from `defineLayout`: `INVALID_LAYOUT`, `INVALID_LAYOUT_ID`,
`INVALID_MODIFIER`, `DUPLICATE_MODIFIER`, `INVALID_PHYSICAL_KEY`,
`INVALID_KEY_DEFINITION`, `UNDECLARED_MODIFIER`, `INVALID_DEAD_MARK`,
`INVALID_OUTPUT`, `OUTPUT_TOO_LONG`, `UNKNOWN_FIELD`, `INVALID_COMBINATION`,
`UNKNOWN_COMBINATION_KEY`, `INVALID_COMBINATION_KEY`, `UNKNOWN_DEAD_MARK`,
`REDUNDANT_COMBINATION`, `DUPLICATE_COMBINATION`.

### `createLayoutRegistry(initialLayouts = []) -> registry`

Holds validated layouts by id. Returns a frozen object:

- `register(spec)` – validate and add a layout, returning the definition.
  Duplicate ids throw `DUPLICATE_LAYOUT`.
- `get(id)` – the frozen definition, or `undefined`.
- `has(id)` – boolean.
- `ids()` – frozen array of registered ids.

### `createCredentialInput(options) -> input`

Options:

| option                | meaning                                                        |
| --------------------- | -------------------------------------------------------------- |
| `registry`            | a registry from `createLayoutRegistry`                          |
| `initialLayoutId`     | id of the layout used for the first segment                    |
| `verify(bytes)`       | called once per successful submit with exactly one `Buffer`    |
| `trustedConfirmation` | optional gate `(event) => boolean`; default requires `event.trusted === true` |

Returns a frozen object:

- `dispatch(event)` – process one event, returns a frozen result.
- `status()` – `{ activeLayoutId, pendingLayoutId, pendingDeadKey }`. Contains
  layout metadata only, never credential content.
- `getAuditLog()` – frozen snapshot of `{ layoutId, outcome }` entries.

Throws `InputError` (`INVALID_OPTIONS`, `UNKNOWN_LAYOUT`) at construction and
`InputError` (`INVALID_EVENT`, `UNKNOWN_LAYOUT`) on malformed events.

## Event model

| event                                      | behaviour |
| ------------------------------------------ | --------- |
| `{ type: 'down', key }`                    | the first down of a press produces a unit / arms a dead key / engages a modifier. Auto-repeat downs of an already-held key are ignored. |
| `{ type: 'up', key }`                      | releases the key. Modifier state and held-key tracking change here. |
| `{ type: 'layoutConfirmation', layoutId, trusted }` | trusted → queues the layout for the next segment. Untrusted → rejected and audited `cancelled`. Confirming the active layout withdraws a queued switch. |
| `{ type: 'backspace' }`                    | cancels a pending dead key if one exists (no text removed); otherwise removes exactly one produced unit. |
| `{ type: 'submit' }`                       | if a dead key is still pending, the submit is refused (`deadKeyPending`) and nothing is verified. Otherwise normalises and verifies. |

`dispatch` results are frozen and contain only status words
(`accepted`, `action`, and `deadFallback` for output keys), never text.

### Layout switching semantics

- A **trusted** confirmation issued while a credential is being edited sets
  `pendingLayoutId`; `activeLayoutId` is unchanged.
- The pending layout becomes active only after a successful submit ends the
  segment. A submit refused for a pending dead key does **not** end the
  segment.
- If the verifier throws, the credential is cleared and the segment ends; the
  exception still propagates.
- Multiple confirmations before the boundary: the last one wins. Confirming
  the currently-active layout withdraws the queued switch.
- Physically-held keys carry across the boundary (the `heldKeys` set is not
  reset), so a modifier held through submit keeps applying in the new segment.

## Byte normalisation

At submit the produced units are joined, normalised to **NFC**, then encoded
as **UTF-8**. The verifier gets exactly one `Buffer`. Because normalisation is
done on the joined unit string, a base character followed by a combining mark
(for example `e` + `U+0301`) is delivered as the precomposed `é` (`c3 a9`),
not as `65 cc 81`.

A composition unit is still one backspace unit even when its output is a
single combining mark.

## Audit log

Only authentication outcomes are recorded: trusted/rejected layout
confirmations and accepted/refused submits. Each entry is exactly:

```js
{ layoutId: 'us-qwerty', outcome: 'completed' }
```

`outcome` is `completed` for a layout confirmation that was queued and for a
submit whose verifier returned truthy; `cancelled` for a rejected confirmation,
a refused submit with a pending dead key, or a submit whose verifier threw or
returned falsy.

Key taps, backspaces and the credential itself are never audited. In
particular there are no counts or lengths, and no sequence numbers — the
log is an append-only array of exactly two-field objects.

## Design notes / trade-offs

- **Dead key with no matching combination.** If a dead key is followed by an
  output key and the combination does not exist, the dead key is *consumed*
  and the base output is produced (result reports `deadFallback: true`). This
  avoids the alternative of silently dropping keystrokes.
- **Modifiers around a dead key.** Pressing a dead key captures the modifiers
  held at that moment; modifiers held when the following key is pressed are
  added to that set for combination lookup. A dead-key combination declared
  without modifiers also matches when modifiers are held.
- **Unknown physical keys** are ignored entirely: they produce no units, do
  not break a pending dead key, and are reported as `unknownKey`.
- **Dead-key chaining** is not supported: a second dead key replaces the
  pending one.
- **No clipboard / no focus / no DOM.** This is a pure front-end state machine;
  transport and UI concerns are out of scope.

## Verification scope of this workspace

All testing uses local synthetic layout tables and synthetic event scripts.
No network access, no credentials, no real target, and no dependencies were
used. The suite (`tests/*.test.mjs`, 62 tests at the time of writing) covers:

- Layout validation: valid tables, every rejection path, immutability, and that
  internal lookup tables are not exposed.
- Registry behaviour, duplicate ids, and argument validation of
  `createCredentialInput`.
- Simple credentials, exactly-one-`Buffer` verification calls, and fresh
  buffer copies (mutating a submitted buffer cannot affect later submits).
- Held-key auto-repeat (many downs, one unit), interleaved key presses, and
  repeated holds.
- Modifier combinations, modifier state changes on down/up, and altgr output.
- Dead-key composition, failed composition fallback, repeated dead presses,
  and modifiers around a dead key.
- Backspace: one unit per press, composed unit removed in one press, empty
  input, cancelling an uncomposed dead key, and segment isolation.
- Refused submit with a pending dead key, verifier returning false, and
  verifier throwing (state cleared, exception propagated).
- Layout switching: mid-segment confirmation deferred to the next segment,
  switching at submit only (not at typing or backspace), last confirmation
  wins, confirming the active layout withdraws the queue, untrusted
  confirmations ignored, custom trust gate, switch mid-composition, and held
  modifiers across the boundary.
- Audit: two-field shape, no characters/lengths/digits, layout attribution,
  outcomes, append-only snapshots.
- NFC normalisation with an independently computed expectation.
- End-to-end replays: sustained auto-repeat, combination failure, mid-way
  layout switching, switch during dead-key composition, determinism of
  identical scripts, and independently computed expected byte sequences
  (checked by hex).

The tests assert against values computed from the layout tables by hand where
the point is to check the bytes actually handed to verification.

## Files

- `src/index.mjs` – implementation.
- `tests/helpers.mjs` – shared synthetic layouts, event constructors, harness.
- `tests/layouts.test.mjs` – layout validation and registry.
- `tests/input.test.mjs` – event handling, dead keys, backspace, submit.
- `tests/layout-switch.test.mjs` – deferred layout switching.
- `tests/audit.test.mjs` – audit surface and normalisation.
- `tests/replay.test.mjs` – end-to-end replays and byte cross-checks.
