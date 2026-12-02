package flightrecorder

import (
	"encoding/gob"
	"io"
)

// gobEncode/gobDecode 把序列化机制集中在一处。快照中只含基础类型、切片、
// map 及其嵌套结构体，没有接口值，因此无需 gob.Register。
func gobEncode(w io.Writer, v any) error {
	return gob.NewEncoder(w).Encode(v)
}

func gobDecode(r io.Reader, v any) error {
	return gob.NewDecoder(r).Decode(v)
}
