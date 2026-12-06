package tapearchive

import (
	"errors"
	"fmt"
	"io"
	"sync"
)

// ErrPowerLoss 是故障注入层模拟“掉电”时返回的哨兵错误。被截断的前缀
// 已经真实写入底层分区；调用方应丢弃当前 Archive 并重新挂载。
var ErrPowerLoss = errors.New("tapearchive: simulated power loss")

// Fault 描述一次 Append 的故障动作。
type Fault struct {
	// Persist 表示本次写入实际落带的前缀字节数：
	//   -1 或 >= len(frame)：完整写入；
	//    0 <= Persist < len(frame)：只持久化前 Persist 字节（末笔前缀）。
	Persist int
	// Crash 为 true 时，在持久化（可能是前缀）之后返回 ErrPowerLoss，
	// 模拟写入途中掉电、当前归档单未完成。
	Crash bool
}

// NoFault 表示完整写入且不触发掉电。
var NoFault = Fault{Persist: -1}

// FaultDecider 按分区名、该分区第几次写入（从 1 开始）与帧类型决定故障。
// frame 是本次即将写入的完整编码帧，decider 可据此按长度截取前缀。
type FaultDecider func(partition string, writeIndex int, kind FrameKind, frame []byte) Fault

// CrashPartition 包装一个真实分区，在 Append 路径上注入“末笔前缀 + 掉电”。
// 它本身不改变任何帧格式；截断后的字节通过底层分区正常 Append 落带，
// 因此恢复扫描、占用记账与真实掉电后的行为完全一致。
type CrashPartition struct {
	inner   Partition
	decider FaultDecider

	mu   sync.Mutex
	seq  int
	name string
}

// NewCrashPartition 用 decider 包装 inner。decider 为 nil 时等价于直通。
func NewCrashPartition(inner Partition, decider FaultDecider) *CrashPartition {
	name := inner.Name()
	if decider == nil {
		decider = func(string, int, FrameKind, []byte) Fault { return NoFault }
	}
	return &CrashPartition{inner: inner, decider: decider, name: name}
}

func (c *CrashPartition) Name() string { return c.name }

func (c *CrashPartition) Len() int64 { return c.inner.Len() }

func (c *CrashPartition) ReadAt(p []byte, off int64) (int, error) {
	return c.inner.ReadAt(p, off)
}

// Inner 返回被包装的底层分区。
func (c *CrashPartition) Inner() Partition { return c.inner }

// Append 执行故障决策：按 Persist 截断后写入底层分区，必要时返回
// 包装了 ErrPowerLoss 的错误。
func (c *CrashPartition) Append(frame []byte) (int64, error) {
	c.mu.Lock()
	c.seq++
	idx := c.seq
	decider := c.decider
	c.mu.Unlock()

	kind := KindFromFrame(frame)
	action := decider(c.name, idx, kind, frame)

	persist := len(frame)
	if action.Persist >= 0 && action.Persist < len(frame) {
		persist = action.Persist
	}
	if persist < 0 {
		persist = 0
	}

	off, err := c.inner.Append(frame[:persist])
	if action.Crash {
		return off, fmt.Errorf("%w: partition=%s write=#%d kind=%v persisted=%d/%d bytes",
			ErrPowerLoss, c.name, idx, kind, persist, len(frame))
	}
	return off, err
}

// Close 透传底层资源关闭。
func (c *CrashPartition) Close() error {
	if cl, ok := c.inner.(io.Closer); ok {
		return cl.Close()
	}
	return nil
}

// CrashOnWrite 返回一个决策器：在指定分区的第 seq 次写入、且帧类型匹配
// kind（KindUnknown 表示不限制类型）时，把该帧截断为 prefix 字节并掉电。
// prefix < 0 表示保留整帧（用于模拟“整帧已落带但应答丢失”的歧义掉电）。
func CrashOnWrite(partition string, seq int, kind FrameKind, prefix int) FaultDecider {
	return func(pName string, idx int, k FrameKind, frame []byte) Fault {
		if pName != partition || idx != seq {
			return NoFault
		}
		if kind != KindUnknown && k != kind {
			return NoFault
		}
		if prefix < 0 {
			return Fault{Persist: len(frame), Crash: true}
		}
		if prefix > len(frame) {
			prefix = len(frame)
		}
		return Fault{Persist: prefix, Crash: true}
	}
}

// CrashOnFrame 返回一个决策器：对指定分区上第一个类型匹配 kind 的写入
// 注入截断为 prefix 字节的掉电（prefix < 0 表示整帧落带后才报告掉电）。
func CrashOnFrame(partition string, kind FrameKind, prefix int) FaultDecider {
	return func(pName string, idx int, k FrameKind, frame []byte) Fault {
		if pName != partition || k != kind {
			return NoFault
		}
		if prefix < 0 {
			return Fault{Persist: len(frame), Crash: true}
		}
		if prefix > len(frame) {
			prefix = len(frame)
		}
		return Fault{Persist: prefix, Crash: true}
	}
}
