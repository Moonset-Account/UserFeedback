// Package blindingaudit replays the events of a two-laboratory sample review
// and decides whether each pair of sealed opinions was written while both
// readers were still blind to the sampled identity.
//
// The package works only on synthetic, in-memory data. It does not read files,
// call the network, or attempt any interaction with a real system.
package blindingaudit

import "time"

// Input is the complete audit material for one replay.
//
// Samples maps each anonymous sample id to its true name. That table is
// secret during the review; the audit engine uses it to decide what each reader
// actually knew, and to derive the candidate true names of each sample group.
//
// Groups are the named sample groups used by discussions and by the exclusion
// rule. A group's candidate true names are taken from Samples. Group members
// must have distinct true names inside the group so that the group is a
// bijection between anonymous samples and true names.
//
// KnownSamples on Reader models a reader who already knows, before the replay
// starts, the true name behind one or more anonymous sample ids.
type Input struct {
	Samples     map[string]string `json:"samples"`
	Groups      []Group           `json:"groups,omitempty"`
	Readers     []Reader          `json:"readers"`
	Readings    []Reading         `json:"readings"`
	Unblindings []Unblinding      `json:"unblindings,omitempty"`
	Discussions []Discussion      `json:"discussions,omitempty"`
	// Comparisons selects the pairs of sealed opinions to audit. When it is
	// empty, pairs are inferred automatically: for every sample that has
	// exactly one reading from each of exactly two laboratories, the two
	// readings are paired. Readings that cannot be paired this way are
	// ignored in automatic mode.
	Comparisons []Comparison `json:"comparisons,omitempty"`
}

// Reader is a person who writes sealed opinions. Lab groups readers by
// laboratory for automatic pairing.
type Reader struct {
	ID  string `json:"id"`
	Lab string `json:"lab"`
	// KnownSamples lists anonymous sample ids whose true names this reader
	// knows before replay begins.
	KnownSamples []string `json:"known_samples,omitempty"`
}

// Group is a named set of anonymous samples between which true names form a
// one-to-one correspondence. Knowledge of all but one correspondence in a
// group determines the remaining one.
type Group struct {
	ID      string   `json:"id"`
	Samples []string `json:"samples"`
}

// Reading is one sealed opinion written by one reader at one time.
type Reading struct {
	ID        string    `json:"id"`
	ReaderID  string    `json:"reader_id"`
	SampleID  string    `json:"sample_id"`
	WrittenAt time.Time `json:"written_at"`
	Opinion   string    `json:"opinion,omitempty"`
}

// Unblinding is a deliberate disclosure. It reveals the true names of the
// selected samples (or of every sample when All is true) to the selected
// readers. An empty Readers list means every reader in the input.
//
// The disclosed samples are the union of Samples and all members of Groups.
type Unblinding struct {
	ID      string    `json:"id"`
	At      time.Time `json:"at"`
	All     bool      `json:"all,omitempty"`
	Samples []string  `json:"samples,omitempty"`
	Groups  []string  `json:"groups,omitempty"`
	Readers []string  `json:"readers,omitempty"`
}

// Discussion is a message between two readers. Knowledge is captured at
// SentAt and delivered at ReceivedAt, which must not be earlier than SentAt.
// A group carried by the discussion is transmitted only when both FromGroups
// and ToGroups explicitly mention it; groups mentioned by only one side are
// not transmitted.
type Discussion struct {
	ID           string    `json:"id"`
	FromReaderID string    `json:"from_reader_id"`
	ToReaderID   string    `json:"to_reader_id"`
	SentAt       time.Time `json:"sent_at"`
	ReceivedAt   time.Time `json:"received_at"`
	FromGroups   []string  `json:"from_groups,omitempty"`
	ToGroups     []string  `json:"to_groups,omitempty"`
}

// Comparison names the two sealed opinions whose double-blind status is
// audited. Both readings must refer to the same sample and must have been
// written by different readers. If ID is empty a stable id is generated.
type Comparison struct {
	ID             string `json:"id,omitempty"`
	LeftReadingID  string `json:"left_reading_id"`
	RightReadingID string `json:"right_reading_id"`
}

// Cause describes how a reader first learned the true name behind a sample.
type Cause string

