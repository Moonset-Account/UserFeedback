// Package consentring implements a sequence-numbered ring buffer for
// pre-recorded audio blocks together with per-sample consent authorization.
//
// A collector keeps writing Block values into a ring cache while the user has
// not pressed save. Each block records its instance (device boot epoch),
// channel, starting sample sequence number, PCM samples and the consent
// version that was in effect at capture time.
//
// A Save request addresses a half-open sequence interval on one
// (Instance, Channel) stream. Every output position is evaluated against two
// independent gates:
//
//  1. capture-time authorization: the consent version recorded on the block
//     that supplied the sample must grant the requested purpose;
//  2. save-time validity: the purpose must still be active and no scoped
//     Revocation (by instance, channel and/or sequence interval) may match
//     the position.
//
// Positions that are missing because of a ring wrap/overwrite, or that fail
// either authorization gate, are replaced by zero samples (fixed-length
// silence). Clip.Samples always has exactly SaveRequest.Length entries and
// Clip.Markers partitions the output into contiguous reason segments.
//
// Sequence numbers restart at zero for every device instance. Save requests
// must name their Instance; rings of different instances are stored and
// routed separately, so a new instance can never read the old instance's
// cache.
package consentring

// InstanceID identifies one device boot / numbering epoch. Sequence numbers
// restart at zero when a new instance starts.
type InstanceID string

// ChannelID identifies one audio channel within an instance.
type ChannelID string

// Purpose is the intended use of a saved clip, for example "share".
type Purpose string

// ConsentVersion identifies the consent policy version in effect when a
// block was captured. The version is carried per block and resolved per
// sample at save time.
type ConsentVersion string

// Reason explains why an output position keeps its original sample or why it
// was replaced by silence.
type Reason string

const (
	// ReasonAllowed means the captured sample passed both authorization gates
	// and is present in Clip.Samples.
	ReasonAllowed Reason = "allowed"

	// ReasonUnavailable means no live sample exists at the sequence: it was
	// never written or was evicted by ring-buffer overwrite after a wrap.
	ReasonUnavailable Reason = "unavailable"

	// ReasonUnknownInstance means the request named an instance that has no
	// cached blocks at all.
	ReasonUnknownInstance Reason = "unknown-instance"

	// ReasonUnknownChannel means the instance exists but has no ring for the
	// requested channel.
	ReasonUnknownChannel Reason = "unknown-channel"

	// ReasonCaptureConsent means the block's recorded consent version did not
	// grant the requested purpose at capture time (or the version is unknown).
	ReasonCaptureConsent Reason = "capture-consent-denied"

	// ReasonRevoked means a recorded Revocation rule matches the position's
	// instance/channel/sequence/purpose scope.
	ReasonRevoked Reason = "revoked"

	// ReasonPurposeInactive means the requested purpose is no longer active
	// under the current save-time consent state.
	ReasonPurposeInactive Reason = "purpose-inactive"
)

// SeqRange is a half-open sequence interval [Start, End).
type SeqRange struct {
	Start int64
	End   int64
}

// Contains reports whether seq lies in [Start, End).
func (r SeqRange) Contains(seq int64) bool {
	return r.Start <= seq && seq < r.End
}

// Valid reports whether the range has a non-empty, non-negative span.
func (r SeqRange) Valid() bool {
	return r.Start >= 0 && r.End > r.Start
}

// Block is one contiguous input block written by the collector. Samples[0]
// belongs to sequence StartSeq; sequence coordinates are per
// (Instance, Channel) and restart at zero for a new instance.
type Block struct {
	// Instance is the device boot/numbering epoch of the block.
	Instance InstanceID

	// Channel is the audio channel the samples belong to.
	Channel ChannelID

	// StartSeq is the sequence number of Samples[0].
	StartSeq int64

	// Samples are signed 16-bit PCM samples in capture order. The cache keeps
	// a private copy; mutating the caller's slice after Write has no effect.
	Samples []int16

	// Consent is the consent policy version in effect when the block was
	// captured. It is evaluated against the requested purpose at save time.
	Consent ConsentVersion
}

// SaveRequest selects one sequence interval of one channel of one instance
// and the purpose the clip is intended for.
type SaveRequest struct {
	Instance InstanceID
	Channel  ChannelID

	// StartSeq is the sequence number of the first output sample.
	StartSeq int64

	// Length is the exact number of output samples (the requested time
	// length in samples). It must be positive.
	Length int

	// Purpose is the use for which the clip is saved.
	Purpose Purpose
}

