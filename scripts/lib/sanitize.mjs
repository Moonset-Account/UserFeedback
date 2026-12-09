// Defensive, dependency-free markup handling for the synthetic proof pipeline.
//
// The source fragments mix public material (native <h3> heading with <em>
// emphasis and the approved <div class="proof-body">) with internal material
// (HTML comments carrying 题签/旁批 codes, .internal-ticket nodes and
// .margin-note nodes). The synthesizer only ever extracts the two public
// regions and then runs an allowlist filter:
//   * HTML comments are removed outright (they may carry internal codes);
//   * allowed tags are reconstructed WITHOUT attributes;
//   * every other tag token is HTML-escaped, so it can never execute or
//     smuggle markup into the public file;
//   * all text is HTML-escaped.
//
// This is a small allowlist encoder for the closed synthetic pipeline, not a
// general-purpose HTML sanitizer for arbitrary untrusted web content.

export const HEADING_ALLOWED_TAGS = ['em', 'strong', 'br'];
export const BODY_ALLOWED_TAGS = ['p', 'em', 'strong', 'br'];

export function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/** Remove every HTML comment, including comments that span lines. */
export function stripHtmlComments(html) {
  return String(html).replace(/<!--[\s\S]*?-->/g, '');
}

const TAG_TOKEN_RE = /<\/?([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>/g;

/**
 * Filter an HTML fragment against an allowlist of tag names.
 * Allowed tags are emitted canonically with no attributes; disallowed tag
 * tokens are escaped (neutralized) and all text is escaped.
 */
export function sanitizeAllowlisted(html, allowedTags) {
  const allowed = new Set(allowedTags);
  const source = stripHtmlComments(String(html));
  let output = '';
  let cursor = 0;
  TAG_TOKEN_RE.lastIndex = 0;
  let match;

  while ((match = TAG_TOKEN_RE.exec(source)) !== null) {
    output += escapeHtml(source.slice(cursor, match.index));

    const rawTag = match[0];
    const name = match[1].toLowerCase();
    const isClosing = rawTag.startsWith('</');

    if (allowed.has(name)) {
      if (name === 'br') {
        output += '<br>';
      } else if (isClosing) {
        output += `</${name}>`;
      } else {
        output += `<${name}>`;
      }
    } else {
      // Neutralize the whole tag token (e.g. <script>, <img onerror=...>).
      output += escapeHtml(rawTag);
    }
    cursor = TAG_TOKEN_RE.lastIndex;
  }

  output += escapeHtml(source.slice(cursor));
  return output;
}

function extractElementInner(fragment, tagName, classMarker) {
  const source = stripHtmlComments(fragment);
  // Match the opening tag of `tagName` carrying classMarker anywhere in its
  // class attribute (quotes optional), then capture until its close tag.
  const openRe = new RegExp(
    `<${tagName}\\b[^>]*\\bclass\\s*=\\s*['"]?[^'">]*${classMarker}[^'">]*['"]?[^>]*>`,
    'i',
  );
  const open = openRe.exec(source);
  if (!open) {
    throw new Error(`Could not find <${tagName}> with class containing "${classMarker}" in fragment`);
  }
  const closeRe = new RegExp(`</${tagName}\\s*>`, 'i');
  const rest = source.slice(open.index + open[0].length);
  const close = closeRe.exec(rest);
  if (!close) {
    throw new Error(`Could not find closing </${tagName}> for class "${classMarker}"`);
  }
  return rest.slice(0, close.index);
}

/** Extract and sanitize the native heading inner markup (emphasis kept). */
export function extractHeadingHtml(fragment) {
  const inner = extractElementInner(fragment, 'h3', 'proof-heading');
  return sanitizeAllowlisted(inner, HEADING_ALLOWED_TAGS);
}

/** Extract and sanitize the approved body markup. */
export function extractBodyHtml(fragment) {
  const inner = extractElementInner(fragment, 'div', 'proof-body');
  return sanitizeAllowlisted(inner, BODY_ALLOWED_TAGS);
}

/** Strip tags and decode the small entity set our encoder emits (test helper). */
export function plainText(html) {
  return String(html)
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/p>/gi, '\n')
    .replace(/<[^>]*>/g, '')
    .replaceAll('&amp;', '&')
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&quot;', '"')
    .replaceAll('&#39;', "'")
    .replace(/\n+$/, '')
    .trim();
}
