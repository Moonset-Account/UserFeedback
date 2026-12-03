package edgeimager

import (
	"encoding/json"
	"fmt"
)

// Media types used by the in-memory content model. They mirror the OCI image
// and artifact-spec vocabulary.
const (
	MediaTypeImageManifest = "application/vnd.oci.image.manifest.v1+json"
	MediaTypeImageIndex    = "application/vnd.oci.image.index.v1+json"
	MediaTypeEmptyJSON     = "application/vnd.oci.empty.v1+json"
)

// Platform describes the platform a manifest descriptor claims to run on.
type Platform struct {
	Architecture string   `json:"architecture"`
	OS           string   `json:"os"`
	OSVersion    string   `json:"os.version,omitempty"`
	OSFeatures   []string `json:"os.features,omitempty"`
	Variant      string   `json:"variant,omitempty"`
}

// Descriptor points at content by digest. Platform is set for platform
// descriptors inside an index; ArtifactType classifies artifact attachments;
// Subject is used by attachment manifests to point at their target.
type Descriptor struct {
	MediaType    string            `json:"mediaType"`
	Digest       Digest            `json:"digest"`
	Size         int64             `json:"size"`
	ArtifactType string            `json:"artifactType,omitempty"`
	Platform     *Platform         `json:"platform,omitempty"`
	Subject      *Descriptor       `json:"subject,omitempty"`
	Annotations  map[string]string `json:"annotations,omitempty"`
}

// ImageManifest is a runnable image manifest. Subject is non-nil for artifact
// attachment manifests.
type ImageManifest struct {
	SchemaVersion int               `json:"schemaVersion"`
	MediaType     string            `json:"mediaType,omitempty"`
	ArtifactType  string            `json:"artifactType,omitempty"`
	Config        Descriptor        `json:"config"`
	Layers        []Descriptor      `json:"layers"`
	Subject       *Descriptor       `json:"subject,omitempty"`
	Annotations   map[string]string `json:"annotations,omitempty"`
}

// Index is a manifest list. Its manifests may reference either image
// manifests (with a platform) or further nested indexes (without one).
type Index struct {
	SchemaVersion int               `json:"schemaVersion"`
	MediaType     string            `json:"mediaType,omitempty"`
	Manifests     []Descriptor      `json:"manifests"`
	Annotations   map[string]string `json:"annotations,omitempty"`
}

// IsIndexMediaType reports whether mt is an index/list media type.
func IsIndexMediaType(mt string) bool {
	return mt == MediaTypeImageIndex
}

// IsImageManifestMediaType reports whether mt is an image-manifest media type.
func IsImageManifestMediaType(mt string) bool {
	return mt == MediaTypeImageManifest
}

// DecodeIndex decodes an index blob, rejecting image manifests.
func DecodeIndex(data []byte) (*Index, error) {
	var probe struct {
		MediaType string            `json:"mediaType"`
		Manifests []json.RawMessage `json:"manifests"`
	}
	if err := json.Unmarshal(data, &probe); err != nil {
		return nil, fmt.Errorf("edgeimager: decoding index: %w", err)
	}
	if probe.Manifests == nil && !IsIndexMediaType(probe.MediaType) {
		return nil, fmt.Errorf("edgeimager: blob is not an index (mediaType=%q)", probe.MediaType)
	}
	var idx Index
	if err := json.Unmarshal(data, &idx); err != nil {
		return nil, fmt.Errorf("edgeimager: decoding index: %w", err)
	}
	return &idx, nil
}

// DecodeImageManifest decodes an image-manifest blob, rejecting indexes.
func DecodeImageManifest(data []byte) (*ImageManifest, error) {
	var probe struct {
		MediaType string            `json:"mediaType"`
		Manifests []json.RawMessage `json:"manifests"`
	}
	if err := json.Unmarshal(data, &probe); err != nil {
		return nil, fmt.Errorf("edgeimager: decoding image manifest: %w", err)
	}
	if probe.Manifests != nil || IsIndexMediaType(probe.MediaType) {
		return nil, fmt.Errorf("edgeimager: blob is an index, not an image manifest")
	}
	var m ImageManifest
	if err := json.Unmarshal(data, &m); err != nil {
		return nil, fmt.Errorf("edgeimager: decoding image manifest: %w", err)
	}
	return &m, nil
}

// MarshalIndex re-encodes an index deterministically.
func MarshalIndex(idx *Index) ([]byte, error) {
	if idx.SchemaVersion == 0 {
		idx.SchemaVersion = 2
	}
	if idx.MediaType == "" {
		idx.MediaType = MediaTypeImageIndex
	}
	data, err := json.MarshalIndent(idx, "", "  ")
	if err != nil {
		return nil, fmt.Errorf("edgeimager: encoding index: %w", err)
	}
	return data, nil
}

// MarshalImageManifest re-encodes an image manifest deterministically.
func MarshalImageManifest(m *ImageManifest) ([]byte, error) {
	if m.SchemaVersion == 0 {
		m.SchemaVersion = 2
	}
	if m.MediaType == "" {
		m.MediaType = MediaTypeImageManifest
	}
	data, err := json.MarshalIndent(m, "", "  ")
	if err != nil {
		return nil, fmt.Errorf("edgeimager: encoding image manifest: %w", err)
	}
	return data, nil
}
