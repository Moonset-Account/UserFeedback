package identityclaim_test

import (
	"testing"

	ic "identityclaim"
)

// TestNormalizeKeyVectors pins the canonical key normalization behavior with
// well-known composed/decomposed Unicode vectors and multibyte pass-through.
func TestNormalizeKeyVectors(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want string
	}{
		{"empty", "", ""},
		{"ascii", "user-id", "user-id"},
		{"nfc e-acute stays", "café", "café"},
		{"nfd e+acute composes", "café", "café"},
		{"nfd a+diaeresis in naive", "naïve", "naïve"},
		{"nfd n+tilde", "señor", "señor"},
		{"nfd a+grave lowercase", "à", "à"},
		{"nfd A+grave uppercase", "À", "À"},
		{"nfd u+diaeresis", "ü", "ü"},
		{"nfd c+cedilla", "ç", "ç"},
		{"greek tonos", "ά", "ά"},
		{"cjk 3-byte unchanged", "北京", "北京"},
		{"euro 3-byte unchanged", "€", "€"},
		{"emoji 4-byte unchanged", "😀", "😀"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := ic.NormalizeKey(tc.in)
			if got != tc.want {
				t.Fatalf("NormalizeKey(%q) = %q (% x), want %q (% x)",
					tc.in, got, []byte(got), tc.want, []byte(tc.want))
			}
			// Normalization must be idempotent and stable.
			if twice := ic.NormalizeKey(got); twice != got {
				t.Fatalf("NormalizeKey not idempotent: %q -> %q", got, twice)
			}
		})
	}
}

// TestNormalizeKeyCollisionEquality asserts the exact property the duplicate
// rule relies on: distinct wire spellings normalize to identical key bytes.
func TestNormalizeKeyCollisionEquality(t *testing.T) {
	pairs := [][2]string{
		{"café", "café"},
		{"señor", "señor"},
		{"naïve", "naïve"},
		{"ü", "ü"},
	}
	for _, p := range pairs {
		if ic.NormalizeKey(p[0]) != ic.NormalizeKey(p[1]) {
			t.Fatalf("%q and %q do not normalize equal", p[0], p[1])
		}
	}
}
