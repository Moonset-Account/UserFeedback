package rewrite

import "io"

// StreamWriter adapts a Transformer to the io.Writer interface used by
// middleware pipelines.
//
// Each Write call is one frame: the transformer finalizes every stable
// decision and writes the concatenated replacement bytes to dst immediately.
// Close delivers the end frame, flushes all held decisions to dst and marks
// the writer closed. Writes after Close return ErrEnded.
//
// The underlying Transformer is available via Transformer for offset
// accounting and checkpoint save/restore around frame boundaries.
type StreamWriter struct {
	t      *Transformer
	dst    io.Writer
	closed bool
}

// NewStreamWriter creates a StreamWriter that rewrites using reg and writes
// finalized output to dst.
func NewStreamWriter(reg *Registry, dst io.Writer) *StreamWriter {
	return &StreamWriter{t: NewTransformer(reg), dst: dst}
}

// NewStreamWriterWith wraps an existing Transformer (for example one whose
// state was restored from a checkpoint) and writes output to dst.
func NewStreamWriterWith(t *Transformer, dst io.Writer) *StreamWriter {
	return &StreamWriter{t: t, dst: dst}
}

// Write feeds p as one frame and writes the stable transformed bytes to dst.
// It always reports len(p) as consumed on success, matching io.Writer.
func (w *StreamWriter) Write(p []byte) (int, error) {
	if w.closed {
		return 0, ErrEnded
	}
	result, err := w.t.Feed(p)
	if err != nil {
		return 0, err
	}
	if len(result.Output) > 0 {
		if _, err := w.dst.Write(result.Output); err != nil {
			return 0, err
		}
	}
	return len(p), nil
}

// Close sends the end frame and writes the final held decisions to dst. It is
// idempotent.
func (w *StreamWriter) Close() error {
	if w.closed {
		return nil
	}
	w.closed = true
	result, err := w.t.Finish()
	if err != nil {
		return err
	}
	if len(result.Output) > 0 {
		_, err = w.dst.Write(result.Output)
	}
	return err
}

// Transformer returns the underlying streaming transformer.
func (w *StreamWriter) Transformer() *Transformer {
	return w.t
}
