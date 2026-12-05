package archivevalid

import "fmt"

func invalidPagef(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrInvalidPage, fmt.Sprintf(format, args...))
}

func invalidConfigf(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrInvalidConfig, fmt.Sprintf(format, args...))
}

func rangeErrorf(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrRangeOutOfBounds, fmt.Sprintf(format, args...))
}
