package auditexport_test

import (
	"reflect"
	"testing"

	"auditexport"
)

func TestParsePathGrammar(t *testing.T) {
	cases := []struct {
		in   string
		want auditexport.Path
		str  string
	}{
		{
			"actor.name",
			auditexport.Path{auditexport.Field("actor"), auditexport.Field("name")},
			"actor.name",
		},
		{
			"items[2].secret",
			auditexport.Path{auditexport.Field("items"), auditexport.Index(2), auditexport.Field("secret")},
			"items[2].secret",
		},
		{
			"[0].x",
			auditexport.Path{auditexport.Index(0), auditexport.Field("x")},
			"[0].x",
		},
		{
			"items[*].name",
			auditexport.Path{auditexport.Field("items"), auditexport.WildIndex(), auditexport.Field("name")},
			"items[*].name",
		},
		{
			"items[].name",
			auditexport.Path{auditexport.Field("items"), auditexport.WildIndex(), auditexport.Field("name")},
			"items[*].name",
		},
		{
			"user.*",
			auditexport.Path{auditexport.Field("user"), auditexport.WildField()},
			"user.*",
		},
		{
			`a["b.c"]`,
			auditexport.Path{auditexport.Field("a"), auditexport.Field("b.c")},
			`a["b.c"]`,
		},
		{
			"$.events[1]",
			auditexport.Path{auditexport.Field("events"), auditexport.Index(1)},
			"events[1]",
		},
		{
			"案件.姓名",
			auditexport.Path{auditexport.Field("案件"), auditexport.Field("姓名")},
			"案件.姓名",
		},
		{
			"$",
			auditexport.Path{},
			"",
		},
	}
	for _, tc := range cases {
		got, err := auditexport.ParsePath(tc.in)
		if err != nil {
			t.Errorf("ParsePath(%q) unexpected error: %v", tc.in, err)
			continue
		}
		if !reflect.DeepEqual(got, tc.want) {
			t.Errorf("ParsePath(%q) = %#v, want %#v", tc.in, got, tc.want)
		}
		if got.String() != tc.str {
			t.Errorf("ParsePath(%q).String() = %q, want %q", tc.in, got.String(), tc.str)
		}
	}
}

func TestParsePathErrors(t *testing.T) {
	bad := []string{
		"",
		"items[",
		"items[abc]",
		"a..b",
		"a.",
		`a["unclosed]`,
		"items[-1]",
	}
	for _, in := range bad {
		if _, err := auditexport.ParsePath(in); err == nil {
			t.Errorf("ParsePath(%q) expected error, got nil", in)
		}
	}
}

func TestPathMatchesOriginalIndicesAndWildcards(t *testing.T) {
	cases := []struct {
		concrete string
		pattern  string
		want     bool
	}{
		{"items[1].name", "items[*].name", true},
		{"items[1].name", "items[1].name", true},
		{"items[2].name", "items[1].name", false},
		{"actor.name", "actor.*", true},
		{"actor.age", "actor.name", false},
		{"items[0]", "items[*]", true},
		{"items[0].name", "items[*]", false}, // different segment length
		{`a["b.c"].d`, `a["b.c"].d`, true},
		{"$", "$", true}, // root matches root pattern
		{"grid[1][0]", "grid[*][*]", true},
		{"grid[1][0]", "grid[1][*]", true},
		{"grid[1][0]", "grid[*][1]", false},
	}
	for _, tc := range cases {
		p, err := auditexport.ParsePath(tc.concrete)
		if err != nil {
			t.Fatalf("concrete ParsePath(%q): %v", tc.concrete, err)
		}
		pat, err := auditexport.ParsePath(tc.pattern)
		if err != nil {
			t.Fatalf("pattern ParsePath(%q): %v", tc.pattern, err)
		}
		if got := p.Matches(pat); got != tc.want {
			t.Errorf("%q.Matches(%q) = %v, want %v", tc.concrete, tc.pattern, got, tc.want)
		}
	}
}

func TestPathWithDoesNotAlias(t *testing.T) {
	base, err := auditexport.ParsePath("items")
	if err != nil {
		t.Fatal(err)
	}
	child := auditexport.With(base, auditexport.Index(2))
	child2 := auditexport.With(base, auditexport.Index(3))
	if child.String() != "items[2]" || child2.String() != "items[3]" {
		t.Fatalf("aliasing detected: %s / %s", child.String(), child2.String())
	}
	if base.String() != "items" {
		t.Fatalf("base path mutated: %s", base.String())
	}
}
