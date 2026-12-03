package edgeimager

import (
	"errors"
	"fmt"
	"sort"
)

// DeviceRequest binds a target device name to the variant order it supports.
type DeviceRequest struct {
	Name  string
	Order VariantOrder
}

// Options controls a pruning run.
type Options struct {
	// Devices are the target devices and their supported variant orders.
	Devices []DeviceRequest
	// AllowedAttachmentKinds lists the artifact types of attachments that may
	// be carried into the pruned store. Attachments of other kinds are
	// dropped even when their subject is retained.
	AllowedAttachmentKinds []string
}

// AttachmentRecord describes one attachment retained or rejected during
// pruning.
type AttachmentRecord struct {
	Subject      Digest
	Attachment   Digest
	ArtifactType string
	Retained     bool
	Reason       string
}

// DroppedEntry records an index entry removed while rebuilding an index.
type DroppedEntry struct {
	ParentIndex Digest
	Descriptor  Descriptor
	Reason      string
}

// Report summarizes a pruning run. All digest slices are sorted for stable
// inspection and assertions.
type Report struct {
	OldRoot Digest
	NewRoot Digest

	// Selected maps each device name to its selection digest.
	Selected map[string]Digest
	// Selections retains the full per-device selection details.
	Selections []Selection

	// Corruption collects every damaged candidate observed while selecting.
	Corruption []Corruption
	// AttachmentCorruption records damaged attachments whose subjects were
	// retained.
	AttachmentCorruption []Corruption

	RetainedManifests   []Digest
	RetainedConfigs     []Digest
	RetainedLayers      []Digest
	RetainedAttachments []Digest
	RetainedIndexes     []Digest

	// Attachments records the disposition of every attachment whose subject
	// was retained.
	Attachments []AttachmentRecord
	// Dropped records every removed index entry.
	Dropped []DroppedEntry

	// SharedLayers are layer digests referenced by more than one retained
	// manifest; each is stored exactly once.
	SharedLayers []Digest
}

type retention struct {
	manifests   map[Digest]bool
	configs     map[Digest]bool
	layers      map[Digest]bool
	attachments map[Digest]bool

	layerRefs map[Digest]int
}

func newRetention() *retention {
	return &retention{
		manifests:   make(map[Digest]bool),
		configs:     make(map[Digest]bool),
		layers:      make(map[Digest]bool),
		attachments: make(map[Digest]bool),
		layerRefs:   make(map[Digest]int),
	}
}

// Prune builds a new store containing only the content required by the
// requested devices.
//
// Selection honors per-device variant priority; damaged higher-priority
// candidates are reported through Report.Corruption. Selected manifests keep
// their exact original bytes, configs and layers. Attachments are only
// retained when (1) their subject pointer targets retained content, and (2)
// their artifact type is listed in AllowedAttachmentKinds. Indexes are
// rebuilt bottom-up, so parent descriptors receive fresh digests after child
// entries are removed.
func Prune(source Catalog, target WritableCatalog, opts Options) (*Report, error) {
	if source == nil || target == nil {
		return nil, errors.New("edgeimager: source and target stores are required")
	}
	if len(opts.Devices) == 0 {
		return nil, errors.New("edgeimager: at least one target device is required")
	}
	allowedKinds := make(map[string]bool, len(opts.AllowedAttachmentKinds))
	for _, kind := range opts.AllowedAttachmentKinds {
		if kind == "" {
			return nil, errors.New("edgeimager: allowed attachment kind must not be empty")
		}
		allowedKinds[kind] = true
	}

	report := &Report{
		OldRoot:  source.Root(),
		Selected: make(map[string]Digest),
	}
	ret := newRetention()

	// Phase 1: per-device selection in variant-priority order.
	for _, dev := range opts.Devices {
		sel, corruptions, err := Select(source, dev.Name, dev.Order)
		report.Corruption = append(report.Corruption, corruptions...)
		if err != nil {
			return nil, err
		}
		report.Selected[sel.Device] = sel.Descriptor.Digest
		report.Selections = append(report.Selections, *sel)
		ret.manifests[sel.Descriptor.Digest] = true
		ret.configs[sel.Manifest.Config.Digest] = true
		for _, layer := range sel.Manifest.Layers {
			ret.layers[layer.Digest] = true
			ret.layerRefs[layer.Digest]++
		}
	}

	// Phase 2: copy retained manifest/config/layer blobs, verifying each.
	for d := range ret.manifests {
		if err := copyBlob(source, target, d); err != nil {
			return nil, fmt.Errorf("edgeimager: retaining manifest %s: %w", d, err)
		}
	}
	for d := range ret.configs {
		if err := copyBlob(source, target, d); err != nil {
			return nil, fmt.Errorf("edgeimager: retaining config %s: %w", d, err)
		}
	}
	for d := range ret.layers {
		if err := copyBlob(source, target, d); err != nil {
			return nil, fmt.Errorf("edgeimager: retaining layer %s: %w", d, err)
		}
	}

	// Phase 3: attachments reachable only through subject pointers of
	// retained targets, filtered by allowed artifact type.
	attachmentCorruptions, err := pruneAttachments(source, target, opts, ret, report)
	if err != nil {
		return nil, err
	}
	report.AttachmentCorruption = append(report.AttachmentCorruption, attachmentCorruptions...)

	// Phase 4: rebuild index tree bottom-up with fresh digests.
	newRoot, dropped, retainedIndexes, err := rebuildIndexTree(source, target, source.Root(), ret)
	if err != nil {
		return nil, err
	}
	if err := target.SetRoot(newRoot); err != nil {
		return nil, err
	}
	report.NewRoot = newRoot
	report.Dropped = dropped

	fillReport(report, ret, retainedIndexes)
	return report, nil
}

