package edgeimager

import (
	"errors"
	"fmt"
	"strings"
)

// Corruption records a descriptor that claimed to match a target but whose
// content (or nested content) could not be verified.
type Corruption struct {
	// Device is the target device on whose behalf the claim was evaluated.
	Device string
	// Path is the sequence of index-entry names from the root index to the
	// corrupted descriptor, inclusive.
	Path []string
	// Descriptor is the descriptor that referenced the unusable content.
	Descriptor Descriptor
	// Reason is ErrNotFound or wraps ErrDigestMismatch.
	Reason error
}

// PathString renders Path as "root > child > descriptor".
func (c Corruption) PathString() string {
	return strings.Join(c.Path, " > ")
}

func (c Corruption) String() string {
	return fmt.Sprintf("device %q: corrupted candidate at %s (digest %s): %v",
		c.Device, c.PathString(), c.Descriptor.Digest, c.Reason)
}

// NoMatchError is returned when no intact runnable manifest exists for a
// device across its whole variant order. It carries every corruption observed
// while evaluating matching candidates, so callers can report the damaged
// paths instead of failing silently.
type NoMatchError struct {
	Device     string
	Order      VariantOrder
	Corruption []Corruption
}

func (e *NoMatchError) Error() string {
	return fmt.Sprintf("edgeimager: no intact runnable manifest for device %q (os=%s arch=%s variants=%v)",
		e.Device, e.Order.OS, e.Order.Architecture, e.Order.Variants)
}

// Is supports errors.Is for both *NoMatchError values and the ErrNoMatch
// sentinel.
func (e *NoMatchError) Is(target error) bool {
	if target == ErrNoMatch {
		return true
	}
	_, ok := target.(*NoMatchError)
	return ok
}

// ErrNoMatch is the sentinel matched by errors.Is for NoMatchError.
var ErrNoMatch = errors.New("edgeimager: no matching runnable manifest")

// Selection is the result of selecting one runnable manifest for a device.
type Selection struct {
	Device        string
	Variant       string
	Descriptor    Descriptor
	Manifest      *ImageManifest
	ManifestBytes []byte
	// IndexPath is the path of index-entry names from the root to the
	// selected manifest descriptor.
	IndexPath []string
}

// Select walks the root index of catalog and returns the first intact runnable
// image manifest for device, honoring the variant priority of order.
//
// When a higher-priority candidate claims to match but its content is
// damaged, the failure is appended to the returned corruption slice together
// with its index path, and evaluation continues with the next candidate.
func Select(catalog Catalog, device string, order VariantOrder) (*Selection, []Corruption, error) {
	sel := &selector{
		catalog: catalog,
		device:  device,
		order:   order,
	}
	rootPath := []string{fmt.Sprintf("root[%s]", catalog.Root())}
	for _, variant := range order.distinctVariants() {
		if found := sel.find(catalog.Root(), rootPath, variant); found != nil {
			return found, sel.corruptions, nil
		}
	}
	return nil, sel.corruptions, &NoMatchError{
		Device:     device,
		Order:      order,
		Corruption: append([]Corruption(nil), sel.corruptions...),
	}
}

type selector struct {
	catalog     Catalog
	device      string
	order       VariantOrder
	corruptions []Corruption
}

