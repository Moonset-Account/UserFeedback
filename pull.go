package edgeimager

import (
	"bytes"
	"fmt"
)

// PullResult is the outcome of re-pulling a device manifest from a pruned
// store.
type PullResult struct {
	Device         string
	Order          VariantOrder
	Selection      *Selection
	ManifestBytes  []byte
	OriginalBytes  []byte
	BytesIdentical bool
}

// Pull re-runs the variant-priority selection against catalog (normally the
// pruned store) for one device.
func Pull(catalog Catalog, device string, order VariantOrder) (*Selection, []Corruption, error) {
	return Select(catalog, device, order)
}

// VerifyPull re-pulls every device from pruned and checks that the obtained
// runnable manifest bytes are byte-identical to the manifest selected from the
// original store. It also re-verifies every config and layer digest through
// the pruned catalog.
func VerifyPull(pruned Catalog, originalSelections []Selection, requests []DeviceRequest) ([]PullResult, error) {
	requestByName := make(map[string]VariantOrder, len(requests))
	for _, req := range requests {
		requestByName[req.Name] = req.Order
	}

	results := make([]PullResult, 0, len(originalSelections))
	var firstErr error
	for _, original := range originalSelections {
		order, ok := requestByName[original.Device]
		if !ok {
			order = VariantOrder{}
		}
		res := PullResult{
			Device:        original.Device,
			Order:         order,
			OriginalBytes: bytes.Clone(original.ManifestBytes),
		}
		sel, _, err := Pull(pruned, original.Device, order)
		if err != nil {
			res.BytesIdentical = false
			results = append(results, res)
			if firstErr == nil {
				firstErr = fmt.Errorf("edgeimager: re-pull for device %q failed: %w", original.Device, err)
			}
			continue
		}
		res.Selection = sel
		res.ManifestBytes = bytes.Clone(sel.ManifestBytes)
		res.BytesIdentical = bytes.Equal(res.ManifestBytes, res.OriginalBytes)
		if !res.BytesIdentical && firstErr == nil {
			firstErr = fmt.Errorf("edgeimager: device %q manifest differs from original selection", original.Device)
		}
		if res.BytesIdentical {
			if err := verifyReferencedBlobs(pruned, sel.Manifest); err != nil && firstErr == nil {
				firstErr = fmt.Errorf("edgeimager: device %q referenced content unusable: %w", original.Device, err)
			}
		}
		results = append(results, res)
	}
	return results, firstErr
}

func verifyReferencedBlobs(catalog Catalog, manifest *ImageManifest) error {
	if _, err := catalog.GetBlob(manifest.Config.Digest); err != nil {
		return fmt.Errorf("config %s: %w", manifest.Config.Digest, err)
	}
	for _, layer := range manifest.Layers {
		if _, err := catalog.GetBlob(layer.Digest); err != nil {
			return fmt.Errorf("layer %s: %w", layer.Digest, err)
		}
	}
	return nil
}
