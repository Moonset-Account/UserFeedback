package minres

import "errors"

// RType is a DNS resource record type. Only the small set needed by this
// local resolver is modelled.
type RType uint16

const (
	TypeA     RType = 1
	TypeNS    RType = 2
	TypeCNAME RType = 5
	TypeSOA   RType = 6
	TypeAAAA  RType = 28
)

// String renders the common record types by name; unknown values fall back to
// their numeric code.
func (t RType) String() string {
	switch t {
	case TypeA:
		return "A"
	case TypeNS:
		return "NS"
	case TypeCNAME:
		return "CNAME"
	case TypeSOA:
		return "SOA"
	case TypeAAAA:
		return "AAAA"
	default:
		return "TYPE" + itoa(int(t))
	}
}

func itoa(i int) string {
	if i == 0 {
		return "0"
	}
	var buf [20]byte
	pos := len(buf)
	neg := i < 0
	if neg {
		i = -i
	}
	for i > 0 {
		pos--
		buf[pos] = byte('0' + i%10)
		i /= 10
	}
	if neg {
		pos--
		buf[pos] = '-'
	}
	return string(buf[pos:])
}

// RCode is the outcome category of a preset zone answer.
type RCode int

const (
	// NoError means the answer exists (Answer populated) or the name exists
	// but has no record of the asked type (NoData, Answer empty).
	NoError RCode = iota
	// NXDomain means the name does not exist in the zone.
	NXDomain
)

// Record is a single synthetic resource record. Data carries the payload in a
// type-appropriate textual form: an address for A/AAAA, a domain name for
// NS/CNAME, free text for SOA.
type Record struct {
	Name Name
	Type RType
	TTL  int64
	Data string
}

// Kind classifies a zone's answer to a query.
type Kind int

const (
	// KindReferral is a delegation response: the zone points at child name
	// servers. These are synthesised from the delegation tree, not presets.
	KindReferral Kind = iota
	// KindAnswer is a terminal answer (records or NoData) from the
	// authoritative zone.
	KindAnswer
	// KindAlias is a CNAME that points the whole resolution at another
	// (possibly different) tree; minimised resolution restarts from the
	// available delegations for the new name.
	KindAlias
	// KindNXDomain means the queried name does not exist.
	KindNXDomain
)

// Response is a zone server's answer to one query.
type Response struct {
	Kind     Kind
	Records  []Record // populated for KindAnswer
	Alias    Name     // populated for KindAlias (canonical CNAME target)
	DelegNS  []string // populated for KindReferral: child server IDs
	DelegTTL int64    // populated for KindReferral: cache lifetime of the cut
	ZoneTTL  int64    // populated for KindAnswer/KindAlias: record TTL
}

// Result is the outcome of a full Resolve call.
type Result struct {
	// Records holds the final answer records; empty for a NoData outcome.
	Records []Record
	// NoData is true when the name exists in the authoritative zone but no
	// record of the requested type exists.
	NoData bool
	// AliasChain lists the CNAME targets followed, in order. Empty when the
	// original QNAME was answered directly.
	AliasChain []Name
}

// Sentinel errors surfaced by the resolver.
var (
	// ErrNXDomain is returned when an authoritative zone proves the name
	// does not exist.
	ErrNXDomain = errors.New("minres: NXDOMAIN")
	// ErrNoData is returned when the name exists but no record of the
	// requested type exists.
	ErrNoData = errors.New("minres: NODATA")
	// ErrCNAMELoop is returned when following aliases revisits a name.
	ErrCNAMELoop = errors.New("minres: CNAME loop detected")
	// ErrTooManyCNAME is returned when the alias chain limit is exceeded.
	ErrTooManyCNAME = errors.New("minres: CNAME chain limit exceeded")
	// ErrMisconfiguredAuthority is returned when a zone server has no
	// preset answer for a question that reaches it.
	ErrMisconfiguredAuthority = errors.New("minres: zone has no preset answer for question")
)

// maxCNAME is the maximum number of aliases followed in one Resolve call.
const maxCNAME = 8
