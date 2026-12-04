package linknegotiate_test

import (
	"fmt"
	"math/rand"
	"testing"

	"example.com/linknegotiate"
)

// BenchmarkNegotiate exercises the exact search on realistic and slightly
// oversized inputs. A 4-pair cable is the common case; extra unused pairs model
// spare conductors. It is not part of the default `go test` run.
func BenchmarkNegotiate(b *testing.B) {
	cases := []struct{ n, pairs int }{
		{4, 4}, {6, 4}, {8, 4}, {10, 4}, {8, 8},
	}
	for _, c := range cases {
		rng := rand.New(rand.NewSource(int64(c.n*10 + c.pairs)))
		m := make([][]float64, c.n)
		for i := range m {
			m[i] = make([]float64, c.n)
			for j := range m[i] {
				m[i][j] = 4 + rng.Float64()*14
			}
		}
		ct := make([][]float64, c.n)
		for i := range ct {
			ct[i] = make([]float64, c.n)
		}
		for i := 0; i < c.n; i++ {
			for j := i + 1; j < c.n; j++ {
				v := rng.Float64() * 1.5
				ct[i][j], ct[j][i] = v, v
			}
		}
		in := linknegotiate.Input{
			EndA:      []linknegotiate.TierSpec{{Name: "x", Mbps: 1000, Pairs: c.pairs, MinMargin: 2}},
			EndB:      []linknegotiate.TierSpec{{Name: "x", Mbps: 1000, Pairs: c.pairs, MinMargin: 2}},
			Margins:   m,
			Crosstalk: ct,
			Policy:    linknegotiate.Policy{AllowPairSwap: true, AllowPolarityFlip: true},
		}
		b.Run(fmt.Sprintf("n=%d_pairs=%d", c.n, c.pairs), func(b *testing.B) {
			for i := 0; i < b.N; i++ {
				if _, err := linknegotiate.Negotiate(in); err != nil {
					b.Fatalf("n=%d pairs=%d: %v", c.n, c.pairs, err)
				}
			}
		})
	}
}
