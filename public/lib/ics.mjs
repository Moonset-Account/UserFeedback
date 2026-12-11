// RFC 5545-style content line folding / unfolding and minimal public
// serialisation. No I/O here so the exact same module runs in Node tests
// and in the browser page served from disk.
//
// Rules implemented:
//   * every physical line is at most 75 UTF-8 octets, line break excluded
//   * CRLF separates physical lines
//   * a folded continuation line starts with exactly one linear white space,
//     and that space counts towards the 75-octet budget
//   * folding never splits a byte, a code point, or (when it fits) a grapheme
//     cluster, so unfolding is lossless
//   * only whitelisted public fields reach the serialised bytes; anything
//     else on the record (internal organiser notes, private markers, their
//     folded continuation lines) is never rendered

const CRLF = "\r\n";
const MAX_OCTETS = 75;

const encoder = new TextEncoder();

export const PUBLIC_EVENT_KEYS = Object.freeze([
  "uid",
  "dtstamp",
  "start",
  "end",
  "summary",
  "location",
  "sequence",
  "status",
]);

export class FoldError extends Error {}
export class ParseError extends Error {}

export function octets(value) {
  return encoder.encode(value).length;
}

const segmenter =
  typeof Intl !== "undefined" && typeof Intl.Segmenter === "function"
    ? new Intl.Segmenter("zh", { granularity: "grapheme" })
    : null;

// Yield atomic chunks small enough that a continuation line can always hold
// one of them (1 leading space + chunk <= 75 octets).
function* atoms(text) {
  const yieldIfFits = function* (chunk) {
    if (octets(chunk) <= MAX_OCTETS - 1) {
      yield chunk;
      return;
    }
    // A single grapheme cluster bigger than a continuation can hold (long ZWJ
    // emoji sequences). Fall back to code points: octet-exact and still
    // lossless, even though the cluster is split across physical lines.
    for (const cp of chunk) yield cp;
  };

  if (segmenter) {
    for (const part of segmenter.segment(text)) {
      yield* yieldIfFits(part.segment);
    }
  } else {
    for (const part of text) yield* yieldIfFits(part);
  }
}

// Fold one logical content line into physical lines
// (joined with CRLF, no trailing CRLF).
export function foldLine(line) {
  if (typeof line !== "string") {
    throw new FoldError("content line must be a string");
  }
  if (line.includes("\r") || line.includes("\n")) {
    throw new FoldError("content line must not contain CR or LF");
  }

  const physical = [];
  let current = "";
  let currentOctets = 0;
  let budget = MAX_OCTETS; // first physical line has no leading space

  for (const atom of atoms(line)) {
    const size = octets(atom);
    if (currentOctets + size > budget) {
      physical.push(current);
      current = " " + atom;
      currentOctets = 1 + size;
      budget = MAX_OCTETS;
    } else {
      current += atom;
      currentOctets += size;
    }
  }

  physical.push(current);
  return physical.join(CRLF);
}

// Split physical lines, dropping the final empty element produced by the
// terminating CRLF.
export function physicalLines(text) {
  let body = text;
  if (body.endsWith(CRLF)) body = body.slice(0, -CRLF.length);
  return body.split(CRLF);
}

export function inspectText(text) {
  const lines = physicalLines(text);
  const records = lines.map((line, index) => ({
    index,
    octets: octets(line),
    text: line,
  }));
  const violations = [];
  records.forEach((r) => {
    if (r.octets > MAX_OCTETS) {
      violations.push(`line ${r.index} is ${r.octets} octets`);
    }
  });
  const stripped = text.replace(/\r\n/g, "");
  if (stripped.includes("\r") || stripped.includes("\n")) {
    violations.push("found a line break that is not CRLF");
  }
  return {
    lines: records,
    maxOctets: records.reduce((m, r) => Math.max(m, r.octets), 0),
    violations,
  };
}

