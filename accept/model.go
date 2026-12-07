package accept

// Identifier types are plain strings so callers can use readable synthetic IDs.
type (
	OperatorID  string
	MemberID    string
	Domain      string
	PolicyID    string
	CollusionID string
	ClaimID     string
)

// Member is one signer controlled by exactly one Operator.
//
// Domains is the set of signing domains (签认域) in which this member's
// sign-off counts. Weight is the member's default weighted-threshold vote;
// Policy.Weights may override it per policy. Weights are non-negative; a
// zero-weight member contributes no threshold weight but still participates in
// operator-level intersection reasoning.
type Member struct {
	ID       MemberID   `json:"id"`
	Operator OperatorID `json:"operator"`
	Domains  []Domain   `json:"domains"`
	Weight   int        `json:"weight"`
}

// NewMember is a convenience constructor for synthetic fixtures.
func NewMember(id string, operator string, weight int, domains ...string) Member {
	ds := make([]Domain, len(domains))
	for i, d := range domains {
		ds[i] = Domain(d)
	}
	return Member{ID: MemberID(id), Operator: OperatorID(operator), Domains: ds, Weight: weight}
}

// CollusionGroup is an operator combination that the acceptance threat model
// permits to become fully untrustworthy in one scenario ("整组失信").
type CollusionGroup struct {
	ID        CollusionID  `json:"id"`
	Operators []OperatorID `json:"operators"`
}

// NewCollusionGroup is a convenience constructor.
func NewCollusionGroup(id string, operators ...string) CollusionGroup {
	ops := make([]OperatorID, len(operators))
	for i, o := range operators {
		ops[i] = OperatorID(o)
	}
	return CollusionGroup{ID: CollusionID(id), Operators: ops}
}

// Policy is one weighted threshold in force.
//
// A Request's Policies are parallel-effective: a signature group is legal only
// when it meets Threshold under every policy. Weights, when non-nil, override
// Member.Weight for the listed member IDs; members absent from the map fall
// back to Member.Weight.
type Policy struct {
	ID        PolicyID         `json:"id"`
	Version   string           `json:"version,omitempty"`
	Threshold int              `json:"threshold"`
	Weights   map[MemberID]int `json:"weights,omitempty"`
	Note      string           `json:"note,omitempty"`
}

// NewPolicy builds a unit-weight threshold policy over the given member IDs
// (all weights are 1). For weighted policies construct Policy directly.
func NewPolicy(id, version string, threshold int) Policy {
	return Policy{ID: PolicyID(id), Version: version, Threshold: threshold}
}

// Claim is one mutually exclusive identity declaration in a round.
// Domain selects which members' signing domains make a signature count.
type Claim struct {
	ID     ClaimID `json:"id"`
	Domain Domain  `json:"domain"`
	Label  string  `json:"label,omitempty"`
}

// NewClaim is a convenience constructor.
func NewClaim(id, domain, label string) Claim {
	return Claim{ID: ClaimID(id), Domain: Domain(domain), Label: label}
}

// Request is the complete input to Analyze.
type Request struct {
	// Round labels the signing round. The one-sheet-one-claim rule applies
	// within a round; the library reasons about one round per Request.
	Round string `json:"round,omitempty"`

	Members    []Member         `json:"members"`
	Policies   []Policy         `json:"policies"`
	Collusions []CollusionGroup `json:"collusions"`

	ClaimA Claim `json:"claimA"`
	ClaimB Claim `json:"claimB"`

	// MaxMembers optionally overrides the engine's exhaustive-enumeration
	// cap. Zero means the engine default (DefaultMaxMembers). The hard cap
	// is HardMaxMembers because subsets are represented with uint64 masks.
	MaxMembers int `json:"maxMembers,omitempty"`
}

// Status is the top-level acceptance verdict.
type Status string

const (
	// StatusConflictPossible means at least one pair of legal minimal groups
	// can realize the two mutually exclusive claims without crossing a
	// necessarily-honest operator in the operator intersection.
	StatusConflictPossible Status = "conflict-possible"

	// StatusSafe means every pair of legal groups has an operator intersection
	// containing at least one necessarily-independent-honest operator.
	StatusSafe Status = "safe"

	// StatusNoLegalSet means at least one claim cannot assemble any legal
	// signature group under its domain and the parallel thresholds, so the
	// double-issuance question is not instantiable for that claim.
	StatusNoLegalSet Status = "no-legal-signature-set"
)

// WitnessKind classifies why a conflict witness is realizable.
type WitnessKind string

