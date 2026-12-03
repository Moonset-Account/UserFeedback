package edgeimager

import (
	"sync"
	"testing"
)

// TestMemStoreConcurrentAccess exercises mixed reads and writes under the
// race detector. The store must stay internally consistent and every read
// must verify.
func TestMemStoreConcurrentAccess(t *testing.T) {
	store := NewMemStore()

	// Seed one attachment relationship so Referrers returns data while the
	// writers run.
	cfgData := []byte(`{"parallel":"config"}`)
	cfgDigest, err := store.PutBlob(cfgData)
	if err != nil {
		t.Fatalf("seed config: %v", err)
	}
	layerData := []byte("parallel-layer")
	layerDigest, err := store.PutBlob(layerData)
	if err != nil {
		t.Fatalf("seed layer: %v", err)
	}
	subject := &ImageManifest{
		SchemaVersion: 2,
		MediaType:     MediaTypeImageManifest,
		Config:        Descriptor{MediaType: "application/test.config", Digest: cfgDigest, Size: int64(len(cfgData))},
		Layers:        []Descriptor{{MediaType: "application/test.layer", Digest: layerDigest, Size: int64(len(layerData))}},
	}
	subjectData, err := MarshalImageManifest(subject)
	if err != nil {
		t.Fatalf("marshal subject: %v", err)
	}
	subjectDigest, err := store.PutBlob(subjectData)
	if err != nil {
		t.Fatalf("seed subject: %v", err)
	}
	attachment := &ImageManifest{
		SchemaVersion: 2,
		MediaType:     MediaTypeImageManifest,
		ArtifactType:  kindSignature,
		Config:        Descriptor{MediaType: MediaTypeEmptyJSON, Digest: SHA256Digest([]byte("{}")), Size: 2},
		Subject:       &Descriptor{MediaType: MediaTypeImageManifest, Digest: subjectDigest, Size: int64(len(subjectData))},
	}
	attachmentData, err := MarshalImageManifest(attachment)
	if err != nil {
		t.Fatalf("marshal attachment: %v", err)
	}
	if _, err := store.PutBlob(attachmentData); err != nil {
		t.Fatalf("seed attachment: %v", err)
	}

	const goroutines = 16
	const iterations = 200
	var wg sync.WaitGroup
	for i := 0; i < goroutines; i++ {
		wg.Add(1)
		go func(id int) {
			defer wg.Done()
			for j := 0; j < iterations; j++ {
				d, perr := store.PutBlob(blobFor(id, j))
				if perr != nil {
					t.Errorf("PutBlob: %v", perr)
					return
				}
				if _, gerr := store.GetBlob(d); gerr != nil {
					t.Errorf("GetBlob: %v", gerr)
					return
				}
				refs, rerr := store.Referrers(subjectDigest)
				if rerr != nil {
					t.Errorf("Referrers: %v", rerr)
					return
				}
				if len(refs) != 1 {
					t.Errorf("Referrers count = %d, want 1", len(refs))
					return
				}
				if _, eerr := store.EnumerateManifests(); eerr != nil {
					t.Errorf("EnumerateManifests: %v", eerr)
					return
				}
			}
		}(i)
	}
	wg.Wait()
}

func blobFor(id, j int) []byte {
	return []byte{byte(id), byte(j), byte(j >> 8), 'p', 'a', 'r', 'a', 'l', 'l', 'e', 'l'}
}
