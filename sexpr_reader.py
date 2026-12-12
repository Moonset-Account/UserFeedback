"""Incremental, migratable reader for the s-expression wire of ``P27.py``.

Reader behaviour (the subset of R7RS ``read`` the reference exercises):

* A top-level datum is reported the instant it is complete.  A list is
  reported in the very chunk that carries its closing ``)`` -- no trailing
  delimiter, no lookahead and no EOF is required, so a consumer that goes
  quiet on an already-sealed list still sees it.
* ``#;`` discards exactly the next datum, including arbitrarily large or
  deeply nested lists, strings and comments.  Discarded bytes are never
  buffered and never opened as output: while a huge omitted list is being
  skipped the reader keeps only a small structural description, so nothing
  from inside the omitted datum can leak into the event stream, and a
  checkpoint taken during the omission stays tiny.
* ``;`` line comments, nestable ``#| ... |#`` block comments, ``"`` strings
  with backslash escapes and ``#``-prefixed tokens (``#t``, ``#(`` ...) are
  understood both in visible and in discarded material, so delimiters inside
  them never disturb the structure.
* Events use the reference shape ``[offset, ["form", text]]``: ``offset`` is
  the position of the form's last source byte (1-based, equal to P27.py's
  ``events`` offsets) and ``text`` is the exact original source slice of the
  visible form, however the bytes were chunked.

Migration
---------
:meth:`StreamReader.dump_state` serialises the complete resumable state --
lexer mode, visible nesting depth, the open form's start/last byte, its text
so far, block-comment depth and the whole ``#;`` omission state -- into a
compact binary blob bounded by :data:`MAX_STATE_BYTES` (128).

The omission state is a run-length encoded stack of target nesting depths,
so it costs one byte per distinct depth no matter how wide the omitted list
is.  :meth:`StreamReader.from_state` rebuilds a reader that, fed only that
blob plus the bytes arriving after the checkpoint, produces exactly the event
stream of an uninterrupted reader (the blob alone reproduces the text of a
form that was open at the checkpoint).

If a *visible* form's own text grows past the budget, ``dump_state`` raises
:class:`StateTooLarge` instead of silently dropping recovery information.
The reference wire keeps visible forms short, and omitted material is never
stored, so the budget is met throughout ``P27.py`` output.
"""

from __future__ import annotations

MAX_STATE_BYTES = 128
STATE_VERSION = 6

WS = frozenset(b" \t\n\r\f\v")
ATOM_DELIMS = WS | frozenset(b'()";')

# visible lexer modes
M_NORMAL, M_ATOM, M_LINE, M_BLOCK, M_STRING, M_ESCAPE, M_HASH = range(7)

# overlays used while omitting a datum
O_NONE, O_STRING, O_LINE, O_BLOCK = range(4)

LPAR, RPAR, QUOTE, SEMI, HASH, PIPE, BSLASH, NEWLINE = (
    0x28,
    0x29,
    0x22,
    0x3B,
    0x23,
    0x7C,
    0x5C,
    0x0A,
)


class StateTooLarge(ValueError):
    """Raised when a resume snapshot would exceed the 128 byte budget."""


def _put_varint(out, value):
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)


def _get_varint(buf, index):
    result = 0
    shift = 0
    while True:
        byte = buf[index]
        index += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, index
        shift += 7


