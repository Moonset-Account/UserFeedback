// Command mksample writes deterministic synthetic 512-byte-block archive
// samples used to exercise blockarc end-to-end. It uses only the standard
// library and emits the same PAX/tar-compatible physical profile documented
// in the blockarc package.
//
// Modes:
//
//	full             complete archive with global + local extensions,
//	                 multibyte/newline values, block-spanning content and an
//	                 end marker
//	stranded-local   same prefix but cut immediately after the local extension
//	                 block, so the local extension is unbound (truncated case)
//
// Example:
//
//	go run ./cmd/mksample -mode=full -out examples/demo.blockarc
//	go run ./cmd/mksample -mode=stranded-local -out examples/demo-stranded.blockarc
package main

import (
	"bytes"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
)

const blockSize = 512

type kv struct {
	key, value string
}

type writer struct {
	buf bytes.Buffer
}

func paxRecord(key, value string) []byte {
	body := key + "=" + value + "\n"
	for digits := 1; digits < 12; digits++ {
		total := digits + 1 + len(body)
		if len(strconv.Itoa(total)) == digits {
			out := make([]byte, 0, total)
			out = append(out, strconv.Itoa(total)...)
			out = append(out, ' ')
			out = append(out, body...)
			return out
		}
	}
	panic("length fixed point")
}

func putOctal(field []byte, v int64) {
	s := fmt.Sprintf("%0*o", len(field)-1, v)
	copy(field, s)
	field[len(field)-1] = 0
}

// addRecord appends one framed record and returns its header offset and the
// offset immediately after padded payload.
func (w *writer) addRecord(typeflag byte, name string, mtime int64, payload []byte) (headerOff, endOff int64) {
	headerOff = int64(w.buf.Len())
	hdr := make([]byte, blockSize)
	copy(hdr[0:100], name)
	putOctal(hdr[124:136], int64(len(payload)))
	putOctal(hdr[136:148], mtime)
	hdr[156] = typeflag
	copy(hdr[257:263], "ustar\x00")
	copy(hdr[263:265], "00")
	for i := 148; i < 156; i++ {
		hdr[i] = ' '
	}
	var sum int64
	for _, b := range hdr {
		sum += int64(b)
	}
	copy(hdr[148:156], fmt.Sprintf("%06o\x00 ", sum))
	w.buf.Write(hdr)

	w.buf.Write(payload)
	pad := (blockSize - len(payload)%blockSize) % blockSize
	if pad > 0 {
		w.buf.Write(make([]byte, pad))
	}
	endOff = int64(w.buf.Len())
	return headerOff, endOff
}

func (w *writer) addExt(kind byte, entries ...kv) (int64, int64) {
	var payload bytes.Buffer
	for _, e := range entries {
		payload.Write(paxRecord(e.key, e.value))
	}
	label := "pax-global"
	if kind == 'x' {
		label = "pax-local"
	}
	return w.addRecord(kind, label, 0, payload.Bytes())
}

func (w *writer) addNormal(name string, content []byte, mtime int64) (int64, int64) {
	return w.addRecord('0', name, mtime, content)
}

func main() {
	mode := flag.String("mode", "full", "sample mode: full | stranded-local")
	out := flag.String("out", "examples/demo.blockarc", "output file path")
	flag.Parse()

	data, err := buildArchive(*mode)
	if err != nil {
		fatal(err)
	}
	if err := os.MkdirAll(filepath.Dir(*out), 0o755); err != nil {
		fatal(err)
	}
	if err := os.WriteFile(*out, data, 0o644); err != nil {
		fatal(err)
	}
	fmt.Printf("wrote %s (%d bytes, mode=%s)\n", *out, len(data), *mode)
}

// buildArchive constructs the deterministic synthetic sample for the given
// mode ("full" or "stranded-local"). It is split out so tests can exercise the
// exact sample bytes the command writes.
func buildArchive(mode string) ([]byte, error) {
	w := &writer{}

	// Global defaults for every later member.
	w.addExt('g',
		kv{"case-id", "CASE-48798"},
		kv{"org", "数字取证实验室"},
		kv{"time", "1700000000"},
	)

	// First normal member: plain ASCII header name/time, content with
	// multibyte text and an embedded newline.
	firstContent := []byte("普通取证说明第一行\n第二行：归档样本仅用于本地合成验证。\n")
	w.addNormal("report-01.txt", firstContent, 1700000000)

	// Local extension for the next member only: multibyte path, a value
	// with embedded newlines/tabs/emoji, and a duplicated key (last wins).
	_, localEnd := w.addExt('x',
		kv{"name", "归档/2026-12/法务清单-01.txt"},
		kv{"status", "draft"},
		kv{"status", "final"},
		kv{"evidence-note", "来源核对：\n文件名来自本地扩展记录\n时间戳来自全局扩展默认值\t✅"},
	)

	switch mode {
	case "full":
		// Second normal member with >512 bytes of content to exercise padding.
		second := bytes.Repeat([]byte("BLOCK-ARC-FORENSIC-CONTENT-"), 24) // 28*24=672
		w.addNormal("base-02.txt", second, 1700000200)
		w.buf.Write(make([]byte, blockSize)) // end marker
		return w.buf.Bytes(), nil
	case "stranded-local":
		// Cut exactly after the local extension's padded block: the next
		// normal member is absent, so the local extension is unbound.
		return w.buf.Bytes()[:localEnd], nil
	default:
		return nil, fmt.Errorf("unknown mode %q (want full | stranded-local)", mode)
	}
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, "mksample:", err)
	os.Exit(1)
}