// MultiSaveRequest saves the same sequence interval and purpose for several
// channels of one instance. Every resulting Track keeps exactly Length
// samples.
type MultiSaveRequest struct {
	Instance InstanceID
	Purpose  Purpose
	StartSeq int64
	Length   int
	Channels []ChannelID
}

// Target identifies a single sample position for save-time authorization.
type Target struct {
	Instance InstanceID
	Channel  ChannelID
	Seq      int64
	Purpose  Purpose
}

// Revocation withdraws authorization for the samples matching its scope.
// Empty scope fields mean "any":
//
//   - Channel set, Range nil: withdraws the whole channel (all sequences);
//   - Range set, Channel empty: withdraws that sequence interval on every
//     channel;
//   - Instance empty: the rule applies across all instances;
//   - Purpose empty: the rule applies to every purpose.
//
// At least Channel or Range should be used to express a scoped withdrawal;
// a rule matching every field is a global withdrawal of Purpose (or of all
// purposes when Purpose is also empty).
type Revocation struct {
	// ID is an optional caller identifier echoed in Marker.Detail. When empty
	// the guard assigns a stable generated id.
	ID string

	// Instance limits the rule to one boot epoch.
	Instance InstanceID

	// Channel limits the rule to one channel.
	Channel ChannelID

	// Range limits the rule to a half-open sequence interval; nil means all
	// sequence numbers.
	Range *SeqRange

	// Purpose limits the rule to one use; empty means all purposes.
	Purpose Purpose
}

// matches reports whether the revocation applies to target.
func (r Revocation) matches(t Target) bool {
	if r.Instance != "" && r.Instance != t.Instance {
		return false
	}
	if r.Channel != "" && r.Channel != t.Channel {
		return false
	}
	if r.Range != nil && !r.Range.Contains(t.Seq) {
		return false
	}
	if r.Purpose != "" && r.Purpose != t.Purpose {
		return false
	}
	return true
}

// Marker is a contiguous run of output positions sharing one (Reason,
// Detail) classification. Offset and Length are sample coordinates relative
// to Clip.Samples. Markers of a Clip are ordered and partition the full
// output exactly.
type Marker struct {
	// Offset is the first output sample offset of the segment (0-based).
	Offset int

	// Length is the number of samples in the segment.
	Length int

	// Reason classifies the segment. ReasonAllowed segments carry real
	// samples; every other segment is silence.
	Reason Reason

	// Detail carries context such as the recorded consent version
	// (ReasonCaptureConsent) or the matching revocation id
	// (ReasonRevoked). It is empty otherwise.
	Detail string
}

// Clip is the immutable-in-shape result of a save request.
type Clip struct {
	// Request is the request that produced the clip.
	Request SaveRequest

	// Samples has exactly Request.Length entries. Authorized positions hold
	// the captured PCM sample; rejected/missing positions are zero silence.
	Samples []int16

	// Markers partition Samples into contiguous classification segments.
	Markers []Marker
}

// MarkerAt returns the marker covering output offset i. The boolean is false
// only for an out-of-range offset.
func (c *Clip) MarkerAt(offset int) (Marker, bool) {
	if c == nil || offset < 0 || offset >= len(c.Samples) {
		return Marker{}, false
	}
	for _, m := range c.Markers {
		if offset >= m.Offset && offset < m.Offset+m.Length {
			return m, true
		}
	}
	return Marker{}, false
}

// ReasonAt returns the classification of output offset i. For a well-formed
// Clip produced by Cache.Save this never returns ReasonUnavailable as a
// fallback for a valid offset.
func (c *Clip) ReasonAt(offset int) Reason {
	if m, ok := c.MarkerAt(offset); ok {
		return m.Reason
	}
	return ReasonUnavailable
}

// DeniedMarkers returns all markers whose Reason is not ReasonAllowed, in
// output order.
func (c *Clip) DeniedMarkers() []Marker {
	if c == nil {
		return nil
	}
	out := make([]Marker, 0, len(c.Markers))
	for _, m := range c.Markers {
		if m.Reason != ReasonAllowed {
			out = append(out, m)
		}
	}
	return out
}

// Track is one channel's clip inside a MultiClip.
type Track struct {
	Channel ChannelID
	Clip    *Clip
}

// MultiClip is the result of SaveChannels: one Track per requested channel
// in request order.
type MultiClip struct {
	Request MultiSaveRequest
	Tracks  []Track
}
