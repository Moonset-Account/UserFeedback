package segmentlog

import (
	"errors"
	"os"
)

// SegmentData 是一个时段在磁盘上的完整只读视图：记录序列、封段回执
// 以及日志尾部是否存在被截除的撕裂帧。
type SegmentData struct {
	SegmentIndex uint64
	Records      []*Record
	Receipt      *SealReceipt // 未封段时为 nil
	TornTail     bool         // 日志末尾存在写了一半的帧
}

// ReadSegment 读取指定时段的日志与回执（只读，绝不修改或追加文件）。
// 段日志文件不存在时返回 ErrNotExist。
func ReadSegment(dir string, segmentIndex uint64) (*SegmentData, error) {
	frames, _, torn, err := readFrames(logPath(dir, segmentIndex))
	if err != nil {
		return nil, err
	}
	records := make([]*Record, 0, len(frames))
	for _, fr := range frames {
		r, err := decodeRecord(fr)
		if err != nil {
			return nil, err
		}
		records = append(records, r)
	}
	sd := &SegmentData{
		SegmentIndex: segmentIndex,
		Records:      records,
		TornTail:     torn,
	}
	receipt, err := loadReceipt(receiptPath(dir, segmentIndex))
	switch {
	case err == nil:
		sd.Receipt = receipt
	case errors.Is(err, ErrNotExist):
		// 未封段：Receipt 保持 nil，由验证逻辑判定 ErrUnsealed。
	default:
		return nil, err
	}
	return sd, nil
}

// ReadReceipt 单独读取一个封段回执。文件不存在时返回 ErrNotExist。
func ReadReceipt(dir string, segmentIndex uint64) (*SealReceipt, error) {
	return loadReceipt(receiptPath(dir, segmentIndex))
}

// SegmentFileExists 报告指定时段的日志文件是否存在，供工具与测试使用。
func SegmentFileExists(dir string, segmentIndex uint64) bool {
	if _, err := os.Stat(logPath(dir, segmentIndex)); err != nil {
		return false
	}
	return true
}
