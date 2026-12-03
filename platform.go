package edgeimager

// VariantOrder is the ordered list of platform variants a target device
// supports. Earlier entries have higher priority. An empty string entry means
// "manifest with no variant claim".
type VariantOrder struct {
	OS           string
	Architecture string
	Variants     []string
}

// Match reports whether p claims to run on the requested (os, architecture).
// A required variant of "" matches both variant-less and any-variant
// manifests; otherwise the variant strings must be equal.
func platformMatches(p *Platform, os, arch, variant string) bool {
	if p == nil {
		return false
	}
	if p.OS != os || p.Architecture != arch {
		return false
	}
	if variant != "" && p.Variant != variant {
		return false
	}
	if len(p.OSFeatures) > 0 {
		// The store models no run-time OS feature negotiation; a platform that
		// requires extra features cannot be claimed as an unqualified match.
		return false
	}
	return true
}

// distinctVariants returns order.Variants without duplicates, preserving
// priority. A single implicit empty variant is added when none are listed so
// that variant-less manifests remain selectable.
func (order VariantOrder) distinctVariants() []string {
	seen := make(map[string]bool, len(order.Variants))
	out := make([]string, 0, len(order.Variants)+1)
	for _, v := range order.Variants {
		if !seen[v] {
			seen[v] = true
			out = append(out, v)
		}
	}
	if len(out) == 0 {
		out = append(out, "")
	}
	return out
}