// find searches the index identified by indexDigest for an intact matching
// image manifest of the given variant, recursing into nested indexes.
func (s *selector) find(indexDigest Digest, path []string, variant string) *Selection {
	data, err := s.catalog.GetBlob(indexDigest)
	if err != nil {
		s.record(path, Descriptor{MediaType: MediaTypeImageIndex, Digest: indexDigest}, err)
		return nil
	}
	idx, err := DecodeIndex(data)
	if err != nil {
		s.record(path, Descriptor{MediaType: MediaTypeImageIndex, Digest: indexDigest}, err)
		return nil
	}
	for _, desc := range idx.Manifests {
		entryPath := append(append([]string(nil), path...), entryName(desc))
		if desc.Platform != nil {
			// A platform descriptor that actually points at another index is
			// an outer os/arch grouping: variant specificity lives on the
			// child entries, so recurse whenever os/arch match regardless of
			// the variant currently being evaluated.
			if IsIndexMediaType(desc.MediaType) || s.blobLooksLikeIndex(desc) {
				if desc.Platform.OS == s.order.OS && desc.Platform.Architecture == s.order.Architecture {
					if found := s.find(desc.Digest, entryPath, variant); found != nil {
						return found
					}
				}
				continue
			}
			if !platformMatches(desc.Platform, s.order.OS, s.order.Architecture, variant) {
				continue
			}
			if sel := s.tryManifest(desc, entryPath, variant); sel != nil {
				return sel
			}
			continue
		}
		if IsIndexMediaType(desc.MediaType) || s.blobLooksLikeIndex(desc) {
			if found := s.find(desc.Digest, entryPath, variant); found != nil {
				return found
			}
		}
	}
	return nil
}

// tryManifest verifies a matching manifest descriptor together with its
// config and all layers. It returns the selection on success, records one
// corruption and returns nil on the first failure.
func (s *selector) tryManifest(desc Descriptor, path []string, variant string) *Selection {
	data, err := s.catalog.GetBlob(desc.Digest)
	if err != nil {
		s.record(path, desc, err)
		return nil
	}
	if IsIndexMediaType(desc.MediaType) || looksLikeIndex(data) {
		// The descriptor claims a platform but points at an index: recurse so
		// nested per-variant manifests are still reachable.
		if found := s.find(desc.Digest, path, variant); found != nil {
			return found
		}
		return nil
	}
	manifest, err := DecodeImageManifest(data)
	if err != nil {
		s.record(path, desc, err)
		return nil
	}
	if _, err := s.catalog.GetBlob(manifest.Config.Digest); err != nil {
		s.record(append(path, "config:"+manifest.Config.Digest.String()), manifest.Config, err)
		return nil
	}
	for _, layer := range manifest.Layers {
		if _, err := s.catalog.GetBlob(layer.Digest); err != nil {
			s.record(append(path, "layer:"+layer.Digest.String()), layer, err)
			return nil
		}
	}
	return &Selection{
		Device:        s.device,
		Variant:       variant,
		Descriptor:    desc,
		Manifest:      manifest,
		ManifestBytes: data,
		IndexPath:     path,
	}
}

func (s *selector) blobLooksLikeIndex(desc Descriptor) bool {
	data, err := s.catalog.GetBlob(desc.Digest)
	if err != nil {
		// Do not record here: the caller proceeds to tryManifest, which
		// reports the same failure together with the descriptor's full path.
		return false
	}
	return looksLikeIndex(data)
}

func looksLikeIndex(data []byte) bool {
	if _, err := DecodeIndex(data); err == nil {
		return true
	}
	return false
}

func (s *selector) record(path []string, desc Descriptor, reason error) {
	c := Corruption{
		Device:     s.device,
		Path:       append([]string(nil), path...),
		Descriptor: desc,
		Reason:     reason,
	}
	for _, existing := range s.corruptions {
		if sameCorruption(existing, c) {
			return
		}
	}
	s.corruptions = append(s.corruptions, c)
}

func sameCorruption(a, b Corruption) bool {
	if a.Device != b.Device || a.Descriptor.Digest != b.Descriptor.Digest || len(a.Path) != len(b.Path) {
		return false
	}
	for i := range a.Path {
		if a.Path[i] != b.Path[i] {
			return false
		}
	}
	return true
}

func entryName(desc Descriptor) string {
	if desc.Platform != nil {
		v := desc.Platform.Variant
		if v != "" {
			v = "/" + v
		}
		return fmt.Sprintf("%s/%s%s", desc.Platform.OS, desc.Platform.Architecture, v)
	}
	return fmt.Sprintf("index[%s]", desc.Digest)
}
