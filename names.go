package certassoc

import "strings"

// normalizeName lower-cases an ASCII DNS name, trims surrounding whitespace
// and a single trailing root dot. It does not perform IDN/punycode
// conversion; inputs are expected to be ASCII DNS labels as supplied by the
// handshake layer.
func normalizeName(name string) string {
	n := strings.ToLower(strings.TrimSpace(name))
	n = strings.TrimSuffix(n, ".")
	return n
}

// NameVerified reports whether serviceName is covered by one of the verified
// names produced by the handshake under an anchor. Matching is
// case-insensitive and tolerates a trailing root dot. A left-most wildcard
// label ("*.example.com") matches exactly one non-empty, dot-free label
// (so it matches "mx.example.com" but not "example.com" or
// "a.b.example.com"), following the usual wildcard convention.
func NameVerified(verifiedNames []string, serviceName string) bool {
	return MatchingVerifiedName(verifiedNames, serviceName) != ""
}

// MatchingVerifiedName returns the verified-name entry that covers
// serviceName, or "" when none does. The returned string is the original
// entry (trimmed only by normalization decisions internally).
func MatchingVerifiedName(verifiedNames []string, serviceName string) string {
	want := normalizeName(serviceName)
	if want == "" {
		return ""
	}
	for _, raw := range verifiedNames {
		got := normalizeName(raw)
		if got == "" {
			continue
		}
		if got == want {
			return raw
		}
		if strings.HasPrefix(got, "*.") {
			suffix := got[1:] // ".example.com"
			if strings.HasSuffix(want, suffix) {
				leftLabel := strings.TrimSuffix(want, suffix)
				if leftLabel != "" && !strings.Contains(leftLabel, ".") {
					return raw
				}
			}
		}
	}
	return ""
}
