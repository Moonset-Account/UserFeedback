package subtitleaudit

import (
	"strings"
	"unicode"
)

// DefaultNormalize trims the text and collapses every run of Unicode
// whitespace into a single ASCII space. It is applied to the concatenated
// block text, so spaces split across cue boundaries are normalized together.
func DefaultNormalize(s string) string {
	var b strings.Builder
	b.Grow(len(s))
	pendingSpace := false
	for _, r := range s {
		if unicode.IsSpace(r) {
			if !pendingSpace {
				b.WriteRune(' ')
			}
			pendingSpace = true
			continue
		}
		b.WriteRune(r)
		pendingSpace = false
	}
	return strings.TrimSpace(b.String())
}

// concatenatedText joins the texts of cues[lo:hi] without separators and
// normalizes the whole concatenation. "文本相接" is exactly this join.
func concatenatedText(cues []Cue, lo, hi int, normalize func(string) string) string {
	parts := make([]string, 0, hi-lo)
	for _, c := range cues[lo:hi] {
		parts = append(parts, c.Text)
	}
	return normalize(strings.Join(parts, ""))
}

// span returns the union coverage [min StartFrame, max EndFrame) of the cue
// range. For ordered adjacent cues this is the first start through the last
// end; min/max make it robust to minor ordering quirks.
func span(cues []Cue, lo, hi int) (start, end int64) {
	start = cues[lo].StartFrame
	end = cues[lo].EndFrame
	for _, c := range cues[lo+1 : hi] {
		if c.StartFrame < start {
			start = c.StartFrame
		}
		if c.EndFrame > end {
			end = c.EndFrame
		}
	}
	return start, end
}

// framesWithinTolerance reports whether both coverage boundaries agree within
// tol frames (inclusive).
func framesWithinTolerance(fStart, fEnd, sStart, sEnd, tol int64) bool {
	return abs64(fStart-sStart) <= tol && abs64(fEnd-sEnd) <= tol
}

func abs64(x int64) int64 {
	if x < 0 {
		return -x
	}
	return x
}

// shape describes an allowed block cardinality: KF final cues against KS
// cues of one proof. The statement permits a single cue being split into two
// (1:2 in final:proof notation when the proof holds the single cue) or two
// adjacent cues merged into one (2:1), plus ordinary 1:1 correspondence.
type shape struct {
	kf   int
	ks   int
	code string
}

var allowedShapes = []shape{
	{kf: 1, ks: 1, code: "1:1"},
	{kf: 1, ks: 2, code: "1:2"},
	{kf: 2, ks: 1, code: "2:1"},
}

// blockMatches applies the text-join gate and the time-coverage tolerance
// gate to one candidate block.
func blockMatches(final []Cue, frLo, frHi int, source []Cue, srLo, srHi int, opts Options) bool {
	finalText := concatenatedText(final, frLo, frHi, opts.NormalizeText)
	sourceText := concatenatedText(source, srLo, srHi, opts.NormalizeText)
	if finalText == "" || finalText != sourceText {
		return false
	}
	fStart, fEnd := span(final, frLo, frHi)
	sStart, sEnd := span(source, srLo, srHi)
	return framesWithinTolerance(fStart, fEnd, sStart, sEnd, opts.FrameTolerance)
}

// validateScript checks the minimal structural invariants needed by the
// solver. Number (No) is intentionally not checked for equality across drafts.
func validateScript(s *Script, role string) error {
	if s == nil {
		return &ValidationError{Role: role, Reason: "script is nil"}
	}
	if len(s.Cues) == 0 {
		return &ValidationError{Role: role, Name: s.Name, Reason: "script contains no cues"}
	}
	for i, c := range s.Cues {
		if c.StartFrame < 0 {
			return &ValidationError{Role: role, Name: s.Name, CueIndex: i, No: c.No, Reason: "start frame is negative"}
		}
		if c.EndFrame < c.StartFrame {
			return &ValidationError{Role: role, Name: s.Name, CueIndex: i, No: c.No, Reason: "end frame precedes start frame"}
		}
		if DefaultNormalize(c.Text) == "" {
			return &ValidationError{Role: role, Name: s.Name, CueIndex: i, No: c.No, Reason: "cue text is empty"}
		}
	}
	return nil
}

// ValidationError describes a malformed evidence script.
type ValidationError struct {
	Role     string
	Name     string
	CueIndex int
	No       int
	Reason   string
}

func (e *ValidationError) Error() string {
	if e.Name != "" {
		return "subtitleaudit: invalid " + e.Role + " script " + e.Name + ": cue " + itoa(e.CueIndex) + " (No=" + itoa(e.No) + "): " + e.Reason
	}
	return "subtitleaudit: invalid " + e.Role + " script: " + e.Reason
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	neg := n < 0
	if neg {
		n = -n
	}
	var buf [20]byte
	i := len(buf)
	for n > 0 {
		i--
		buf[i] = byte('0' + n%10)
		n /= 10
	}
	if neg {
		i--
		buf[i] = '-'
	}
	return string(buf[i:])
}
