package forensic

import (
	"fmt"
	"sort"
)

// layout 是由 Request 元数据推导出的确定性位布局（不依赖 Data 内容）。
type layout struct {
	n            int
	p            int   // PayloadBits
	b            int   // BorrowBits
	samples      []int // samples[i]
	q            []int // q[i] = samples[i]*p
	acc          []int // acc[i] = 帧 i 起始全局样本下标 A_i
	logicalStart []int // logicalStart[i] = A_i*p = 帧 i 逻辑段起点 O_i
	totalSamples int
	totalLogical int // totalSamples*p
}

// planRun 是一个在物理上映射连续的原始位运行（尚未对照 Data 可用性）。
type planRun struct {
	logicalLo int // 绝对逻辑位（含）
	logicalHi int // 绝对逻辑位（不含）
	hostFrame int // 物理宿主帧
	region    string
	physLo    int // 帧镜像内位起点（含）
	physHi    int // 帧镜像内位终点（不含）
	depFrame  int // 该逻辑位所属帧
}

// buildLayout 校验请求的结构性字段并推导布局。
// 证据字节缺失/截断不在此报错——那是 Extract 的 Missing 报告职责。
func buildLayout(req Request) (*layout, error) {
	if len(req.Frames) == 0 {
		return nil, fmt.Errorf("forensic: Frames 不能为空")
	}
	if req.PayloadBits <= 0 {
		return nil, fmt.Errorf("forensic: PayloadBits 必须为正数，收到 %d", req.PayloadBits)
	}
	if req.BorrowBits < 0 {
		return nil, fmt.Errorf("forensic: BorrowBits 不能为负，收到 %d", req.BorrowBits)
	}
	if req.LogicalLen <= 0 {
		return nil, fmt.Errorf("forensic: LogicalLen 必须为正数，收到 %d", req.LogicalLen)
	}
	n := len(req.Frames)
	l := &layout{
		n:            n,
		p:            req.PayloadBits,
		b:            req.BorrowBits,
		samples:      make([]int, n),
		q:            make([]int, n),
		acc:          make([]int, n),
		logicalStart: make([]int, n),
	}
	for i, f := range req.Frames {
		if f.Samples <= 0 {
			return nil, fmt.Errorf("forensic: 帧 %d (%s) 的 Samples 必须为正数，收到 %d", i, f.Label, f.Samples)
		}
		l.samples[i] = f.Samples
		l.q[i] = f.Samples * req.PayloadBits
		l.acc[i] = l.totalSamples
		l.logicalStart[i] = l.totalLogical
		l.totalSamples += f.Samples
		l.totalLogical += l.q[i]
	}
	if req.ApprovedStart < 0 {
		return nil, fmt.Errorf("forensic: ApprovedStart 不能为负，收到 %d", req.ApprovedStart)
	}
	if req.ApprovedEnd <= req.ApprovedStart {
		return nil, fmt.Errorf("forensic: 获准区间非法：Start=%d End=%d（要求 Start<End）",
			req.ApprovedStart, req.ApprovedEnd)
	}
	if req.ApprovedEnd > l.totalSamples {
		return nil, fmt.Errorf("forensic: ApprovedEnd=%d 超出总样本数 %d",
			req.ApprovedEnd, l.totalSamples)
	}
	lb := req.ApprovedStart * req.PayloadBits
	rb := req.ApprovedEnd * req.PayloadBits
	if rb > req.LogicalLen {
		return nil, fmt.Errorf("forensic: 获准区间逻辑位 [%d,%d) 超出 LogicalLen=%d",
			lb, rb, req.LogicalLen)
	}
	// 借位宽度必须能作为每个后继帧逻辑段的前缀整体寄存。
	if req.BorrowBits > 0 && n >= 2 {
		for i := 1; i < n; i++ {
			if req.BorrowBits > l.q[i] {
				return nil, fmt.Errorf("forensic: BorrowBits=%d 超过帧 %d 的载荷位数 Q=%d",
					req.BorrowBits, i, l.q[i])
			}
		}
	}
	return l, nil
}

// frameOfLogical 返回绝对逻辑位 pos 所属的帧下标。
func (l *layout) frameOfLogical(pos int) int {
	// logicalStart 升序；search 返回第一个 > pos 的位置，减一即所属帧。
	idx := sort.Search(l.n, func(i int) bool { return l.logicalStart[i] > pos })
	return idx - 1
}

