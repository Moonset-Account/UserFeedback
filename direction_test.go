package framesched_test

import (
	"errors"
	"testing"

	"framesched"
)

func TestDirectionStringAndParse(t *testing.T) {
	cases := []struct {
		d    framesched.Direction
		want string
	}{
		{framesched.Idle, "I"},
		{framesched.Uplink, "U"},
		{framesched.Downlink, "D"},
	}
	for _, c := range cases {
		if got := c.d.String(); got != c.want {
			t.Fatalf("Direction(%d).String() = %q, want %q", c.d, got, c.want)
		}
		if !c.d.Valid() {
			t.Fatalf("direction %v should be valid", c.d)
		}
	}

	for _, s := range []string{"I", "i", "idle", "IDLE", "U", "u", "uplink", "UPLINK", "D", "d", "downlink"} {
		d, err := framesched.ParseDirection(s)
		if err != nil {
			t.Fatalf("ParseDirection(%q) unexpected error: %v", s, err)
		}
		if !d.Valid() {
			t.Fatalf("ParseDirection(%q) returned invalid direction %v", s, d)
		}
	}

	_, err := framesched.ParseDirection("X")
	if err == nil {
		t.Fatal("ParseDirection(\"X\") expected error, got nil")
	}
	var inv *framesched.InvalidInputError
	if !errors.As(err, &inv) {
		t.Fatalf("parse error should be *InvalidInputError, got %T: %v", err, err)
	}
}
