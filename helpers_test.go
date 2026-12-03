package edgeimager

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strings"
	"testing"
)

// fixtureBuilder accumulates synthetic content-addressable image data.
type fixtureBuilder struct {
	t      *testing.T
	store  *MemStore
	layers map[string]Digest // named layer -> digest
}

func newFixtureBuilder(t *testing.T) *fixtureBuilder {
	t.Helper()
	return &fixtureBuilder{
		t:      t,
		store:  NewMemStore(),
		layers: make(map[string]Digest),
	}
}

func (b *fixtureBuilder) must(err error) {
	b.t.Helper()
	if err != nil {
		b.t.Fatalf("unexpected error: %v", err)
	}
}

// layer returns a deterministic, unique layer blob for name.
func (b *fixtureBuilder) layer(name string) Descriptor {
	b.t.Helper()
	if d, ok := b.layers[name]; ok {
		return Descriptor{MediaType: "application/vnd.oci.image.layer.v1.tar+gzip", Digest: d, Size: int64(b.sizeOf(d))}
	}
	data := []byte("layer-blob:" + name + ":" + strings.Repeat("L", 8))
	d, err := b.store.PutBlob(data)
	b.must(err)
	b.layers[name] = d
	return Descriptor{MediaType: "application/vnd.oci.image.layer.v1.tar+gzip", Digest: d, Size: int64(len(data))}
}

func (b *fixtureBuilder) config(name string) Descriptor {
	b.t.Helper()
	data := []byte(fmt.Sprintf(`{"config-label":%q}`, name))
	d, err := b.store.PutBlob(data)
	b.must(err)
	return Descriptor{MediaType: "application/vnd.oci.image.config.v1+json", Digest: d, Size: int64(len(data))}
}

// image builds and stores an image manifest with the given layers.
func (b *fixtureBuilder) image(name string, layerNames ...string) (Descriptor, *ImageManifest, []byte) {
	b.t.Helper()
	cfg := b.config("config:" + name)
	layers := make([]Descriptor, 0, len(layerNames))
	for _, ln := range layerNames {
		layers = append(layers, b.layer(ln))
	}
	m := &ImageManifest{
		SchemaVersion: 2,
		MediaType:     MediaTypeImageManifest,
		Config:        cfg,
		Layers:        layers,
		Annotations:   map[string]string{"name": name},
	}
	data, err := MarshalImageManifest(m)
	b.must(err)
	d, err := b.store.PutBlob(data)
	b.must(err)
	desc := Descriptor{
		MediaType: MediaTypeImageManifest,
		Digest:    d,
		Size:      int64(len(data)),
	}
	return desc, m, data
}

// attachment builds an artifact-attachment manifest targeting subject.
func (b *fixtureBuilder) attachment(kind, name string, subject Descriptor) Descriptor {
	b.t.Helper()
	// Attachments use a harmless empty-JSON payload plus one small layer; the
	// library only performs defensive integrity checks on them.
	emptyDigest, err := b.store.PutBlob([]byte("{}"))
	b.must(err)
	layerData := []byte("attachment-payload:" + name)
	payloadDigest, err := b.store.PutBlob(layerData)
	b.must(err)
	m := &ImageManifest{
		SchemaVersion: 2,
		MediaType:     MediaTypeImageManifest,
		ArtifactType:  kind,
		Config:        Descriptor{MediaType: MediaTypeEmptyJSON, Digest: emptyDigest, Size: 2},
		Layers: []Descriptor{{
			MediaType: "application/vnd.oci.image.layer.v1.tar+gzip",
			Digest:    payloadDigest,
			Size:      int64(len(layerData)),
		}},
		Subject: &Descriptor{
			MediaType: subject.MediaType,
			Digest:    subject.Digest,
			Size:      subject.Size,
		},
		Annotations: map[string]string{"name": name},
	}
	data, err := MarshalImageManifest(m)
	b.must(err)
	d, err := b.store.PutBlob(data)
	b.must(err)
	return Descriptor{
		MediaType:    MediaTypeImageManifest,
		Digest:       d,
		Size:         int64(len(data)),
		ArtifactType: kind,
		Subject:      cloneDescriptor(m.Subject),
		Annotations:  map[string]string{"name": name},
	}
}

// index builds and stores an index from descriptors.
func (b *fixtureBuilder) index(descs ...Descriptor) (Descriptor, *Index) {
	b.t.Helper()
	idx := &Index{
		SchemaVersion: 2,
		MediaType:     MediaTypeImageIndex,
		Manifests:     descs,
	}
	data, err := MarshalIndex(idx)
	b.must(err)
	d, err := b.store.PutBlob(data)
	b.must(err)
	return Descriptor{MediaType: MediaTypeImageIndex, Digest: d, Size: int64(len(data))}, idx
}

// setRoot stores root as the store root.
func (b *fixtureBuilder) setRoot(root Descriptor) {
	b.t.Helper()
	b.must(b.store.SetRoot(root.Digest))
}

func (b *fixtureBuilder) sizeOf(d Digest) int {
	n, ok := b.store.Size(d)
	if !ok {
		b.t.Fatalf("unknown digest %s", d)
	}
	return n
}

func platformDesc(desc Descriptor, osName, arch, variant string) Descriptor {
	desc.Platform = &Platform{OS: osName, Architecture: arch, Variant: variant}
	return desc
}

// corruptBlob overwrites the stored content for d with bytes that fail
// digest verification, simulating damaged offline content. The persistent
// referrer relationship index is deliberately left untouched so the damaged
// attachment remains discoverable.
func corruptBlob(store *MemStore, d Digest) {
	store.mu.Lock()
	defer store.mu.Unlock()
	original := store.blobs[d]
	tampered := bytes.Clone(original)
	if len(tampered) == 0 {
		tampered = []byte("corrupt")
	} else {
		tampered[0] = tampered[0] ^ 0xFF
		if bytes.Equal(tampered, original) {
			tampered = append(tampered, 'x')
		}
	}
	store.blobs[d] = tampered
}

// removeBlob deletes d from the store, simulating missing offline content.
func removeBlob(store *MemStore, d Digest) {
	store.mu.Lock()
	defer store.mu.Unlock()
	delete(store.blobs, d)
}

func mustDecodeIndex(t *testing.T, data []byte) *Index {
	t.Helper()
	idx, err := DecodeIndex(data)
	if err != nil {
		t.Fatalf("DecodeIndex: %v", err)
	}
	return idx
}

func assertJSONRoundTrip(t *testing.T, v any) {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	if err := json.Unmarshal(data, v); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
}
