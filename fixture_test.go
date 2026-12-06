package certassoc_test

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"math/big"
	"sync/atomic"
	"testing"
	"time"

	"certassoc"
)

// syntheticCert bundles a generated X.509 certificate with the wrapped
// certassoc.Certificate and its raw encodings. All material is generated
// in-process with crypto/x509 using ephemeral ECDSA P-256 keys; no network
// or real identity is involved.
type syntheticCert struct {
	wrapped *certassoc.Certificate
	der     []byte
	spki    []byte
	x509    *x509.Certificate
	key     *ecdsa.PrivateKey
}

var serialCounter int64

func nextSerial() *big.Int {
	return big.NewInt(atomic.AddInt64(&serialCounter, 1))
}

func newSyntheticCert(t *testing.T, tmpl *x509.Certificate, parent *syntheticCert) *syntheticCert {
	t.Helper()

	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("generate ecdsa key: %v", err)
	}
	if tmpl == nil {
		t.Fatal("certificate template is nil")
	}
	tmpl.SerialNumber = nextSerial()
	tmpl.NotBefore = time.Now().Add(-time.Hour)
	tmpl.NotAfter = time.Now().Add(365 * 24 * time.Hour)

	parentTemplate := tmpl
	signingKey := key
	if parent != nil {
		parentTemplate = parent.x509
		signingKey = parent.key
	}

	der, err := x509.CreateCertificate(rand.Reader, tmpl, parentTemplate, &key.PublicKey, signingKey)
	if err != nil {
		t.Fatalf("create synthetic certificate: %v", err)
	}
	parsed, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatalf("parse synthetic certificate: %v", err)
	}
	wrapped, err := certassoc.NewCertificate(der)
	if err != nil {
		t.Fatalf("wrap certificate: %v", err)
	}
	return &syntheticCert{
		wrapped: wrapped,
		der:     der,
		spki:    parsed.RawSubjectPublicKeyInfo,
		x509:    parsed,
		key:     key,
	}
}

func sha256Digest(b []byte) []byte {
	sum := sha256.Sum256(b)
	return sum[:]
}

// world is a reusable synthetic PKI landscape covering the scenarios the
// decider must distinguish.
type world struct {
	// Public PKI tree: root -> intermediate -> leaf (mx.example.com).
	pubRoot *syntheticCert
	pubCA   *syntheticCert
	pubLeaf *syntheticCert

	// Self-anchored tree: private anchor -> leaf (mx.example.com), no public
	// validation; the handshake recorded verified names under the anchor.
	privAnchor *syntheticCert
	privLeaf   *syntheticCert

	// An unrelated leaf issued by the public CA for negative matching.
	otherLeaf *syntheticCert

	pubChain          certassoc.Chain // full chain, PublicTrusted=true
	pubChainUntrusted certassoc.Chain // identical material, PublicTrusted=false
	privChain         certassoc.Chain // self-anchor chain with name check
	privChainNoNames  certassoc.Chain
}

func buildWorld(t *testing.T) *world {
	t.Helper()
	w := &world{}

	rootTmpl := &x509.Certificate{
		Subject:               pkix.Name{CommonName: "Synthetic Public Root"},
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign | x509.KeyUsageCRLSign,
	}
	w.pubRoot = newSyntheticCert(t, rootTmpl, nil)

	caTmpl := &x509.Certificate{
		Subject:               pkix.Name{CommonName: "Synthetic Public Intermediate CA"},
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign | x509.KeyUsageCRLSign,
	}
	w.pubCA = newSyntheticCert(t, caTmpl, w.pubRoot)

	leafTmpl := &x509.Certificate{
		Subject:     pkix.Name{CommonName: "mx.example.com"},
		DNSNames:    []string{"mx.example.com", "mail.example.com"},
		KeyUsage:    x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	w.pubLeaf = newSyntheticCert(t, leafTmpl, w.pubCA)

	anchorTmpl := &x509.Certificate{
		Subject:               pkix.Name{CommonName: "Synthetic Self-Anchored Association Anchor"},
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign | x509.KeyUsageCRLSign,
	}
	w.privAnchor = newSyntheticCert(t, anchorTmpl, nil)

	privLeafTmpl := &x509.Certificate{
		Subject:     pkix.Name{CommonName: "mx.example.com"},
		DNSNames:    []string{"mx.example.com"},
		KeyUsage:    x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	w.privLeaf = newSyntheticCert(t, privLeafTmpl, w.privAnchor)

	otherTmpl := &x509.Certificate{
		Subject:     pkix.Name{CommonName: "other.example.net"},
		DNSNames:    []string{"other.example.net"},
		KeyUsage:    x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	w.otherLeaf = newSyntheticCert(t, otherTmpl, w.pubCA)

	pubCerts := []*certassoc.Certificate{w.pubLeaf.wrapped, w.pubCA.wrapped, w.pubRoot.wrapped}
	w.pubChain = certassoc.Chain{
		ID:            "public-full-chain",
		Certs:         pubCerts,
		PublicTrusted: true,
	}
	w.pubChainUntrusted = certassoc.Chain{
		ID:            "public-material-but-not-validated",
		Certs:         pubCerts, // same pointers, different verification verdict
		PublicTrusted: false,
	}
	w.privChain = certassoc.Chain{
		ID:    "self-anchor-chain",
		Certs: []*certassoc.Certificate{w.privLeaf.wrapped, w.privAnchor.wrapped},
		AnchorChecks: []certassoc.AnchorVerification{
			{Anchor: w.privAnchor.wrapped, VerifiedNames: []string{"mx.example.com"}},
		},
	}
	w.privChainNoNames = certassoc.Chain{
		ID:    "self-anchor-chain-without-name-result",
		Certs: []*certassoc.Certificate{w.privLeaf.wrapped, w.privAnchor.wrapped},
	}

	return w
}

// mustRecord builds a record via RecordFromCertificate and fails the test on
// error.
func mustRecord(t *testing.T, usage certassoc.Usage, target certassoc.TargetKind,
	selector certassoc.Selector, match certassoc.MatchMode, c *certassoc.Certificate) certassoc.AssociationRecord {
	t.Helper()
	rec, err := certassoc.RecordFromCertificate(usage, target, selector, match, c)
	if err != nil {
		t.Fatalf("build record: %v", err)
	}
	return rec
}

func findRecordStatus(d certassoc.Decision, index int) certassoc.RecordEvaluation {
	for _, ev := range d.Evaluations {
		if ev.RecordIndex == index {
			return ev
		}
	}
	return certassoc.RecordEvaluation{}
}