// mapLogical 把单个绝对逻辑位映射到物理位置。
// 返回宿主帧、区域、帧内位位置，以及该位在逻辑帧段内的偏移 within。
func (l *layout) mapLogical(pos int) (host int, region string, physBit int, within int, depFrame int) {
	i := l.frameOfLogical(pos)
	if i < 0 {
		i = 0
	}
	within = pos - l.logicalStart[i]
	if i > 0 && l.b > 0 && within < l.b {
		// 帧 i 的借位前缀寄存在帧 i-1 空余区起始处。
		return i - 1, RegionSpareBorrow, l.q[i-1] + within, within, i
	}
	if i > 0 && l.b > 0 {
		// 帧 i 后缀紧凑打包在自身载荷区起点。
		return i, RegionPayload, within - l.b, within, i
	}
	// 帧 0（或 B=0）：恒等映射。
	return i, RegionPayload, within, within, i
}

// touchedFrames 返回与样本区间 [start,end) 相交的帧下标（升序）。
func (l *layout) touchedFrames(start, end int) []int {
	var out []int
	for i := 0; i < l.n; i++ {
		a := l.acc[i]
		z := a + l.samples[i]
		if a < end && z > start {
			out = append(out, i)
		}
	}
	return out
}

func (l *layout) frameTouches(i, start, end int) bool {
	a := l.acc[i]
	return a < end && a+l.samples[i] > start
}

// plan 把获准逻辑位区间 [lb,rb) 切分为最大的物理连续运行，
// 按逻辑顺序返回。
func (l *layout) plan(lb, rb int) []planRun {
	var runs []planRun
	// 逐逻辑帧生成其两段（借位前缀 / 自身后缀），再与请求区间求交。
	for i := 0; i < l.n; i++ {
		lo := l.logicalStart[i]
		hi := lo + l.q[i]
		if hi <= lb || lo >= rb {
			continue
		}
		split := lo + l.b // 借位前缀与后缀的分界（i=0 或 B=0 时即段尾）
		// 前缀运行（i>=1 且 B>0 时位于前帧空余区）。
		preLo, preHi := lo, lo
		if i > 0 && l.b > 0 {
			preHi = lo + l.b
		} else {
			preHi = hi
		}
		if preHi > lb && preLo < rb {
			cLo := maxInt(preLo, lb)
			cHi := minInt(preHi, rb)
			if cHi > cLo {
				// 运行内映射为斜率 1 的仿射映射，起点直接取映射结果。
				host, region, physStart, _, _ := l.mapLogical(cLo)
				runs = append(runs, planRun{
					logicalLo: cLo, logicalHi: cHi,
					hostFrame: host, region: region,
					physLo: physStart, physHi: physStart + (cHi - cLo),
					depFrame: i,
				})
			}
		}
		// 后缀运行（i>=1 且 B>0 时位于自身载荷区）。
		if i > 0 && l.b > 0 && split < hi {
			sufLo, sufHi := split, hi
			if sufHi > lb && sufLo < rb {
				cLo := maxInt(sufLo, lb)
				cHi := minInt(sufHi, rb)
				if cHi > cLo {
					// phys = within - B = (logicalPos - lo) - B
					physStart := (cLo - lo) - l.b
					physEnd := physStart + (cHi - cLo)
					runs = append(runs, planRun{
						logicalLo: cLo, logicalHi: cHi,
						hostFrame: i, region: RegionPayload,
						physLo: physStart, physHi: physEnd,
						depFrame: i,
					})
				}
			}
		}
	}
	// plan 已按帧顺序、帧内前缀先于后缀生成，即逻辑顺序。
	return runs
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

// sampleSpanOfLogical 把绝对逻辑位区间换算为触及的全局样本半开区间。
// 样本 s 对应 [s*P,(s+1)*P)，故跨越非样本对齐切分点时两端样本都会计入。
func (l *layout) sampleSpanOfLogical(lo, hi int) SampleSpan {
	start := lo / l.p
	end := (hi + l.p - 1) / l.p // ceil(hi/P)
	return SampleSpan{Start: start, End: end}
}