const (
	// WitnessOverlapCollusion: the two groups overlap at operators that are
	// all contained in one permitted whole-betrayal combination.
	WitnessOverlapCollusion WitnessKind = "overlap-collusion"

	// WitnessDisjoint: the two groups use disjoint operator sets; no party
	// needs to sign both claims, so separate honest signers already realize
	// the conflict.
	WitnessDisjoint WitnessKind = "disjoint-operator-groups"

	// WitnessSplitCollusion: the intersection contains no necessarily-honest
	// operator, but no single supplied collusion group covers the whole
	// intersection (the overlapping operators are authorized by different
	// combinations).
	WitnessSplitCollusion WitnessKind = "split-collusion"
)

// PolicyWeight is the resolved weight sum of one signature set under one
// policy.
type PolicyWeight struct {
	PolicyID  PolicyID `json:"policyId"`
	Version   string   `json:"version,omitempty"`
	Threshold int      `json:"threshold"`
	WeightSum int      `json:"weightSum"`
	Satisfied bool     `json:"satisfied"`
}

// SignatureSet is a concrete set of sign-off members forming a legal (or
// candidate) group for one claim. Member IDs are sorted and unique.
type SignatureSet struct {
	Members     []MemberID     `json:"members"`
	Key         string         `json:"key"`
	OperatorIDs []OperatorID   `json:"operatorIds"`
	PolicySums  []PolicyWeight `json:"policySums"`

	memberMask   uint64
	operatorMask uint64
}

// ConflictWitness is the constructive evidence that two mutually exclusive
// claims can each obtain a legal group in the same round.
type ConflictWitness struct {
	Kind                            WitnessKind  `json:"kind"`
	ClaimA                          Claim        `json:"claimA"`
	ClaimB                          Claim        `json:"claimB"`
	SignatureA                      SignatureSet `json:"signatureA"`
	SignatureB                      SignatureSet `json:"signatureB"`
	IntersectionOperators           []OperatorID `json:"intersectionOperators"`
	NecessarilyHonestInIntersection []OperatorID `json:"necessarilyHonestInIntersection"`

	// BetrayalGroup is a supplied collusion combination covering the whole
	// operator intersection when one exists. It is nil for disjoint groups
	// and for split-collusion witnesses without a single cover.
	BetrayalGroup *CollusionGroup `json:"betrayalGroup,omitempty"`
	// CoveringGroupIDs lists every supplied group that covers the intersection.
	CoveringGroupIDs []CollusionID `json:"coveringGroupIds,omitempty"`
}

// Sensitivity explains what happens if the weakest honest guarantee is itself
// added to the permitted betrayal combinations.
type Sensitivity struct {
	AddedGroup      CollusionGroup `json:"addedGroup"`
	ReopensConflict bool           `json:"reopensConflict"`
	ResultStatus    Status         `json:"resultStatus"`
	ResultMessage   string         `json:"resultMessage,omitempty"`
}

// Guarantee is the weakest intersection guarantee found when the policy is
// safe: G = I ∩ H for the pair of minimal groups minimizing |G|, where I is
// the operator intersection and H the set of necessarily-honest operators
// (operators absent from every supplied collusion group).
type Guarantee struct {
	Operators             []OperatorID `json:"operators"`
	Count                 int          `json:"count"`
	IntersectionOperators []OperatorID `json:"intersectionOperators"`
	ExampleA              SignatureSet `json:"exampleA"`
	ExampleB              SignatureSet `json:"exampleB"`
	Sensitivity           *Sensitivity `json:"sensitivity,omitempty"`
}

// CollusionCheck reports whether one supplied whole-betrayal combination is
// sufficient to realize a conflict through a non-empty operator overlap.
type CollusionCheck struct {
	Group    CollusionGroup   `json:"group"`
	Conflict bool             `json:"conflict"`
	Witness  *ConflictWitness `json:"witness,omitempty"`
}

// Stats holds deterministic scale/count diagnostics.
type Stats struct {
	Members          int `json:"members"`
	Operators        int `json:"operators"`
	Policies         int `json:"policies"`
	CollusionGroups  int `json:"collusionGroups"`
	EligibleMembersA int `json:"eligibleMembersA"`
	EligibleMembersB int `json:"eligibleMembersB"`
	MinimalSetsA     int `json:"minimalSetsA"`
	MinimalSetsB     int `json:"minimalSetsB"`
	LegalSetsA       int `json:"legalSetsA"`
	LegalSetsB       int `json:"legalSetsB"`
	PairsEvaluated   int `json:"pairsEvaluated"`
}