func pruneAttachments(source Catalog, target WritableCatalog, opts Options, ret *retention, report *Report) ([]Corruption, error) {
	allowedKinds := make(map[string]bool, len(opts.AllowedAttachmentKinds))
	for _, kind := range opts.AllowedAttachmentKinds {
		allowedKinds[kind] = true
	}

	// Subject pointers only ever point *downward* at retained manifests.
	subjects := make([]Digest, 0, len(ret.manifests))
	for d := range ret.manifests {
		subjects = append(subjects, d)
	}
	sort.Slice(subjects, func(i, j int) bool { return subjects[i] < subjects[j] })

	var corruptions []Corruption
	seenAttachments := make(map[Digest]bool)
	for _, subject := range subjects {
		refs, err := source.Referrers(subject)
		if err != nil {
			return nil, fmt.Errorf("edgeimager: enumerating referrers of %s: %w", subject, err)
		}
		for _, ref := range refs {
			record := AttachmentRecord{
				Subject:      subject,
				Attachment:   ref.Digest,
				ArtifactType: ref.ArtifactType,
			}
			if seenAttachments[ref.Digest] {
				continue
			}
			seenAttachments[ref.Digest] = true

			data, getErr := source.GetBlob(ref.Digest)
			if getErr != nil {
				record.Reason = "attachment content corrupt or missing: " + getErr.Error()
				corruptions = append(corruptions, Corruption{
					Device:     "",
					Path:       []string{fmt.Sprintf("attachment[%s]", ref.Digest), "subject:" + subject.String()},
					Descriptor: ref,
					Reason:     getErr,
				})
				report.Attachments = append(report.Attachments, record)
				continue
			}
			manifest, decErr := DecodeImageManifest(data)
			if decErr != nil || manifest.Subject == nil || manifest.Subject.Digest != subject {
				record.Reason = "attachment subject pointer does not match retained target"
				report.Attachments = append(report.Attachments, record)
				continue
			}
			if !allowedKinds[ref.ArtifactType] {
				record.Reason = "artifact type not in AllowedAttachmentKinds"
				report.Attachments = append(report.Attachments, record)
				continue
			}

			// Verify every attachment constituent from the source before
			// writing anything, so a damaged config/layer never leaves an
			// orphan attachment manifest in the target store.
			configData, cfgErr := source.GetBlob(manifest.Config.Digest)
			if cfgErr != nil {
				record.Reason = "attachment config corrupt or missing: " + cfgErr.Error()
				corruptions = append(corruptions, Corruption{
					Device:     "",
					Path:       []string{fmt.Sprintf("attachment[%s]", ref.Digest), "config:" + manifest.Config.Digest.String()},
					Descriptor: manifest.Config,
					Reason:     cfgErr,
				})
				report.Attachments = append(report.Attachments, record)
				continue
			}
			layerBlobs := make([][]byte, 0, len(manifest.Layers))
			layerFailed := false
			for _, layer := range manifest.Layers {
				layerData, lerr := source.GetBlob(layer.Digest)
				if lerr != nil {
					record.Reason = "attachment layer corrupt or missing: " + lerr.Error()
					corruptions = append(corruptions, Corruption{
						Device:     "",
						Path:       []string{fmt.Sprintf("attachment[%s]", ref.Digest), "layer:" + layer.Digest.String()},
						Descriptor: layer,
						Reason:     lerr,
					})
					report.Attachments = append(report.Attachments, record)
					layerFailed = true
					break
				}
				layerBlobs = append(layerBlobs, layerData)
			}
			if layerFailed {
				continue
			}

			// All constituents verified: copy manifest, config and payload.
			if err := copyBlobData(target, ref.Digest, data); err != nil {
				return nil, err
			}
			if err := copyBlobData(target, manifest.Config.Digest, configData); err != nil {
				return nil, err
			}
			for i, layer := range manifest.Layers {
				if err := copyBlobData(target, layer.Digest, layerBlobs[i]); err != nil {
					return nil, err
				}
			}
			ret.attachments[ref.Digest] = true
			record.Retained = true
			report.Attachments = append(report.Attachments, record)
		}
	}
	return corruptions, nil
}

