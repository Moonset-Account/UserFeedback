/**
 * Canonical clickable citation references.
 *
 * A citation always pins the SOURCE annotation id, the source VERSION and a
 * half-open code-point range inside that version. The link target is an
 * internal synthetic URI (no network is ever performed); permission to open it
 * is re-evaluated by the studio at render/resolve time against the CURRENT
 * authorization state.
 */

const SCHEME = "review-studio";

export function citationKey(ref) {
  return `${ref.annotationId}@v${ref.version}:${ref.start}-${ref.end}`;
}

export function buildCitationHref(ref) {
  if (!ref || ref.annotationId == null || ref.version == null) {
    throw new TypeError("buildCitationHref requires { annotationId, version, start, end }");
  }
  const params = new URLSearchParams();
  if (ref.start != null && ref.end != null) {
    params.set("chars", `${ref.start}-${ref.end}`);
  }
  const query = params.toString();
  return `${SCHEME}://annotations/${encodeURIComponent(String(ref.annotationId))}/versions/${encodeURIComponent(
    String(ref.version),
  )}${query ? `?${query}` : ""}`;
}

export function parseCitationHref(href) {
  const url = new URL(href);
  if (url.protocol !== `${SCHEME}:`) {
    throw new Error(`unsupported citation scheme: ${url.protocol}`);
  }
  let idRaw;
  let versionRaw;
  // Two supported URI shapes:
  //   review-studio://annotations/<id>/versions/<v>?chars=a-b   (authority form)
  //   review-studio:annotations/<id>/versions/<v>?chars=a-b     (authority-less)
  if (url.hostname === "annotations") {
    const parts = url.pathname.split("/").filter(Boolean); // [<id>, "versions", <v>]
    if (parts.length !== 3 || parts[1] !== "versions") {
      throw new Error(`malformed citation href: ${href}`);
    }
    idRaw = parts[0];
    versionRaw = parts[2];
  } else {
    const parts = url.pathname.split("/").filter(Boolean); // ["annotations", <id>, "versions", <v>]
    if (parts.length !== 4 || parts[0] !== "annotations" || parts[2] !== "versions") {
      throw new Error(`malformed citation href: ${href}`);
    }
    idRaw = parts[1];
    versionRaw = parts[3];
  }
  const chars = url.searchParams.get("chars");
  let start = null;
  let end = null;
  if (chars) {
    const match = /^(\d+)-(\d+)$/.exec(chars);
    if (!match) throw new Error(`malformed chars range in citation href: ${chars}`);
    start = Number(match[1]);
    end = Number(match[2]);
  }
  return {
    annotationId: decodeURIComponent(idRaw),
    version: Number(versionRaw),
    start,
    end,
  };
}

/** Normalize a source reference, defaulting the version to `fallbackVersion`. */
export function normalizeSourceRef(source, fallbackVersion = null) {
  if (!source || source.annotationId == null) {
    throw new TypeError("source reference requires annotationId");
  }
  const version = source.version ?? fallbackVersion;
  if (version == null) throw new TypeError("source reference requires a version");
  return {
    annotationId: String(source.annotationId),
    version: Number(version),
    start: Number(source.start ?? 0),
    end: Number(source.end ?? 0),
  };
}