class StreamReader:
    """Byte-oriented s-expression reader with a bounded migration snapshot."""

    def __init__(self):
        self.pos = 0             # bytes consumed; 1-based position of last byte
        self.mode = M_NORMAL
        self.in_form = False
        self.form_start = 0      # 1-based position of the open form's 1st byte
        self.last_end = 0        # 1-based position of the last captured byte
        self.depth = 0           # paren depth of the open visible form
        self.capture = bytearray()
        self.block_depth = 0
        self.block_prev = 0
        # '#;' omission state
        self.skip_active = False
        self.sk_targets = []     # one target depth per nested '#;'
        self.sk_depth = 0        # paren depth inside omitted material
        self.sk_await = 0        # a '#' was read, next byte decides
        self.sk_in_atom = 0
        self.sk_overlay = O_NONE
        self.sk_esc = 0
        self.sk_overlay_datum = 0
        self.sk_bdepth = 0
        self.sk_bprev = 0
        self.events = []
        self.clean = True

    # ------------------------------------------------------------------ API
    def feed(self, data):
        """Consume *data* (bytes or str); return the events it completed."""
        if isinstance(data, str):
            data = data.encode()
        first = len(self.events)
        for byte in data:
            self.pos += 1
            self._byte(byte)
        return self.events[first:]

    def finish(self):
        """End of stream; True when nothing structural was left dangling."""
        return (
            self.mode in (M_NORMAL, M_LINE)
            and not self.in_form
            and not self.skip_active
        )

    def close(self):
        """Flush data that only end-of-file can complete (e.g. a final atom).

        Returns the events completed by end-of-file and records whether the
        stream ended cleanly on ``self.clean``.
        """
        first = len(self.events)
        if not self.skip_active:
            if self.mode == M_ATOM and self.in_form and self.depth == 0:
                self.mode = M_NORMAL
                self._emit()
            elif self.mode == M_HASH and not self.in_form:
                # a lone '#' at the very end of the stream is a datum
                self.mode = M_NORMAL
                self._open_form(self.pos)
                self.capture.append(HASH)
                self._emit()
        self.clean = self.finish()
        return self.events[first:]

    # -------------------------------------------------------------- capture
    def _cap(self, byte, position=None):
        if not self.in_form:
            return
        self.capture.append(byte)
        self.last_end = self.pos if position is None else position

    def _open_form(self, first_position):
        self.in_form = True
        self.form_start = first_position
        self.last_end = first_position

    def _emit(self):
        text = bytes(self.capture).decode("utf-8", "surrogateescape")
        self.events.append([self.last_end, ["form", text]])
        self.capture = bytearray()
        self.in_form = False
        self.depth = 0

    # ------------------------------------------------------------- dispatch
    def _byte(self, byte):
        if self.skip_active:
            if self._skip_byte(byte):
                self._cap(byte)
                return
        self._main_byte(byte)

    # ------------------------------------------------------------ omitting
    def _skip_complete(self):
        """Finish the innermost '#;'; True when the whole omission is done."""
        self.sk_targets.pop()
        if self.sk_targets:
            return False
        self.skip_active = False
        self.sk_depth = 0
        self.sk_in_atom = 0
        self.sk_await = 0
        return True

    def _start_skip(self):
        self.skip_active = True
        self.sk_targets = [0]
        self.sk_depth = 0
        self.sk_await = 0
        self.sk_in_atom = 0
        self.sk_overlay = O_NONE
        self.sk_esc = 0
        self.sk_overlay_datum = 0
        self.sk_bdepth = 0
        self.sk_bprev = 0

    def _skip_byte(self, byte):
        """Consume one byte of omitted material.

        Returns True when the byte belongs to the omitted datum; False when
        it closed the outermost omission and belongs to the main machine
        (for example the space that terminates ``#;foo``).
        """
        while True:

            if self.sk_overlay == O_STRING:
                if self.sk_esc:
                    self.sk_esc = 0
                elif byte == BSLASH:
                    self.sk_esc = 1
                elif byte == QUOTE:
                    self.sk_overlay = O_NONE
                    if self.sk_overlay_datum:
                        self.sk_overlay_datum = 0
                        self._skip_complete()
                return True

            if self.sk_overlay == O_LINE:
                if byte == NEWLINE:
                    self.sk_overlay = O_NONE
                return True

            if self.sk_overlay == O_BLOCK:
                if self.sk_bprev == 1:
                    self.sk_bprev = 0
                    if byte == HASH:
                        self.sk_bdepth -= 1
                        if self.sk_bdepth == 0:
                            self.sk_overlay = O_NONE
                        return True
                elif self.sk_bprev == 2:
                    self.sk_bprev = 0
                    if byte == PIPE:
                        self.sk_bdepth += 1
                        return True
                if byte == HASH:
                    self.sk_bprev = 2
                elif byte == PIPE:
                    self.sk_bprev = 1
                return True

            target = self.sk_targets[-1]

            if self.sk_await:
                # the previous byte was '#'; this one decides what it was
                self.sk_await = 0
                if byte == PIPE:  # '#|' comment, the datum is still owed
                    self.sk_overlay = O_BLOCK
                    self.sk_bdepth = 1
                    self.sk_bprev = 0
                    return True
                if byte == SEMI:  # nested '#;'
                    self.sk_targets.append(self.sk_depth)
                    return True
                if self.sk_depth > target:
                    if byte == LPAR:  # '#(' inside the omitted list
                        self.sk_depth += 1
                    return True
                # at the omission's own level: the '#' starts the datum
                if byte == LPAR:  # '#('
                    self.sk_depth += 1
                    return True
                self.sk_in_atom = 1
                continue

            if self.sk_in_atom:
                if byte in ATOM_DELIMS:
                    self.sk_in_atom = 0
                    if self.sk_depth == target and self._skip_complete():
                        return False  # delimiter lies outside the datum
                    continue
                return True

            if self.sk_depth > target:
                # inside an omitted list
                if byte == LPAR:
                    self.sk_depth += 1
                elif byte == RPAR:
                    self.sk_depth -= 1
                    if self.sk_depth == target:
                        # the ')' belongs to the omitted datum and is consumed
                        self._skip_complete()
                elif byte == QUOTE:
                    self.sk_overlay = O_STRING
                    self.sk_esc = 0
                    self.sk_overlay_datum = 0
                elif byte == SEMI:
                    self.sk_overlay = O_LINE
                elif byte == HASH:
                    self.sk_await = 1
                return True

            # between datums of an omission
            if byte in WS:
                return True
            if byte == LPAR:
                self.sk_depth += 1
            elif byte == RPAR:
                pass  # stray ')' is not a datum
            elif byte == QUOTE:
                self.sk_overlay = O_STRING
                self.sk_esc = 0
                self.sk_overlay_datum = 1
            elif byte == SEMI:
                self.sk_overlay = O_LINE
            elif byte == HASH:
                self.sk_await = 1
            else:
                self.sk_in_atom = 1
            return True

    # -------------------------------------------------------------- reading
    def _main_byte(self, byte):
        mode = self.mode

        if mode == M_HASH:
            self._resolve_hash(byte)
            return

        if mode == M_LINE:
            if byte == NEWLINE:
                self.mode = M_NORMAL
            self._cap(byte)
            return

        if mode == M_BLOCK:
            self._block_byte(byte)
            return

        if mode == M_STRING:
            self._cap(byte)
            if byte == BSLASH:
                self.mode = M_ESCAPE
            elif byte == QUOTE:
                self.mode = M_NORMAL
                if self.depth == 0:
                    self._emit()
            return

        if mode == M_ESCAPE:
            self._cap(byte)
            self.mode = M_STRING
            return

        if mode == M_ATOM:
            if byte not in ATOM_DELIMS:
                self._cap(byte)
                return
            self.mode = M_NORMAL
            if self.depth == 0:
                self._emit()
            # the delimiter is reprocessed as normal syntax below

        if byte in WS:
            self._cap(byte)
            return

        if byte == HASH:
            self._cap(byte)
            self.mode = M_HASH
            return

        if byte == SEMI:
            self._cap(byte)
            self.mode = M_LINE
            return

        if byte == LPAR:
            if not self.in_form:
                self._open_form(self.pos)
            self._cap(byte)
            self.depth += 1
            return

        if byte == RPAR:
            if not self.in_form:
                return  # stray close paren at top level
            self._cap(byte)
            self.depth -= 1
            if self.depth == 0:
                self._emit()
            return

        if byte == QUOTE:
            if not self.in_form:
                self._open_form(self.pos)
            self._cap(byte)
            self.mode = M_STRING
            return

        if not self.in_form:
            self._open_form(self.pos)
        self._cap(byte)
        self.mode = M_ATOM

    def _resolve_hash(self, byte):
        if byte == SEMI:  # datum comment: omit the next datum
            self._cap(byte)
            self.mode = M_NORMAL
            self._start_skip()
            return
        if byte == PIPE:  # nestable block comment
            self._cap(byte)
            self.mode = M_BLOCK
            self.block_depth = 1
            self.block_prev = 0
            return
        if byte == LPAR:  # '#(' datum
            self.mode = M_NORMAL
            if not self.in_form:
                self._open_form(self.pos - 1)
                self.capture.append(HASH)
            self._cap(byte)
            self.depth += 1
            return
        if self.in_form:
            # inside a visible form a lone '#' is just token text
            self.mode = M_ATOM
            self._main_byte(byte)
            return
        if byte in ATOM_DELIMS:
            # a lone '#' is a complete top-level datum; reprocess delimiter
            self.mode = M_NORMAL
            self._open_form(self.pos - 1)
            self.capture.append(HASH)
            self._emit()
            self._main_byte(byte)
            return
        # a token such as '#t': the '#' starts the datum
        self._open_form(self.pos - 1)
        self.capture.append(HASH)
        self.mode = M_ATOM
        self._cap(byte)

    def _block_byte(self, byte):
        self._cap(byte)
        if self.block_prev == 1:
            self.block_prev = 0
            if byte == HASH:
                self.block_depth -= 1
                if self.block_depth == 0:
                    self.mode = M_NORMAL
                return
        elif self.block_prev == 2:
            self.block_prev = 0
            if byte == PIPE:
                self.block_depth += 1
                return
        if byte == HASH:
            self.block_prev = 2
        elif byte == PIPE:
            self.block_prev = 1

    # -------------------------------------------------------------- persist
    def dump_state(self):
        """Serialise the resumable state, enforcing the 128 byte budget."""
        out = bytearray((STATE_VERSION, self.mode))
        flags = (1 if self.in_form else 0) | (4 if self.skip_active else 0)
        out.append(flags)
        _put_varint(out, self.pos)
        if self.in_form:
            _put_varint(out, self.form_start)
            _put_varint(out, self.last_end)
            _put_varint(out, self.depth)
            _put_varint(out, len(self.capture))
            out.extend(self.capture)
        if self.mode == M_BLOCK:
            _put_varint(out, self.block_depth)
            out.append(self.block_prev)
        if self.skip_active:
            out.append(
                self.sk_overlay
                | (self.sk_esc << 2)
                | (self.sk_overlay_datum << 3)
                | (self.sk_in_atom << 4)
                | (self.sk_await << 5)
            )
            _put_varint(out, self.sk_depth)
            if self.sk_overlay == O_BLOCK:
                _put_varint(out, self.sk_bdepth)
                out.append(self.sk_bprev)
            runs = []
            for target in self.sk_targets:
                if runs and runs[-1][0] == target:
                    runs[-1][1] += 1
                else:
                    runs.append([target, 1])
            _put_varint(out, len(runs))
            last = 0
            for target, count in runs:
                _put_varint(out, target - last)
                _put_varint(out, count)
                last = target
        if len(out) > MAX_STATE_BYTES:
            raise StateTooLarge(
                "resume state is %d bytes, budget is %d"
                % (len(out), MAX_STATE_BYTES)
            )
        return bytes(out)

    @classmethod
    def from_state(cls, blob):
        buf = bytes(blob)
        if not buf or buf[0] != STATE_VERSION:
            raise ValueError("unsupported reader state")
        reader = cls()
        reader.mode = buf[1]
        flags = buf[2]
        reader.pos, i = _get_varint(buf, 3)
        reader.in_form = bool(flags & 1)
        if reader.in_form:
            reader.form_start, i = _get_varint(buf, i)
            reader.last_end, i = _get_varint(buf, i)
            reader.depth, i = _get_varint(buf, i)
            length, i = _get_varint(buf, i)
            reader.capture = bytearray(buf[i : i + length])
            i += length
        if reader.mode == M_BLOCK:
            reader.block_depth, i = _get_varint(buf, i)
            reader.block_prev = buf[i]
            i += 1
        if flags & 4:
            aux = buf[i]
            i += 1
            reader.sk_overlay = aux & 3
            reader.sk_esc = (aux >> 2) & 1
            reader.sk_overlay_datum = (aux >> 3) & 1
            reader.sk_in_atom = (aux >> 4) & 1
            reader.sk_await = (aux >> 5) & 1
            reader.sk_depth, i = _get_varint(buf, i)
            if reader.sk_overlay == O_BLOCK:
                reader.sk_bdepth, i = _get_varint(buf, i)
                reader.sk_bprev = buf[i]
                i += 1
            run_count, i = _get_varint(buf, i)
            targets = []
            last = 0
            for _ in range(run_count):
                delta, i = _get_varint(buf, i)
                count, i = _get_varint(buf, i)
                last += delta
                targets.extend([last] * count)
            reader.skip_active = True
            reader.sk_targets = targets
        if i != len(buf):
            raise ValueError("trailing bytes in reader state")
        return reader


# --------------------------------------------------------------- helpers
def parse_events(data, chunk_sizes=None):
    """Parse *data*; return reference-shaped ``[offset, ["form", text]]``."""
    if isinstance(data, str):
        data = data.encode()
    reader = StreamReader()
    if chunk_sizes is None:
        reader.feed(data)
    else:
        offset = 0
        for size in chunk_sizes:
            reader.feed(data[offset : offset + size])
            offset += size
        if offset < len(data):
            reader.feed(data[offset:])
    reader.close()
    return reader.events


def form_texts(events):
    return [event[1][1] for event in events]