// Strict unfolding: continuation lines must begin with one space and are
// only merged into the immediately preceding logical line.
export function unfold(text) {
  const lines = physicalLines(text);
  const logical = [];
  for (const line of lines) {
    if (line.startsWith(" ")) {
      if (logical.length === 0) {
        throw new ParseError("continuation line without a predecessor");
      }
      logical[logical.length - 1] += line.slice(1);
    } else {
      logical.push(line);
    }
  }
  return logical;
}

const TEXT_ESCAPES = { "\\": "\\\\", ";": "\\;", ",": "\\,", "\n": "\\n", "\r": "\\r" };

export function escapeText(value) {
  return value.replace(/[\\;,]/g, (ch) => TEXT_ESCAPES[ch]).replace(/\r\n?|\n/g, "\\n");
}

export function unescapeText(value) {
  let out = "";
  for (let i = 0; i < value.length; i += 1) {
    const ch = value[i];
    if (ch !== "\\") {
      out += ch;
      continue;
    }
    const next = value[i + 1];
    if (next === undefined) {
      out += "\\";
      break;
    }
    if (next === "n" || next === "N") out += "\n";
    else if (next === "r" || next === "R") out += "\r";
    else out += next; // \\ \; \,
    i += 1;
  }
  return out;
}

// Keep the wall-clock digits of the selected batch verbatim; never round-trip
// them through Date (that would shift cross-day times via the local zone).
const DATETIME_RE =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})?$/;

export function toIcsDateTime(iso) {
  const match = typeof iso === "string" ? iso.match(DATETIME_RE) : null;
  if (!match) {
    throw new ParseError(`invalid date-time: ${String(iso)}`);
  }
  const [, y, mo, d, h, mi, s, zone] = match;
  const value = `${y}${mo}${d}T${h}${mi}${s}`;
  const rangeError = validateFields(y, mo, d, h, mi, s, zone);
  if (rangeError) throw new ParseError(`invalid date-time: ${String(iso)} (${rangeError})`);
  if (zone === "Z") {
    return { value: `${value}Z`, tzid: null, utc: true };
  }
  if (zone) {
    const sign = zone[0] === "-" ? "-" : "+";
    const offset = zone.slice(1).replace(":", "");
    return { value, tzid: null, utc: false, offset: `${sign}${offset}` };
  }
  return { value, tzid: null, utc: false };
}

function within(value, low, high) {
  const n = Number(value);
  return Number.isInteger(n) && n >= low && n <= high;
}

function daysInMonth(year, month) {
  return new Date(Date.UTC(Number(year), Number(month), 0)).getUTCDate();
}

// Calendar-field validation only; never converts the value to an instant.
function validateFields(y, mo, d, h, mi, s, zone) {
  if (!within(y, 1900, 9999)) return "year";
  if (!within(mo, 1, 12)) return "month";
  if (!within(d, 1, daysInMonth(y, mo))) return "day";
  if (!within(h, 0, 23)) return "hour";
  if (!within(mi, 0, 59)) return "minute";
  if (!within(s, 0, 60)) return "second";
  if (zone && zone !== "Z") {
    if (!within(zone.slice(1, 3), 0, 23) || !within(zone.slice(4), 0, 59)) return "offset";
  }
  return null;
}

// Resolve the exact property form (name/params/value) for an ISO date-time.
// Wall-clock digits are preserved verbatim; an explicit numeric offset in the
// source must be represented by a TZID, otherwise we refuse rather than shift
// the instant silently.
export function dateTimeParts(name, iso, tzid) {
  const parsed = toIcsDateTime(iso);
  if (parsed.utc) return { name, tzid: null, value: parsed.value };
  if (parsed.offset) {
    if (!tzid) {
      throw new ParseError(`date-time ${iso} needs a TZID to keep its exact digits`);
    }
    return { name, tzid, value: parsed.value };
  }
  return { name, tzid: null, value: parsed.value };
}

function dateTimeLine(name, iso, tzid) {
  const parts = dateTimeParts(name, iso, tzid);
  return parts.tzid
    ? `${name};TZID=${parts.tzid}:${parts.value}`
    : `${name}:${parts.value}`;
}