const (
	// CausePreKnown means the reader knew the mapping before replay started.
	CausePreKnown Cause = "pre-known"
	// CauseUnblinding means a deliberate unblinding action disclosed it.
	CauseUnblinding Cause = "unblinding"
	// CauseTransmission means a discussion delivered it.
	CauseTransmission Cause = "transmission"
	// CauseExclusion means the reader deduced it from knowing all but one
	// correspondence in a sample group.
	CauseExclusion Cause = "exclusion"
)

// KnownPair is one anonymous-sample/true-name correspondence. It is used in
// the basis of an exclusion loss.
type KnownPair struct {
	SampleID string `json:"sample_id"`
	TrueName string `json:"true_name"`
}

// Loss records the first moment a reader learned the true name of a sample.
// At is the zero time for losses that exist before replay starts (pre-known
// knowledge and inferences made from it). For a transmission, SourceID is the
// discussion id and FromReaderID is the sender. For an unblinding, SourceID is
// the unblinding id. For an exclusion, GroupID names the group used and Basis
// holds the correspondences that made the inference possible.
type Loss struct {
	Order        int         `json:"order"`
	ReaderID     string      `json:"reader_id"`
	SampleID     string      `json:"sample_id"`
	TrueName     string      `json:"true_name"`
	At           time.Time   `json:"at"`
	Cause        Cause       `json:"cause"`
	SourceID     string      `json:"source_id,omitempty"`
	FromReaderID string      `json:"from_reader_id,omitempty"`
	GroupID      string      `json:"group_id,omitempty"`
	Basis        []KnownPair `json:"basis,omitempty"`
}

// ReadingState is the audited state of one sealed opinion.
type ReadingState struct {
	ReadingID string    `json:"reading_id"`
	ReaderID  string    `json:"reader_id"`
	Lab       string    `json:"lab"`
	SampleID  string    `json:"sample_id"`
	WrittenAt time.Time `json:"written_at"`
	Opinion   string    `json:"opinion,omitempty"`
	// Blind is true when the reader did not know the sample's true name at
	// WrittenAt.
	Blind bool `json:"blind"`
	// Loss is the first blinding loss for this reader/sample when Blind is
	// false.
	Loss *Loss `json:"loss,omitempty"`
}

// PairResult is the verdict for one pair of sealed opinions.
//
// DoubleBlind is true only when both readers were blind to the sample at
// their own writing time. Breaches lists the non-blind sides. FirstLoss is
// the earliest of those breaches, or nil when the pair remained double-blind.
// FirstLeak is the earliest of those breaches caused by a discussion
// transmission or by the exclusion rule; it carries the evidence the audit
// asks for and is nil when every breach was a deliberate unblinding or
// pre-existing knowledge.
type PairResult struct {
	ID          string       `json:"id"`
	SampleID    string       `json:"sample_id"`
	Left        ReadingState `json:"left"`
	Right       ReadingState `json:"right"`
	DoubleBlind bool         `json:"double_blind"`
	FirstLoss   *Loss        `json:"first_loss,omitempty"`
	FirstLeak   *Loss        `json:"first_leak,omitempty"`
	Breaches    []Loss       `json:"breaches,omitempty"`
}

// Report is the result of an audit. Pairs are returned in comparison order
// (or sample-id order for automatic pairing). Losses is the complete
// chronological trace of first acquisitions of knowledge.
//
// FirstLoss is the earliest entry in the trace, whatever its cause. FirstLeak
// is the earliest entry that was caused by a discussion transmission or by
// the exclusion rule; its SourceID, FromReaderID and Basis are the evidence
// the question asks for. Either field is nil when no loss of that kind
// occurred.
//
// AllDoubleBlind reports whether every audited pair remained double-blind.
// An audit with no pairs is vacuously double-blind.
type Report struct {
	Pairs            []PairResult `json:"pairs"`
	Losses           []Loss       `json:"losses"`
	FirstLoss        *Loss        `json:"first_loss,omitempty"`
	FirstLeak        *Loss        `json:"first_leak,omitempty"`
	DoubleBlindPairs int          `json:"double_blind_pairs"`
	BreachedPairs    int          `json:"breached_pairs"`
	AllDoubleBlind   bool         `json:"all_double_blind"`
}
