package auditexport

import (
	"fmt"
	"time"
)

// Rule is a named catalog of field-path patterns. Patterns are matched against
// ORIGINAL source paths (never against renumbered public paths). A receipt
// grants one or more rules for one case and one validity window.
type Rule struct {
	// ID uniquely identifies the rule within a policy/exporter.
	ID string
	// Patterns are path syntax strings as documented by ParsePath.
	Patterns []string
}

// Receipt is a ranged unsealing receipt bound to exactly one case.
//
// A receipt grants the union of its RuleIDs' patterns plus its inline Paths,
// but only for event occurrence times inside [ValidFrom, ValidTo]. A zero
// ValidFrom means "no lower bound"; a zero ValidTo means "no upper bound".
// Both bounds are inclusive.
type Receipt struct {
	ID        string
	CaseID    string
	RuleIDs   []string
	Paths     []string
	ValidFrom time.Time
	ValidTo   time.Time
}

// Revocation is a revocation receipt that cancels one previously issued
// Receipt. It must name the same CaseID as the target receipt; otherwise the
// policy construction fails with ErrCaseMismatch.
type Revocation struct {
	// ID is the unique id of this revocation receipt.
	ID string
	// CaseID must equal the CaseID of the revoked receipt.
	CaseID string
	// ReceiptID is the receipt being revoked.
	ReceiptID string
	// RevokedAt is recorded for provenance; revocation takes effect for all
	// subsequent re-exports.
	RevokedAt time.Time
}

// Grant is one compiled authorization decision candidate: a single path
// pattern made active by a non-revoked, case-matching, in-window receipt.
type Grant struct {
	ReceiptID   string
	CaseID      string
	RuleID      string // empty when the pattern came from Receipt.Paths
	PatternText string
	Pattern     Path
}

type ruleDef struct {
	rule  Rule
	paths []Path
}

type receiptDef struct {
	receipt Receipt
	paths   []Path
}

// Policy is an immutable compiled authorization state: rules, receipts and
// revocations. Build one with NewPolicy and reuse it across events of the same
// export run.
type Policy struct {
	rules       []ruleDef
	ruleByID    map[string]ruleDef
	receipts    []receiptDef
	receiptByID map[string]receiptDef
	revoked     map[string]Revocation
}

// NewPolicy validates and compiles rules, receipts and revocations. All
// configuration errors are returned before any export runs, so a malformed
// policy never silently over- or under-authorizes.
func NewPolicy(rules []Rule, receipts []Receipt, revocations []Revocation) (*Policy, error) {
	p := &Policy{
		ruleByID:    make(map[string]ruleDef, len(rules)),
		receiptByID: make(map[string]receiptDef, len(receipts)),
		revoked:     make(map[string]Revocation, len(revocations)),
	}

	for _, r := range rules {
		if err := ValidateRule(r); err != nil {
			return nil, err
		}
		if _, exists := p.ruleByID[r.ID]; exists {
			return nil, fmt.Errorf("%w: %q", ErrDuplicateRule, r.ID)
		}
		def := ruleDef{rule: r}
		for _, pat := range r.Patterns {
			parsed, err := ParsePath(pat)
			if err != nil {
				return nil, fmt.Errorf("rule %q: %w", r.ID, err)
			}
			def.paths = append(def.paths, parsed)
		}
		p.rules = append(p.rules, def)
		p.ruleByID[r.ID] = def
	}

	for _, rc := range receipts {
		inline, err := prepareReceipt(rc)
		if err != nil {
			return nil, err
		}
		if _, exists := p.receiptByID[rc.ID]; exists {
			return nil, fmt.Errorf("%w: %q", ErrDuplicateReceipt, rc.ID)
		}
		for _, rid := range rc.RuleIDs {
			if _, ok := p.ruleByID[rid]; !ok {
				return nil, fmt.Errorf("%w: receipt %q references rule %q", ErrUnknownRule, rc.ID, rid)
			}
		}
		def := receiptDef{receipt: rc, paths: inline}
		p.receipts = append(p.receipts, def)
		p.receiptByID[rc.ID] = def
	}

	revocationIDs := make(map[string]struct{}, len(revocations))
	for _, rv := range revocations {
		if rv.ID == "" {
			return nil, fmt.Errorf("%w: revocation id is empty", ErrInvalidRevocation)
		}
		if _, dup := revocationIDs[rv.ID]; dup {
			return nil, fmt.Errorf("%w: %q", ErrDuplicateRevocation, rv.ID)
		}
		revocationIDs[rv.ID] = struct{}{}
		if rv.CaseID == "" || rv.ReceiptID == "" {
			return nil, fmt.Errorf("%w: revocation %q must set CaseID and ReceiptID", ErrInvalidRevocation, rv.ID)
		}
		target, ok := p.receiptByID[rv.ReceiptID]
		if !ok {
			return nil, fmt.Errorf("%w: revocation %q targets %q", ErrUnknownReceipt, rv.ID, rv.ReceiptID)
		}
		if target.receipt.CaseID != rv.CaseID {
			return nil, fmt.Errorf("%w: revocation %q names case %q but receipt %q belongs to case %q",
				ErrCaseMismatch, rv.ID, rv.CaseID, rv.ReceiptID, target.receipt.CaseID)
		}
		// The latest revocation for a receipt wins; any revocation cancels it.
		p.revoked[rv.ReceiptID] = rv
	}

	return p, nil
}