// Report is the result of Analyze.
type Report struct {
	Round  string `json:"round,omitempty"`
	Status Status `json:"status"`
	// Decision is a short Chinese acceptance conclusion.
	Decision string `json:"decision"`

	ClaimA Claim `json:"claimA"`
	ClaimB Claim `json:"claimB"`

	// NecessarilyHonest is H: operators not contained in any supplied
	// collusion combination.
	NecessarilyHonest []OperatorID `json:"necessarilyHonest"`

	Stats Stats `json:"stats"`

	// MinimalSetsA/B are the inclusion-minimal legal groups per claim,
	// sorted by Key. These are the witnesses used by the exhaustive check.
	MinimalSetsA []SignatureSet `json:"minimalSetsA"`
	MinimalSetsB []SignatureSet `json:"minimalSetsB"`

	// Conflict is the best deterministic conflict witness when Status is
	// StatusConflictPossible (also AllConflicts[0]).
	Conflict *ConflictWitness `json:"conflict,omitempty"`

	// AllConflicts is every minimal-pair witness satisfying the
	// no-necessarily-honest-intersection rule, sorted by the deterministic
	// witness ranking. The library targets small member sets, so enumerating
	// all witnesses is intentional and supports manual acceptance review.
	AllConflicts []ConflictWitness `json:"allConflicts,omitempty"`

	// Weakest is the weakest intersection guarantee when Status is StatusSafe.
	Weakest *Guarantee `json:"weakest,omitempty"`

	// CollusionChecks gives the per-betrayal-combination witnesses.
	CollusionChecks []CollusionCheck `json:"collusionChecks"`

	Warnings []string `json:"warnings,omitempty"`
}

// PolicyResult is the evaluation of one policy for a concrete signature set.
type PolicyResult struct {
	PolicyID      PolicyID         `json:"policyId"`
	Version       string           `json:"version,omitempty"`
	Threshold     int              `json:"threshold"`
	WeightSum     int              `json:"weightSum"`
	Satisfied     bool             `json:"satisfied"`
	SignerWeights map[MemberID]int `json:"signerWeights,omitempty"`
}

// Verification is the public acceptance result for one concrete signature
// set against a policy set and claim.
type Verification struct {
	Claim            Claim          `json:"claim"`
	Signers          []MemberID     `json:"signers"`
	DomainOK         bool           `json:"domainOk"`
	DomainViolations []MemberID     `json:"domainViolations,omitempty"`
	PolicyResults    []PolicyResult `json:"policyResults"`
	Legal            bool           `json:"legal"`
	Reasons          []string       `json:"reasons,omitempty"`
}

// RotationRequest is the input to CrossCheckRotation. OldPolicies and
// NewPolicies are the two generations active across the rotation; the same
// members, domains, collusion model and claim pair apply to both.
type RotationRequest struct {
	Round       string           `json:"round,omitempty"`
	Members     []Member         `json:"members"`
	Collusions  []CollusionGroup `json:"collusions"`
	ClaimA      Claim            `json:"claimA"`
	ClaimB      Claim            `json:"claimB"`
	OldPolicies []Policy         `json:"oldPolicies"`
	NewPolicies []Policy         `json:"newPolicies"`
	MaxMembers  int              `json:"maxMembers,omitempty"`
}

// PortabilityItem records whether a conflict witness from one policy
// generation remains a legal signature pair under the other generation.
type PortabilityItem struct {
	Source          string   `json:"source"` // "old" or "new"
	SignatureAKey   string   `json:"signatureAKey"`
	SignatureBKey   string   `json:"signatureBKey"`
	LegalUnderOther bool     `json:"legalUnderOther"`
	Reasons         []string `json:"reasons,omitempty"`
}

// GuaranteeComparison compares the weakest honest-intersection guarantees of
// the two generations.
type GuaranteeComparison struct {
	OldOperators []OperatorID `json:"oldOperators"`
	NewOperators []OperatorID `json:"newOperators"`
	Equal        bool         `json:"equal"`
	OldAvailable bool         `json:"oldAvailable"`
	NewAvailable bool         `json:"newAvailable"`
}

// RotationReport is the cross-check result during a policy rotation.
type RotationReport struct {
	Round string `json:"round,omitempty"`

	Old      *Report `json:"old"`
	New      *Report `json:"new"`
	Combined *Report `json:"combined"`

	// StatusConsistent reports whether Old and New have the same top-level
	// Status.
	StatusConsistent bool `json:"statusConsistent"`
	// ConflictVerdictConsistent reports whether both generations agree on
	// conflict-possible vs not.
	ConflictVerdictConsistent bool `json:"conflictVerdictConsistent"`

	GuaranteeComparison GuaranteeComparison `json:"guaranteeComparison"`
	Portability         []PortabilityItem   `json:"portability"`
	Findings            []string            `json:"findings"`
}
