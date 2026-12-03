package consentring

import (
	"errors"
	"fmt"
	"math"
	"sync"
)

// ring is the fixed-capacity sequence-addressed storage for one
// (Instance, Channel) stream. Slot idx := seq % cap stores the sample of
// the most recent write addressing that slot. seqOf disambiguates lap after
// lap: a read whose sequence does not match the stored sequence is an
// evicted/overwritten position.
type ring struct {
	capacity int

	sample  []int16
	seqOf   []int64
	consent []ConsentVersion
	present []bool
}

func newRing(capacity int) *ring {
	return &ring{
		capacity: capacity,
		sample:   make([]int16, capacity),
		seqOf:    make([]int64, capacity),
		consent:  make([]ConsentVersion, capacity),
		present:  make([]bool, capacity),
	}
}

// write stores every sample of a block at its absolute sequences. A write
// past the capacity wraps around and overwrites the older slot content.
func (r *ring) write(startSeq int64, samples []int16, version ConsentVersion) {
	for i, s := range samples {
		seq := startSeq + int64(i)
		idx := int(seq % int64(r.capacity))
		r.sample[idx] = s
		r.seqOf[idx] = seq
		r.consent[idx] = version
		r.present[idx] = true
	}
}

// at returns the sample and its capture consent version for seq. The boolean
// is false when the slot is empty or currently holds a different sequence
// (ring overwrite / eviction / never written).
func (r *ring) at(seq int64) (int16, ConsentVersion, bool) {
	idx := int(seq % int64(r.capacity))
	if !r.present[idx] || r.seqOf[idx] != seq {
		return 0, "", false
	}
	return r.sample[idx], r.consent[idx], true
}

// Cache is the sequence-numbered ring cache component. It keeps one ring per
// (Instance, Channel) pair, so device restarts that renumber sequences from
// zero are isolated by InstanceID.
//
// A Cache is safe for concurrent Write/Save/SaveChannels/DropInstance use.
type Cache struct {
	capacity int
	guard    *ConsentGuard

	mu      sync.RWMutex
	streams map[InstanceID]map[ChannelID]*ring
}

// NewCache creates a cache whose per-channel ring holds capacity samples
// (capacity must be positive). All save-time authorization is evaluated
// through guard, which must be non-nil.
func NewCache(capacity int, guard *ConsentGuard) (*Cache, error) {
	if capacity <= 0 {
		return nil, fmt.Errorf("consentring: ring capacity must be positive, got %d", capacity)
	}
	if guard == nil {
		return nil, errors.New("consentring: consent guard must not be nil")
	}
	return &Cache{
		capacity: capacity,
		guard:    guard,
		streams:  make(map[InstanceID]map[ChannelID]*ring),
	}, nil
}

// Capacity returns the configured per-channel ring capacity in samples.
func (c *Cache) Capacity() int {
	return c.capacity
}

// Write appends (in sequence coordinates) one input block to the block's
// (Instance, Channel) ring. The samples are copied before storage.
func (c *Cache) Write(b Block) error {
	if err := validateBlock(b); err != nil {
		return err
	}
	samples := make([]int16, len(b.Samples))
	copy(samples, b.Samples)

	c.mu.Lock()
	defer c.mu.Unlock()

	channels, ok := c.streams[b.Instance]
	if !ok {
		channels = make(map[ChannelID]*ring)
		c.streams[b.Instance] = channels
	}
	r, ok := channels[b.Channel]
	if !ok {
		r = newRing(c.capacity)
		channels[b.Channel] = r
	}
	r.write(b.StartSeq, samples, b.Consent)
	return nil
}

// Save evaluates one sequence interval of one channel and returns a Clip of
// exactly req.Length samples. Every rejected or unavailable position is zero
// silence and is covered by a Marker explaining the classification.
func (c *Cache) Save(req SaveRequest) (*Clip, error) {
	if err := validateSaveRequest(req); err != nil {
		return nil, err
	}

	out := make([]int16, req.Length)
	cells := make([]markerCell, req.Length)

	c.mu.RLock()
	channels, instanceExists := c.streams[req.Instance]
	var r *ring
	channelExists := false
	if instanceExists {
		r, channelExists = channels[req.Channel]
	}

	for i := 0; i < req.Length; i++ {
		seq := req.StartSeq + int64(i)
		cell := markerCell{reason: ReasonAllowed}

		switch {
		case !instanceExists:
			cell.reason = ReasonUnknownInstance
		case !channelExists:
			cell.reason = ReasonUnknownChannel
		default:
			sample, version, ok := r.at(seq)
			if !ok {
				// Never written, or evicted by a later wrap overwrite. The
				// requested time span is still preserved as silence.
				cell.reason = ReasonUnavailable
				break
			}

			// Gate 1: authorization recorded at sample capture time.
			if !c.guard.CaptureAllowed(version, req.Purpose) {
				cell.reason = ReasonCaptureConsent
				cell.detail = string(version)
				break
			}

			target := Target{
				Instance: req.Instance,
				Channel:  req.Channel,
				Seq:      seq,
				Purpose:  req.Purpose,
			}

			// Gate 2a: scoped revocation still effective at save time.
			if rule, matched := c.guard.MatchingRevocation(target); matched {
				cell.reason = ReasonRevoked
				cell.detail = rule.ID
				break
			}

			// Gate 2b: the purpose itself must still be valid.
			if !c.guard.PurposeActive(req.Purpose) {
				cell.reason = ReasonPurposeInactive
				break
			}

			out[i] = sample
		}

		cells[i] = cell
	}
	c.mu.RUnlock()

	return &Clip{
		Request: req,
		Samples: out,
		Markers: buildMarkers(cells),
	}, nil
}

