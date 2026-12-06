package bodysig

import (
	"bytes"
	"testing"
)

func chunks(s string) [][]byte { return [][]byte{[]byte(s)} }

func mustCanon(t *testing.T, chunks [][]byte, mode Mode) []byte {
	t.Helper()
	b, err := Canonicalize(chunks, mode)
	if err != nil {
		t.Fatalf("Canonicalize(%q, %s): %v", chunks, mode, err)
	}
	return b.Canonical
}

func TestCanonicalizeTable(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want map[Mode]string
	}{
		{
			name: "plain two lines",
			in:   "Hello\r\nWorld\r\n",
			want: map[Mode]string{Strict: "Hello\r\nWorld\r\n", Relaxed: "Hello\r\nWorld\r\n"},
		},
		{
			name: "trailing blank line",
			in:   "Hello\r\n\r\n",
			want: map[Mode]string{Strict: "Hello\r\n", Relaxed: "Hello\r\n"},
		},
		{
			name: "many trailing blank lines",
			in:   "Hello\r\n\r\n\r\n\r\n",
			want: map[Mode]string{Strict: "Hello\r\n", Relaxed: "Hello\r\n"},
		},
		{
			name: "trailing bare LF",
			in:   "Hello\n\n\n",
			want: map[Mode]string{Strict: "Hello\r\n", Relaxed: "Hello\r\n"},
		},
		{
			name: "bare CR is a line ending",
			in:   "Hello\r\r\r",
			want: map[Mode]string{Strict: "Hello\r\n", Relaxed: "Hello\r\n"},
		},
		{
			name: "all empty CRLF body",
			in:   "\r\n\r\n\r\n",
			want: map[Mode]string{Strict: "\r\n", Relaxed: ""},
		},
		{
			name: "all empty bare LF body",
			in:   "\n\n",
			want: map[Mode]string{Strict: "\r\n", Relaxed: ""},
		},
		{
			name: "zero byte body",
			in:   "",
			want: map[Mode]string{Strict: "\r\n", Relaxed: ""},
		},
		{
			name: "single CRLF body",
			in:   "\r\n",
			want: map[Mode]string{Strict: "\r\n", Relaxed: ""},
		},
		{
			name: "no final line ending",
			in:   "Hello\r\nWorld",
			want: map[Mode]string{Strict: "Hello\r\nWorld", Relaxed: "Hello\r\nWorld"},
		},
		{
			name: "blank line between paragraphs is kept",
			in:   "A\r\n\r\nB\r\n",
			want: map[Mode]string{Strict: "A\r\n\r\nB\r\n", Relaxed: "A\r\n\r\nB\r\n"},
		},
		{
			name: "double blank line inside is kept",
			in:   "A\r\n\r\n\r\nB\r\n",
			want: map[Mode]string{Strict: "A\r\n\r\n\r\nB\r\n", Relaxed: "A\r\n\r\n\r\nB\r\n"},
		},
		{
			name: "strict keeps interior spaces and tabs",
			in:   "a  b\t \t c\r\n",
			want: map[Mode]string{Strict: "a  b\t \t c\r\n", Relaxed: "a b c\r\n"},
		},
		{
			name: "relaxed strips trailing whitespace",
			in:   "a \t\r\nb\t \r\n",
			want: map[Mode]string{Strict: "a \t\r\nb\t \r\n", Relaxed: "a\r\nb\r\n"},
		},
		{
			name: "relaxed folds tab run",
			in:   "a\t\t\tb",
			want: map[Mode]string{Strict: "a\t\t\tb", Relaxed: "a b"},
		},
		{
			name: "relaxed empties a whitespace-only middle line",
			in:   "a\r\n  \t \r\nb\r\n",
			want: map[Mode]string{Strict: "a\r\n  \t \r\nb\r\n", Relaxed: "a\r\n\r\nb\r\n"},
		},
		{
			name: "relaxed all spaces body",
			in:   "   \t ",
			want: map[Mode]string{Strict: "   \t ", Relaxed: ""},
		},
		{
			name: "relaxed trailing blank lines after emptied whitespace line",
			in:   "a\r\n \t \r\n\r\n\r\n",
			want: map[Mode]string{Strict: "a\r\n \t \r\n", Relaxed: "a\r\n"},
		},
		{
			name: "mixed endings",
			in:   "a\r\n\n\r\nb\r",
			want: map[Mode]string{Strict: "a\r\n\n\r\nb\r\n", Relaxed: "a\r\n\n\r\nb\r\n"},
		},
	}

	for _, tc := range cases {
		for _, m := range []Mode{Strict, Relaxed} {
			m := m
			t.Run(tc.name+"/"+string(m), func(t *testing.T) {
				got := mustCanon(t, chunks(tc.in), m)
				if want := tc.want[m]; string(got) != want {
					t.Fatalf("canonical mismatch\ninput: %q\ngot:   %q\nwant:  %q", tc.in, got, want)
				}
			})
		}
	}
}

func TestZeroAndEmptyChunks(t *testing.T) {
	for _, c := range [][][]byte{nil, {{}}, {{}, {}}, {[]byte(""), {}}} {
		if got := mustCanon(t, c, Strict); string(got) != "\r\n" {
			t.Fatalf("strict empty %v: got %q want %q", c, got, "\r\n")
		}
		if got := mustCanon(t, c, Relaxed); string(got) != "" {
			t.Fatalf("relaxed empty %v: got %q want %q", c, got, "")
		}
	}
}

func TestUnknownMode(t *testing.T) {
	if _, err := Canonicalize(chunks("x"), Mode("loose")); err == nil {
		t.Fatal("expected unknown mode error")
	}
	if _, err := Verify(Request{Mode: Mode("loose")}); err == nil {
		t.Fatal("expected unknown mode error from Verify")
	}
}

func TestInputNotMutated(t *testing.T) {
	src := []byte("a  b\r\n\r\n")
	orig := append([]byte(nil), src...)
	if _, err := Canonicalize([][]byte{src}, Relaxed); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(src, orig) {
		t.Fatalf("input was mutated: %q", src)
	}
}