// rebuildIndexTree copies the index tree rooted at indexDigest, keeping only
// entries whose content is retained, and re-encodes each index so parent
// descriptors receive updated size/digest values.
func rebuildIndexTree(source Catalog, target WritableCatalog, indexDigest Digest, ret *retention) (Digest, []DroppedEntry, []Digest, error) {
	data, err := source.GetBlob(indexDigest)
	if err != nil {
		return "", nil, nil, fmt.Errorf("edgeimager: reading index %s: %w", indexDigest, err)
	}
	idx, err := DecodeIndex(data)
	if err != nil {
		return "", nil, nil, fmt.Errorf("edgeimager: decoding index %s: %w", indexDigest, err)
	}

	var dropped []DroppedEntry
	var retainedIndexes []Digest
	newEntries := make([]Descriptor, 0, len(idx.Manifests))
	seen := make(map[Digest]bool)

	for _, desc := range idx.Manifests {
		if seen[desc.Digest] {
			dropped = append(dropped, DroppedEntry{ParentIndex: indexDigest, Descriptor: desc, Reason: "duplicate descriptor"})
			continue
		}
		switch {
		case desc.Platform != nil:
			if !ret.manifests[desc.Digest] {
				dropped = append(dropped, DroppedEntry{ParentIndex: indexDigest, Descriptor: desc, Reason: "platform not selected for any device"})
				continue
			}
		case IsIndexMediaType(desc.MediaType):
			childDigest, childDropped, childIndexes, rerr := rebuildIndexTree(source, target, desc.Digest, ret)
			if rerr != nil {
				return "", nil, nil, rerr
			}
			dropped = append(dropped, childDropped...)
			retainedIndexes = append(retainedIndexes, childIndexes...)
			if childDigest == "" {
				dropped = append(dropped, DroppedEntry{ParentIndex: indexDigest, Descriptor: desc, Reason: "nested index became empty after pruning"})
				continue
			}
			childData, gerr := target.GetBlob(childDigest)
			if gerr != nil {
				return "", nil, nil, gerr
			}
			desc.Digest = childDigest
			desc.Size = int64(len(childData))
			retainedIndexes = append(retainedIndexes, childDigest)
		default:
			// Root-level attachment descriptor.
			if !ret.attachments[desc.Digest] {
				dropped = append(dropped, DroppedEntry{ParentIndex: indexDigest, Descriptor: desc, Reason: "attachment not retained"})
				continue
			}
		}
		seen[desc.Digest] = true
		newEntries = append(newEntries, desc)
	}

	// Attachments retained via subject pointers are placed in the root index.
	if indexDigest == source.Root() {
		attachmentDescs := buildAttachmentEntries(target, ret)
		for _, ad := range attachmentDescs {
			if seen[ad.Digest] {
				continue
			}
			seen[ad.Digest] = true
			newEntries = append(newEntries, ad)
		}
	}

	if len(newEntries) == 0 {
		return "", dropped, retainedIndexes, nil
	}

	newIndex := &Index{
		SchemaVersion: idx.SchemaVersion,
		MediaType:     MediaTypeImageIndex,
		Manifests:     newEntries,
		Annotations:   idx.Annotations,
	}
	if newIndex.SchemaVersion == 0 {
		newIndex.SchemaVersion = 2
	}
	encoded, err := MarshalIndex(newIndex)
	if err != nil {
		return "", nil, nil, err
	}
	newDigest, err := target.PutBlob(encoded)
	if err != nil {
		return "", nil, nil, err
	}
	return newDigest, dropped, retainedIndexes, nil
}