// SaveChannels saves the same interval/purpose for several channels of one
// instance. Tracks are returned in request order; each track clip has
// exactly req.Length samples and its own partition markers.
func (c *Cache) SaveChannels(req MultiSaveRequest) (*MultiClip, error) {
	if req.Instance == "" {
		return nil, errors.New("consentring: MultiSaveRequest.Instance is required")
	}
	if req.Purpose == "" {
		return nil, errors.New("consentring: MultiSaveRequest.Purpose is required")
	}
	if req.StartSeq < 0 {
		return nil, fmt.Errorf("consentring: MultiSaveRequest.StartSeq must be >= 0, got %d", req.StartSeq)
	}
	if req.Length <= 0 {
		return nil, fmt.Errorf("consentring: MultiSaveRequest.Length must be > 0, got %d", req.Length)
	}
	if len(req.Channels) == 0 {
		return nil, errors.New("consentring: MultiSaveRequest.Channels must list at least one channel")
	}
	seen := make(map[ChannelID]struct{}, len(req.Channels))
	for _, ch := range req.Channels {
		if ch == "" {
			return nil, errors.New("consentring: MultiSaveRequest.Channels contains an empty channel")
		}
		if _, dup := seen[ch]; dup {
			return nil, fmt.Errorf("consentring: duplicate channel %q in MultiSaveRequest.Channels", ch)
		}
		seen[ch] = struct{}{}
	}

	multi := &MultiClip{Request: req, Tracks: make([]Track, 0, len(req.Channels))}
	for _, ch := range req.Channels {
		clip, err := c.Save(SaveRequest{
			Instance: req.Instance,
			Channel:  ch,
			StartSeq: req.StartSeq,
			Length:   req.Length,
			Purpose:  req.Purpose,
		})
		if err != nil {
			return nil, err
		}
		multi.Tracks = append(multi.Tracks, Track{Channel: ch, Clip: clip})
	}
	return multi, nil
}

// DropInstance removes every ring belonging to an instance, for example when
// a restart has definitively discarded the previous boot epoch. It is optional:
// Save routes strictly by the Instance in the request and can never read
// another instance's rings even without dropping.
func (c *Cache) DropInstance(id InstanceID) {
	c.mu.Lock()
	defer c.mu.Unlock()
	delete(c.streams, id)
}

// InstanceExists reports whether the cache currently holds any ring for id.
func (c *Cache) InstanceExists(id InstanceID) bool {
	c.mu.RLock()
	defer c.mu.RUnlock()
	_, ok := c.streams[id]
	return ok
}

func validateBlock(b Block) error {
	if b.Instance == "" {
		return errors.New("consentring: Block.Instance is required (sequence numbers restart per device instance)")
	}
	if b.Channel == "" {
		return errors.New("consentring: Block.Channel is required")
	}
	if b.Consent == "" {
		return errors.New("consentring: Block.Consent version is required")
	}
	if b.StartSeq < 0 {
		return fmt.Errorf("consentring: Block.StartSeq must be >= 0, got %d", b.StartSeq)
	}
	if len(b.Samples) == 0 {
		return errors.New("consentring: Block.Samples must not be empty")
	}
	if int64(len(b.Samples)) > math.MaxInt64-b.StartSeq {
		return errors.New("consentring: Block sequence span overflows int64")
	}
	return nil
}

func validateSaveRequest(req SaveRequest) error {
	if req.Instance == "" {
		return errors.New("consentring: SaveRequest.Instance is required (sequence numbers restart per device instance)")
	}
	if req.Channel == "" {
		return errors.New("consentring: SaveRequest.Channel is required")
	}
	if req.Purpose == "" {
		return errors.New("consentring: SaveRequest.Purpose is required")
	}
	if req.StartSeq < 0 {
		return fmt.Errorf("consentring: SaveRequest.StartSeq must be >= 0, got %d", req.StartSeq)
	}
	if req.Length <= 0 {
		return fmt.Errorf("consentring: SaveRequest.Length must be > 0, got %d", req.Length)
	}
	if int64(req.Length) > math.MaxInt64-req.StartSeq {
		return errors.New("consentring: SaveRequest sequence span overflows int64")
	}
	return nil
}
