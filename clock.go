package minres

import "sync"

// Clock abstracts time so cache expiry is fully deterministic in tests.
type Clock interface {
	Now() int64
}

// FakeClock is a manually advanced Clock. Time is an arbitrary monotonically
// increasing unit (seconds in the fixtures); only differences matter.
type FakeClock struct {
	mu  sync.Mutex
	now int64
}

// NewFakeClock starts at tick 0.
func NewFakeClock() *FakeClock { return &FakeClock{} }

// Now returns the current tick.
func (c *FakeClock) Now() int64 {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

// Advance moves the clock forward by d ticks (negative values are ignored).
func (c *FakeClock) Advance(d int64) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if d > 0 {
		c.now += d
	}
}