// ValidateRule checks a rule's shape and parses all of its patterns.
func ValidateRule(r Rule) error {
	if r.ID == "" {
		return fmt.Errorf("%w: rule id is empty", ErrInvalidRule)
	}
	if len(r.Patterns) == 0 {
		return fmt.Errorf("%w: rule %q has no patterns", ErrInvalidRule, r.ID)
	}
	for _, pat := range r.Patterns {
		if _, err := ParsePath(pat); err != nil {
			return fmt.Errorf("%w: rule %q pattern %q: %v", ErrInvalidRule, r.ID, pat, err)
		}
	}
	return nil
}

func prepareReceipt(rc Receipt) ([]Path, error) {
	if rc.ID == "" {
		return nil, fmt.Errorf("%w: receipt id is empty", ErrInvalidReceipt)
	}
	if rc.CaseID == "" {
		return nil, fmt.Errorf("%w: receipt %q has empty case id", ErrInvalidReceipt, rc.ID)
	}
	if len(rc.RuleIDs) == 0 && len(rc.Paths) == 0 {
		return nil, fmt.Errorf("%w: receipt %q grants neither rules nor inline paths", ErrInvalidReceipt, rc.ID)
	}
	if !rc.ValidFrom.IsZero() && !rc.ValidTo.IsZero() && rc.ValidTo.Before(rc.ValidFrom) {
		return nil, fmt.Errorf("%w: receipt %q window ends (%s) before it starts (%s)",
			ErrInvalidReceipt, rc.ID, rc.ValidTo.Format(time.RFC3339Nano), rc.ValidFrom.Format(time.RFC3339Nano))
	}
	paths := make([]Path, 0, len(rc.Paths))
	for _, pat := range rc.Paths {
		parsed, err := ParsePath(pat)
		if err != nil {
			return nil, fmt.Errorf("%w: receipt %q path %q: %v", ErrInvalidReceipt, rc.ID, pat, err)
		}
		paths = append(paths, parsed)
	}
	return paths, nil
}

// ActiveGrants returns the grants that may authorize an event of caseID at the
// given occurrence time. Receipts of other cases, revoked receipts and receipts
// whose inclusive window does not contain at are excluded. Grants are returned
// in stable policy order (receipt order, then referenced-rule/pattern order).
func (p *Policy) ActiveGrants(caseID string, at time.Time) []Grant {
	if p == nil {
		return nil
	}
	var grants []Grant
	for _, rd := range p.receipts {
		rc := rd.receipt
		if rc.CaseID != caseID {
			continue
		}
		if _, revoked := p.revoked[rc.ID]; revoked {
			continue
		}
		if !withinInclusiveWindow(rc.ValidFrom, rc.ValidTo, at) {
			continue
		}
		for _, ruleID := range rc.RuleIDs {
			ruleDef := p.ruleByID[ruleID]
			for _, pat := range ruleDef.paths {
				grants = append(grants, Grant{
					ReceiptID:   rc.ID,
					CaseID:      caseID,
					RuleID:      ruleID,
					PatternText: pat.String(),
					Pattern:     pat,
				})
			}
		}
		for _, pat := range rd.paths {
			grants = append(grants, Grant{
				ReceiptID:   rc.ID,
				CaseID:      caseID,
				RuleID:      "",
				PatternText: pat.String(),
				Pattern:     pat,
			})
		}
	}
	return grants
}

// withinInclusiveWindow reports whether at lies in [from, to]. Zero bounds
// are treated as open-ended.
func withinInclusiveWindow(from, to, at time.Time) bool {
	if !from.IsZero() && at.Before(from) {
		return false
	}
	if !to.IsZero() && at.After(to) {
		return false
	}
	return true
}

// matches returns all grants whose pattern matches the concrete ORIGINAL path.
func grantMatches(grants []Grant, path Path) []Grant {
	var matched []Grant
	for _, g := range grants {
		if path.Matches(g.Pattern) {
			matched = append(matched, g)
		}
	}
	return matched
}
