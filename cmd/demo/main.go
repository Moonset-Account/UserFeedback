// Command demo runs the certassoc decider against locally generated synthetic
// certificates and prints the three possible conclusions plus the key
// invariant case. It is fully offline and uses only the Go standard library.
//
// Run: go run ./cmd/demo
package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"fmt"
	"math/big"
	"time"

	"certassoc"
)

type demoCert struct {
	c    *certassoc.Certificate
	x509 *x509.Certificate
	key  *ecdsa.PrivateKey
	der  []byte
}

func makeDemoCert(template *x509.Certificate, parent *demoCert) *demoCert {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		panic(err)
	}
	template.SerialNumber = big.NewInt(time.Now().UnixNano())
	template.NotBefore = time.Now().Add(-time.Hour)
	template.NotAfter = time.Now().Add(365 * 24 * time.Hour)
	parentTmpl := template
	signer := key
	if parent != nil {
		parentTmpl = parent.x509
		signer = parent.key
	}
	der, err := x509.CreateCertificate(rand.Reader, template, parentTmpl, &key.PublicKey, signer)
	if err != nil {
		panic(err)
	}
	parsed, err := x509.ParseCertificate(der)
	if err != nil {
		panic(err)
	}
	wrapped, err := certassoc.NewCertificate(der)
	if err != nil {
		panic(err)
	}
	return &demoCert{c: wrapped, x509: parsed, key: key, der: der}
}

func main() {
	// Synthetic public PKI chain: root -> intermediate -> mx.example.com leaf.
	root := makeDemoCert(&x509.Certificate{
		Subject: pkix.Name{CommonName: "Demo Public Root"}, IsCA: true,
		BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign,
	}, nil)
	ca := makeDemoCert(&x509.Certificate{
		Subject: pkix.Name{CommonName: "Demo Public CA"}, IsCA: true,
		BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign,
	}, root)
	leaf := makeDemoCert(&x509.Certificate{
		Subject:  pkix.Name{CommonName: "mx.example.com"},
		DNSNames: []string{"mx.example.com"}, KeyUsage: x509.KeyUsageDigitalSignature,
	}, ca)
	publicChain := certassoc.Chain{
		ID:            "demo-public-chain",
		Certs:         []*certassoc.Certificate{leaf.c, ca.c, root.c},
		PublicTrusted: true,
	}

	// Synthetic self-anchored chain with a verified name under the anchor.
	anchor := makeDemoCert(&x509.Certificate{
		Subject: pkix.Name{CommonName: "Demo Self-Anchor"}, IsCA: true,
		BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign,
	}, nil)
	selfLeaf := makeDemoCert(&x509.Certificate{
		Subject:  pkix.Name{CommonName: "mx.example.com"},
		DNSNames: []string{"mx.example.com"}, KeyUsage: x509.KeyUsageDigitalSignature,
	}, anchor)
	selfChain := certassoc.Chain{
		ID:    "demo-self-anchor-chain",
		Certs: []*certassoc.Certificate{selfLeaf.c, anchor.c},
		AnchorChecks: []certassoc.AnchorVerification{
			{Anchor: anchor.c, VerifiedNames: []string{"mx.example.com"}},
		},
	}

	pubLeafRecord, err := certassoc.RecordFromCertificate(
		certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchSHA256, leaf.c)
	if err != nil {
		panic(err)
	}
	anchorRecord, err := certassoc.RecordFromCertificate(
		certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
		certassoc.SelectorPublicKey, certassoc.MatchRaw, anchor.c)
	if err != nil {
		panic(err)
	}
	mismatchRecord := certassoc.NewSHA256Record(
		certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, []byte("this-encoding-is-not-in-any-chain"))

	scenarios := []struct {
		title string
		in    certassoc.DecideInput
	}{
		{
			title: "1) secure DNS + public-trust leaf SHA-256 match",
			in: certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{pubLeafRecord}},
				ServiceName: "mx.example.com",
				Chains:      []certassoc.Chain{publicChain},
			},
		},
		{
			title: "2) secure DNS + self-anchor SPKI raw match with verified name",
			in: certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{anchorRecord}},
				ServiceName: "mx.example.com",
				Chains:      []certassoc.Chain{selfChain},
			},
		},
		{
			title: "3) authenticated proven no-records -> ordinary policy",
			in: certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusProvenNoRecords},
				ServiceName: "mx.example.com",
				Chains:      []certassoc.Chain{publicChain},
			},
		},
		{
			title: "4) DNS indeterminate -> defer",
			in: certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusIndeterminate, Records: []certassoc.AssociationRecord{pubLeafRecord}},
				ServiceName: "mx.example.com",
				Chains:      []certassoc.Chain{publicChain},
			},
		},
		{
			title: "5) DNS explicitly invalid -> defer",
			in: certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusInvalid, Records: []certassoc.AssociationRecord{pubLeafRecord}},
				ServiceName: "mx.example.com",
				Chains:      []certassoc.Chain{publicChain},
			},
		},
		{
			title: "6) secure DNS but every authenticated record mismatches -> defer (NOT no-records)",
			in: certassoc.DecideInput{
				DNS: certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{
					mismatchRecord, anchorRecord,
				}},
				ServiceName: "mx.example.com",
				Chains:      []certassoc.Chain{publicChain},
			},
		},
	}

	outcomeCN := map[certassoc.Outcome]string{
		certassoc.OutcomeUsable:   "可用",
		certassoc.OutcomeDefer:    "推迟投递",
		certassoc.OutcomeOrdinary: "交由普通投递策略",
	}

	for _, sc := range scenarios {
		d := certassoc.Decide(sc.in)
		fmt.Printf("== %s\n", sc.title)
		fmt.Printf("   outcome=%s (%s) reason=%s\n", d.Outcome, outcomeCN[d.Outcome], d.Reason)
		if d.Selected != nil {
			s := d.Selected
			fmt.Printf("   selected: record#%d usage=%s target=%s selector=%s match=%s | chain#%d id=%q cert#%d fp=%s\n",
				s.RecordIndex, s.Record.Usage, s.Record.Target, s.Record.Selector, s.Record.Match,
				s.ChainIndex, s.ChainID, s.CertIndex, shortFP(s.MatchedFingerprint))
		}
		for _, ev := range d.Evaluations {
			fmt.Printf("   record#%d status=%s\n", ev.RecordIndex, ev.Status)
			for _, ce := range ev.Chains {
				fmt.Printf("     chain#%d %q byteMatched=%v eligible=%v certIndex=%d reasons=%v\n",
					ce.ChainIndex, ce.ChainID, ce.ByteMatched, ce.Eligible, ce.CertIndex, ce.Reasons)
			}
		}
		fmt.Println()
	}
}

func shortFP(fp string) string {
	if len(fp) <= 16 {
		return fp
	}
	return fp[:16] + "..."
}
