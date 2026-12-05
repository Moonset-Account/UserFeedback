package bom

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"strings"
)

// cursorFormatVersion is the cursor wire format version.
const cursorFormatVersion = 1

// cursorData is the serializable continuation state. It is internal: the
// public surface is an opaque token string.
type cursorData struct {
	Format      int        `json:"format"`
	VersionID   string     `json:"versionId"`
	Fingerprint string     `json:"fingerprint"`
	Root        NodeID     `json:"root"`
	Order       string     `json:"order"`
	Emitted     int64      `json:"emitted"`
	DFS         *cursorDFS `json:"dfs,omitempty"`
	BFS         *cursorBFS `json:"bfs,omitempty"`
}

type cursorDFS struct {
	RootReturned bool    `json:"rootReturned"`
	Stack        []frame `json:"stack"`
}

type cursorBFS struct {
	RootReturned bool    `json:"rootReturned"`
	Queue        []frame `json:"queue"`
}

// cursorTokenPrefix marks tokens produced by this package.
const cursorTokenPrefix = "bomcur1"

func fmtCursor(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrInvalidCursor, fmt.Sprintf(format, args...))
}

// encodeCursor serializes state as a URL-safe opaque token:
//
//	bomcur1.<base64(json state)>.<base64(sha256(json)[:8])>
//
// The checksum detects truncation/tampering/corruption; it is an integrity
// check, not a security boundary (the token carries no secrets).
func encodeCursor(cp *cursorData) (string, error) {
	raw, err := json.Marshal(cp)
	if err != nil {
		return "", fmt.Errorf("bom: encode cursor: %w", err)
	}
	sum := sha256.Sum256(raw)
	payload := base64.RawURLEncoding.EncodeToString(raw)
	check := base64.RawURLEncoding.EncodeToString(sum[:8])
	return cursorTokenPrefix + "." + payload + "." + check, nil
}

// decodeCursor parses and verifies a cursor token.
func decodeCursor(token string) (*cursorData, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 || parts[0] != cursorTokenPrefix {
		return nil, fmtCursor("malformed token")
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return nil, fmtCursor("payload base64: %v", err)
	}
	checkBytes, err := base64.RawURLEncoding.DecodeString(parts[2])
	if err != nil {
		return nil, fmtCursor("checksum base64: %v", err)
	}
	sum := sha256.Sum256(raw)
	if len(checkBytes) != 8 || !equalBytes(checkBytes, sum[:8]) {
		return nil, fmtCursor("checksum mismatch")
	}

	var cp cursorData
	if err := json.Unmarshal(raw, &cp); err != nil {
		return nil, fmtCursor("payload json: %v", err)
	}
	if cp.Format != cursorFormatVersion {
		return nil, fmtCursor("unsupported format %d", cp.Format)
	}
	if cp.VersionID == "" || cp.Fingerprint == "" || cp.Root == "" || cp.Order == "" {
		return nil, fmtCursor("missing binding fields")
	}
	if _, ok := orderFromToken(cp.Order); !ok {
		return nil, fmtCursor("unknown order %q", cp.Order)
	}
	switch cp.Order {
	case OrderDFS.tokenValue():
		if cp.DFS == nil || cp.BFS != nil {
			return nil, fmtCursor("DFS token must carry a DFS checkpoint only")
		}
	case OrderBFS.tokenValue():
		if cp.BFS == nil || cp.DFS != nil {
			return nil, fmtCursor("BFS token must carry a BFS checkpoint only")
		}
	}
	return &cp, nil
}

func equalBytes(a, b []byte) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
