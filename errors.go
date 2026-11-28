package owdmeasure

import "fmt"

// errf is a small local wrapper so measurement error strings are constructed
// in one place.
func errf(format string, args ...interface{}) error {
	return fmt.Errorf(format, args...)
}