// Build the public view of a batch record. This is the data-minimisation
// boundary: keys not listed in PUBLIC_EVENT_KEYS never cross it.
export function toPublicEvent(record) {
  if (!record || typeof record !== "object") {
    throw new TypeError("event record must be an object");
  }
  const view = {};
  for (const key of PUBLIC_EVENT_KEYS) {
    if (record[key] !== undefined) view[key] = record[key];
  }
  for (const required of ["uid", "start", "end", "summary"]) {
    if (view[required] === undefined || view[required] === null) {
      throw new TypeError(`event is missing required field ${required}`);
    }
  }
  return view;
}

export function serializeCalendar(records, options = {}) {
  const {
    prodid = "-//Feedback Studio//Synthetic Public Calendar//EN",
    tzid = "Asia/Shanghai",
    calendarName = null,
  } = options;
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", `PRODID:${prodid}`, "CALSCALE:GREGORIAN"];
  if (calendarName) lines.push(`X-WR-CALNAME:${escapeText(calendarName)}`);

  for (const record of records) {
    const event = toPublicEvent(record);
    lines.push("BEGIN:VEVENT");
    lines.push(`UID:${event.uid}`);
    lines.push(dateTimeLine("DTSTAMP", event.dtstamp ?? event.start, null));
    lines.push(dateTimeLine("DTSTART", event.start, tzid));
    lines.push(dateTimeLine("DTEND", event.end, tzid));
    lines.push(`SUMMARY:${escapeText(event.summary)}`);
    if (event.location) lines.push(`LOCATION:${escapeText(event.location)}`);
    if (event.status) lines.push(`STATUS:${event.status}`);
    lines.push(`SEQUENCE:${event.sequence ?? 0}`);
    lines.push("END:VEVENT");
  }
  lines.push("END:VCALENDAR");

  return lines.map(foldLine).join(CRLF) + CRLF;
}

export function parseCalendar(text) {
  const logical = unfold(text);
  const stack = [];
  const events = [];
  let current = null;

  for (const line of logical) {
    const colon = line.indexOf(":");
    if (colon < 0) throw new ParseError(`malformed content line: ${line.slice(0, 40)}`);
    const head = line.slice(0, colon);
    const rawValue = line.slice(colon + 1);
    const [name, ...paramParts] = head.split(";");
    const params = {};
    for (const param of paramParts) {
      const eq = param.indexOf("=");
      if (eq < 0) params[param.toUpperCase()] = "";
      else params[param.slice(0, eq).toUpperCase()] = param.slice(eq + 1);
    }
    const upper = name.toUpperCase();

    if (upper === "BEGIN") {
      const kind = rawValue.toUpperCase();
      stack.push(kind);
      if (kind === "VEVENT") current = { params: {}, props: {} };
      else if (kind === "VCALENDAR") current = null;
      continue;
    }
    if (upper === "END") {
      const kind = rawValue.toUpperCase();
      if (stack.pop() !== kind) throw new ParseError(`unbalanced END:${rawValue}`);
      if (kind === "VEVENT") {
        if (!current) throw new ParseError("END:VEVENT without BEGIN:VEVENT");
        events.push(current);
        current = null;
      }
      continue;
    }
    if (!current) continue; // calendar-level properties

    const textish =
      upper === "SUMMARY" || upper === "LOCATION" || upper === "DESCRIPTION";
    const value = textish ? unescapeText(rawValue) : rawValue;
    current.props[upper] = { value, params };
  }

  return { events, logical };
}

export function eventIdentity(event) {
  return {
    uid: event.props.UID?.value ?? null,
    dtstart: event.props.DTSTART
      ? {
          value: event.props.DTSTART.value,
          tzid: event.props.DTSTART.params.TZID ?? null,
        }
      : null,
    dtend: event.props.DTEND
      ? {
          value: event.props.DTEND.value,
          tzid: event.props.DTEND.params.TZID ?? null,
        }
      : null,
    summary: event.props.SUMMARY?.value ?? null,
    location: event.props.LOCATION?.value ?? null,
    sequence: event.props.SEQUENCE?.value ?? null,
  };
}