func buildAttachmentEntries(target Catalog, ret *retention) []Descriptor {
	digests := make([]Digest, 0, len(ret.attachments))
	for d := range ret.attachments {
		digests = append(digests, d)
	}
	sort.Slice(digests, func(i, j int) bool { return digests[i] < digests[j] })

	out := make([]Descriptor, 0, len(digests))
	for _, d := range digests {
		data, err := target.GetBlob(d)
		if err != nil {
			continue
		}
		manifest, err := DecodeImageManifest(data)
		if err != nil {
			continue
		}
		out = append(out, Descriptor{
			MediaType:    MediaTypeImageManifest,
			Digest:       d,
			Size:         int64(len(data)),
			ArtifactType: manifest.ArtifactType,
			Subject:      cloneDescriptor(manifest.Subject),
			Annotations:  cloneStringMap(manifest.Annotations),
		})
	}
	return out
}

func copyBlob(source Catalog, target WritableCatalog, d Digest) error {
	data, err := source.GetBlob(d)
	if err != nil {
		return err
	}
	return copyBlobData(target, d, data)
}

func copyBlobData(target WritableCatalog, claimed Digest, data []byte) error {
	if !claimed.Verify(data) {
		return fmt.Errorf("%w: %s", ErrDigestMismatch, claimed)
	}
	stored, err := target.PutBlob(data)
	if err != nil {
		return err
	}
	if stored != claimed {
		return fmt.Errorf("edgeimager: blob rehash mismatch: claimed %s stored %s", claimed, stored)
	}
	return nil
}

func fillReport(report *Report, ret *retention, retainedIndexes []Digest) {
	report.RetainedManifests = sortedKeys(ret.manifests)
	report.RetainedConfigs = sortedKeys(ret.configs)
	report.RetainedLayers = sortedKeys(ret.layers)
	report.RetainedAttachments = sortedKeys(ret.attachments)

	indexSet := make(map[Digest]bool)
	for _, d := range retainedIndexes {
		indexSet[d] = true
	}
	indexSet[report.NewRoot] = true
	report.RetainedIndexes = sortedKeys(indexSet)

	for d, refs := range ret.layerRefs {
		if refs > 1 {
			report.SharedLayers = append(report.SharedLayers, d)
		}
	}
	sort.Slice(report.SharedLayers, func(i, j int) bool { return report.SharedLayers[i] < report.SharedLayers[j] })
	sort.Slice(report.Corruption, func(i, j int) bool { return corruptionLess(report.Corruption[i], report.Corruption[j]) })
	sort.Slice(report.AttachmentCorruption, func(i, j int) bool {
		return corruptionLess(report.AttachmentCorruption[i], report.AttachmentCorruption[j])
	})
	sort.Slice(report.Selections, func(i, j int) bool { return report.Selections[i].Device < report.Selections[j].Device })
	sort.Slice(report.Dropped, func(i, j int) bool {
		if report.Dropped[i].ParentIndex != report.Dropped[j].ParentIndex {
			return report.Dropped[i].ParentIndex < report.Dropped[j].ParentIndex
		}
		return report.Dropped[i].Descriptor.Digest < report.Dropped[j].Descriptor.Digest
	})
}

func sortedKeys(set map[Digest]bool) []Digest {
	out := make([]Digest, 0, len(set))
	for d := range set {
		out = append(out, d)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

func corruptionLess(a, b Corruption) bool {
	if a.Device != b.Device {
		return a.Device < b.Device
	}
	return a.Descriptor.Digest < b.Descriptor.Digest
}
