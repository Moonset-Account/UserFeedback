package edgeimager

import (
	"bytes"
	"fmt"
	"sort"
	"sync"
)

// Catalog is the read side of a content-addressable image store. All blob
// accesses are verified against the claimed digest.
type Catalog interface {
	// Root returns the digest of the root image index.
	Root() Digest
	// GetBlob returns a copy of the blob identified by d. It returns
	// ErrNotFound when the digest is unknown and ErrDigestMismatch when the
	// stored content does not hash to the claimed digest.
	GetBlob(d Digest) ([]byte, error)
	// EnumerateManifests returns the digests of every image manifest known to
	// the store (including nested manifests and attachments), sorted for
	// deterministic iteration.
	EnumerateManifests() ([]Digest, error)
	// Referrers returns descriptors of artifact-attachment manifests whose
	// subject pointer targets the given digest, sorted by digest. The
	// relationship index is maintained when blobs are ingested, so a
	// subsequently damaged attachment is still discoverable and can be
	// reported as corruption instead of vanishing from enumeration.
	Referrers(subject Digest) ([]Descriptor, error)
}

// WritableCatalog is a Catalog that also accepts blobs and a root pointer.
type WritableCatalog interface {
	Catalog
	// PutBlob stores data and returns its computed digest.
	PutBlob(data []byte) (Digest, error)
	// SetRoot points the store at a new root index digest.
	SetRoot(root Digest) error
}

// MemStore is an in-memory, concurrency-safe Catalog implementation used for
// offline pruning. Content is keyed by digest and verified on every read.
type MemStore struct {
	mu    sync.RWMutex
	blobs map[Digest][]byte
	root  Digest

	// referrerIndex maps subject digest -> attachment descriptors. It is
	// maintained at ingestion time and intentionally not invalidated by later
	// content damage, mirroring a registry's referrers API: callers still
	// enumerate the relationship and observe the integrity failure on fetch.
	referrerIndex map[Digest][]Descriptor
}

// NewMemStore creates an empty in-memory store.
func NewMemStore() *MemStore {
	return &MemStore{
		blobs:         make(map[Digest][]byte),
		referrerIndex: make(map[Digest][]Descriptor),
	}
}

// PutBlob stores a copy of data under its content digest. When data is an
// image manifest carrying a subject pointer, the referrer relationship is
// registered.
func (s *MemStore) PutBlob(data []byte) (Digest, error) {
	if data == nil {
		return "", fmt.Errorf("edgeimager: cannot store nil blob")
	}
	d := SHA256Digest(data)

	s.mu.Lock()
	defer s.mu.Unlock()
	if _, exists := s.blobs[d]; !exists {
		s.blobs[d] = bytes.Clone(data)
		s.indexReferrerLocked(d, data)
	}
	return d, nil
}

// indexReferrerLocked registers the subject relationship of an ingested
// manifest. Callers must hold s.mu. Parse failures are ignored because the
// blob may be a config, layer or index rather than an image manifest.
func (s *MemStore) indexReferrerLocked(d Digest, data []byte) {
	manifest, err := DecodeImageManifest(data)
	if err != nil || manifest.Subject == nil {
		return
	}
	desc := Descriptor{
		MediaType:    manifest.MediaType,
		Digest:       d,
		Size:         int64(len(data)),
		ArtifactType: manifest.ArtifactType,
		Annotations:  cloneStringMap(manifest.Annotations),
		Subject:      cloneDescriptor(manifest.Subject),
	}
	if desc.MediaType == "" {
		desc.MediaType = MediaTypeImageManifest
	}
	for _, existing := range s.referrerIndex[manifest.Subject.Digest] {
		if existing.Digest == d {
			return
		}
	}
	s.referrerIndex[manifest.Subject.Digest] = append(s.referrerIndex[manifest.Subject.Digest], desc)
}

// SetRoot makes d the root index digest.
func (s *MemStore) SetRoot(d Digest) error {
	if err := d.Validate(); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.blobs[d]; !ok {
		return fmt.Errorf("%w: root %s", ErrNotFound, d)
	}
	s.root = d
	return nil
}

// Root returns the current root digest.
func (s *MemStore) Root() Digest {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.root
}

// GetBlob returns a copy of the blob for d, verifying its digest.
func (s *MemStore) GetBlob(d Digest) ([]byte, error) {
	if err := d.Validate(); err != nil {
		return nil, err
	}
	s.mu.RLock()
	data, ok := s.blobs[d]
	s.mu.RUnlock()
	if !ok {
		return nil, fmt.Errorf("%w: %s", ErrNotFound, d)
	}
	if !d.Verify(data) {
		return nil, fmt.Errorf("%w: %s", ErrDigestMismatch, d)
	}
	return bytes.Clone(data), nil
}

// Has reports whether d currently resolves to intact content.
func (s *MemStore) Has(d Digest) bool {
	_, err := s.GetBlob(d)
	return err == nil
}

// Size returns the stored byte length of d without integrity verification.
func (s *MemStore) Size(d Digest) (int, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	data, ok := s.blobs[d]
	return len(data), ok
}

// EnumerateManifests returns every intact stored image-manifest digest.
func (s *MemStore) EnumerateManifests() ([]Digest, error) {
	s.mu.RLock()
	keys := make([]Digest, 0, len(s.blobs))
	for d := range s.blobs {
		keys = append(keys, d)
	}
	s.mu.RUnlock()
	sort.Slice(keys, func(i, j int) bool { return keys[i] < keys[j] })

	out := make([]Digest, 0, len(keys))
	for _, d := range keys {
		data, err := s.GetBlob(d)
		if err != nil {
			continue // corrupt blobs cannot be classified
		}
		if _, err := DecodeImageManifest(data); err == nil {
			out = append(out, d)
		}
	}
	return out, nil
}

// Referrers returns attachment descriptors targeting subject.
func (s *MemStore) Referrers(subject Digest) ([]Descriptor, error) {
	if err := subject.Validate(); err != nil {
		return nil, err
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	refs := s.referrerIndex[subject]
	out := make([]Descriptor, len(refs))
	copy(out, refs)
	sort.Slice(out, func(i, j int) bool { return out[i].Digest < out[j].Digest })
	return out, nil
}

func cloneStringMap(in map[string]string) map[string]string {
	if in == nil {
		return nil
	}
	out := make(map[string]string, len(in))
	for k, v := range in {
		out[k] = v
	}
	return out
}

func cloneDescriptor(in *Descriptor) *Descriptor {
	if in == nil {
		return nil
	}
	cp := *in
	return &cp
}
