package isolation

import "math/big"

// Synthetic scenario identifiers. These form the local, fully synthetic
// acceptance-meeting communication matrix used by tests and the demo CLI.
const (
	SyntheticMatrixName = "验收会议通信矩阵（本地合成数据）"

	// Bands: three frequency bands with distinct rational coefficients.
	BandLow  Band = "low"  // 低频段
	BandMid  Band = "mid"  // 中频段
	BandHigh Band = "high" // 高频段

	// Confidential source and internal headset nodes (headsets are allowed
	// destinations and are not external ports).
	NodeConf NodeID = "CONF"
	NodeHPL  NodeID = "HP_L" // 内部耳机 L
	NodeHPR  NodeID = "HP_R" // 内部耳机 R

	// External ports subject to isolation ceilings.
	PortExtA PortID = "EXT_A"
	PortExtB PortID = "EXT_B"
	PortExtC PortID = "EXT_C"

	// Shared physical two-gear components (canonical enumeration order is
	// the order declared in Components below).
	CompBalance ComponentID = "C_BAL"   // 主平衡校准元件
	CompPhase   ComponentID = "C_PHASE" // 极性校准元件（反极性支路系数）
	CompTap     ComponentID = "C_TAP"   // 串音抽头档位元件
	CompSwitch  ComponentID = "C_SW"    // 切换并存补偿元件（仅暂态支路）

	// Topology states: two stable routes and the switch-over coexistence DAG.
	TopoRouteA     TopologyID = "route-headset-A"
	TopoRouteB     TopologyID = "route-headset-B"
	TopoSwitchOver TopologyID = "route-switch-over"
)

func sr(num, den int64) *big.Rat { return Q(num, den) }

func fixedEdge(id EdgeID, from, to NodeID, low, mid, high *big.Rat, label string) Edge {
	return Edge{
		ID:    id,
		From:  from,
		To:    to,
		Coeff: map[Band]*big.Rat{BandLow: low, BandMid: mid, BandHigh: high},
		Label: label,
	}
}

// transientFixedEdge builds a fixed branch that only exists in the
// switching-coexistence window.
func transientFixedEdge(id EdgeID, from, to NodeID, low, mid, high *big.Rat, label string) Edge {
	e := fixedEdge(id, from, to, low, mid, high, label)
	e.Transient = true
	return e
}

func compEdge(id EdgeID, from, to NodeID, comp ComponentID,
	g0l, g0m, g0h, g1l, g1m, g1h *big.Rat, transient bool, label string) Edge {
	return Edge{
		ID:        id,
		From:      from,
		To:        to,
		Component: comp,
		Transient: transient,
		Label:     label,
		GearCoeff: map[Gear]map[Band]*big.Rat{
			Gear0: {BandLow: g0l, BandMid: g0m, BandHigh: g0h},
			Gear1: {BandLow: g1l, BandMid: g1m, BandHigh: g1h},
		},
	}
}

// SyntheticAcceptanceMatrix builds the local synthetic acceptance matrix.
//
// Engineering notes on the designed numbers (all exact rationals):
//
//   - Route A to EXT_A contains two paths whose mid/low signed gains are
//     +1/4 and -1/4 at gear (C_BAL=0,C_PHASE=0), i.e. exact opposite-
//     polarity cancellation. Other gear pairs leave |crosstalk| up to 1/4.
//   - Route B to EXT_A at the all-zero combo reaches exactly its 1/10 ceiling
//     in low/mid bands (inclusive boundary).
//   - The switch-over topology sums BOTH routes' coexisting branches and
//     adds a transient C_SW-controlled pair to EXT_C. At C_SW=0 the transient
//     crosstalk to EXT_C reaches 3/10 (mid/low); C_SW=1 compensates it to
//     1/40 and cancels the high-band pair exactly (0).
//   - Route A alone is releasable at the all-zero combo; the matrix-wide
//     common combination valid across A, B and switch is the single combo
//     {C_BAL=0, C_PHASE=0, C_TAP=0, C_SW=1} (enumeration counter 8).
func SyntheticAcceptanceMatrix() *Matrix {
	return &Matrix{
		Name:          SyntheticMatrixName,
		Source:        NodeConf,
		ExternalPorts: []PortID{PortExtA, PortExtB, PortExtC},
		Bands:         []Band{BandLow, BandMid, BandHigh},
		Components: []ComponentSpec{
			{ID: CompBalance, Label: "主平衡校准元件（同一档位跨路径/频段共用）", GearLabels: [2]string{"标准平衡档 0", "提升耦合档 1"}},
			{ID: CompPhase, Label: "极性校准元件（选择反极性支路系数）", GearLabels: [2]string{"同相档 0", "反相增强档 1"}},
			{ID: CompTap, Label: "串音抽头档位元件", GearLabels: [2]string{"弱抽头档 0", "强抽头档 1"}},
			{ID: CompSwitch, Label: "切换并存补偿元件（仅切换暂态支路）", GearLabels: [2]string{"未补偿档 0", "补偿档 1"}},
		},
		Topologies: []Topology{
			// ---------- Route A: confidential input -> internal headset HP_L ----------
			{
				ID:    TopoRouteA,
				Label: "路由 A：保密输入经左混音总线送内部耳机 HP_L",
				Edges: []Edge{
					compEdge("A-src-m1", NodeConf, "M1", CompBalance,
						sr(1, 2), sr(1, 2), sr(1, 4),
						sr(1, 1), sr(1, 1), sr(1, 2),
						false, "保密源→左混音 M1（C_BAL 共用）"),
					fixedEdge("A-m1-hpl", "M1", NodeHPL,
						sr(1, 1), sr(1, 1), sr(1, 1), "M1→内部耳机 HP_L（允许通路）"),
					fixedEdge("A-m1-xa1", "M1", "XA1",
						sr(2, 3), sr(2, 3), sr(1, 3), "M1→EXT_A 正极性支路前段"),
					fixedEdge("A-xa1-exta", "XA1", PortExtA,
						sr(3, 4), sr(3, 4), sr(1, 2), "XA1→外部端口 EXT_A（正极性路径）"),
					fixedEdge("A-src-m2", NodeConf, "M2",
						sr(1, 1), sr(1, 1), sr(1, 1), "保密源→反极性混音 M2"),
					compEdge("A-m2-xa2", "M2", "XA2", CompPhase,
						sr(-1, 2), sr(-1, 2), sr(-1, 4),
						sr(-1, 1), sr(-1, 1), sr(-1, 2),
						false, "M2→XA2（C_PHASE，负系数=相反极性）"),
					fixedEdge("A-xa2-exta", "XA2", PortExtA,
						sr(1, 2), sr(1, 2), sr(1, 3), "XA2→EXT_A（反极性路径）"),
					compEdge("A-m1-tb", "M1", "TB", CompTap,
						sr(1, 10), sr(1, 10), sr(1, 20),
						sr(1, 2), sr(1, 2), sr(1, 4),
						false, "M1→串音抽头 TB（C_TAP）"),
					fixedEdge("A-tb-extb", "TB", PortExtB,
						sr(-1, 1), sr(-1, 1), sr(-1, 1), "TB→外部端口 EXT_B（固定反极性）"),
				},
			},
			// ---------- Route B: confidential input -> internal headset HP_R ----------
			{
				ID:    TopoRouteB,
				Label: "路由 B：保密输入经右混音总线送内部耳机 HP_R",
				Edges: []Edge{
					fixedEdge("B-src-m3", NodeConf, "M3",
						sr(1, 1), sr(1, 1), sr(1, 2), "保密源→右混音 M3"),
					fixedEdge("B-m3-hpr", "M3", NodeHPR,
						sr(1, 1), sr(1, 1), sr(1, 1), "M3→内部耳机 HP_R（允许通路）"),
					compEdge("B-m3-yb1", "M3", "YB1", CompBalance,
						sr(1, 5), sr(1, 5), sr(1, 10),
						sr(2, 5), sr(2, 5), sr(1, 5),
						false, "M3→YB1（同一 C_BAL 在路由 B 的另一路径）"),
					fixedEdge("B-yb1-exta", "YB1", PortExtA,
						sr(1, 1), sr(1, 1), sr(1, 1), "YB1→EXT_A（路由 B 正极性路径）"),
					fixedEdge("B-src-m4", NodeConf, "M4",
						sr(1, 1), sr(1, 1), sr(1, 1), "保密源→右反极性混音 M4"),
					compEdge("B-m4-yb2", "M4", "YB2", CompPhase,
						sr(-1, 10), sr(-1, 10), sr(-1, 20),
						sr(-1, 5), sr(-1, 5), sr(-1, 10),
						false, "M4→YB2（同一 C_PHASE 在路由 B 的反极性路径）"),
					fixedEdge("B-yb2-exta", "YB2", PortExtA,
						sr(1, 1), sr(1, 1), sr(1, 1), "YB2→EXT_A（路由 B 反极性路径）"),
					compEdge("B-m3-tb2", "M3", "TB2", CompTap,
						sr(1, 100), sr(1, 100), sr(1, 200),
						sr(1, 10), sr(1, 10), sr(1, 20),
						false, "M3→右串音抽头 TB2（同一 C_TAP）"),
					fixedEdge("B-tb2-extb", "TB2", PortExtB,
						sr(-1, 1), sr(-1, 1), sr(-1, 1), "TB2→EXT_B（固定反极性）"),
				},
			},
			// ---------- Switch-over: both routes' branches briefly coexist ----------
			{
				ID:    TopoSwitchOver,
				Label: "切换暂态：A/B 两路支路短暂并存（含 C_SW 补偿支路与交叉耦合）",
				Edges: []Edge{
					// Route-A-style coexisting branches (same coefficient tables).
					compEdge("S-src-m1", NodeConf, "M1", CompBalance,
						sr(1, 2), sr(1, 2), sr(1, 4),
						sr(1, 1), sr(1, 1), sr(1, 2),
						false, "并存：路由 A 的 C_BAL 源支路"),
					fixedEdge("S-m1-xa1", "M1", "XA1",
						sr(2, 3), sr(2, 3), sr(1, 3), "并存：A 正极性前段"),
					fixedEdge("S-xa1-exta", "XA1", PortExtA,
						sr(3, 4), sr(3, 4), sr(1, 2), "并存：A→EXT_A 正极性"),
					fixedEdge("S-src-m2", NodeConf, "M2",
						sr(1, 1), sr(1, 1), sr(1, 1), "并存：A 反极性源"),
					compEdge("S-m2-xa2", "M2", "XA2", CompPhase,
						sr(-1, 2), sr(-1, 2), sr(-1, 4),
						sr(-1, 1), sr(-1, 1), sr(-1, 2),
						false, "并存：A 的 C_PHASE 反极性支路"),
					fixedEdge("S-xa2-exta", "XA2", PortExtA,
						sr(1, 2), sr(1, 2), sr(1, 3), "并存：A→EXT_A 反极性"),
					compEdge("S-m1-tb", "M1", "TB", CompTap,
						sr(1, 10), sr(1, 10), sr(1, 20),
						sr(1, 2), sr(1, 2), sr(1, 4),
						false, "并存：A 的 C_TAP 抽头"),
					fixedEdge("S-tb-extb", "TB", PortExtB,
						sr(-1, 1), sr(-1, 1), sr(-1, 1), "并存：A→EXT_B"),
					// Route-B-style coexisting branches.
					fixedEdge("S-src-m3", NodeConf, "M3",
						sr(1, 1), sr(1, 1), sr(1, 2), "并存：路由 B 的 M3 源支路"),
					compEdge("S-m3-yb1", "M3", "YB1", CompBalance,
						sr(1, 5), sr(1, 5), sr(1, 10),
						sr(2, 5), sr(2, 5), sr(1, 5),
						false, "并存：B 的 C_BAL 支路"),
					fixedEdge("S-yb1-exta", "YB1", PortExtA,
						sr(1, 1), sr(1, 1), sr(1, 1), "并存：B→EXT_A 正极性"),
					fixedEdge("S-src-m4", NodeConf, "M4",
						sr(1, 1), sr(1, 1), sr(1, 1), "并存：B 反极性源"),
					compEdge("S-m4-yb2", "M4", "YB2", CompPhase,
						sr(-1, 10), sr(-1, 10), sr(-1, 20),
						sr(-1, 5), sr(-1, 5), sr(-1, 10),
						false, "并存：B 的 C_PHASE 反极性支路"),
					fixedEdge("S-yb2-exta", "YB2", PortExtA,
						sr(1, 1), sr(1, 1), sr(1, 1), "并存：B→EXT_A 反极性"),
					compEdge("S-m3-tb2", "M3", "TB2", CompTap,
						sr(1, 100), sr(1, 100), sr(1, 200),
						sr(1, 10), sr(1, 10), sr(1, 20),
						false, "并存：B 的 C_TAP 抽头"),
					fixedEdge("S-tb2-extb", "TB2", PortExtB,
						sr(-1, 1), sr(-1, 1), sr(-1, 1), "并存：B→EXT_B"),
					// Brief-switch-only branches to the third external port EXT_C.
					transientFixedEdge("S-src-sw1", NodeConf, "SW1",
						sr(1, 1), sr(1, 1), sr(1, 1), "暂态：切换补偿混音 SW1（仅并存期存在）"),
					compEdge("S-sw1-xc1", "SW1", "XC1", CompSwitch,
						sr(1, 4), sr(1, 4), sr(1, 8),
						sr(-1, 40), sr(-1, 40), sr(-1, 80),
						true, "暂态：C_SW 控制的补偿支路（0 档大耦合，1 档弱反极性补偿）"),
					transientFixedEdge("S-xc1-extc", "XC1", PortExtC,
						sr(1, 1), sr(1, 1), sr(1, 1), "暂态：XC1→外部端口 EXT_C"),
					transientFixedEdge("S-m3-xc1", "M3", "XC1",
						sr(1, 20), sr(1, 20), sr(1, 40),
						"暂态：M3→XC1 交叉耦合支路（与 C_SW 支路在高频抵消）"),
				},
			},
		},
		Limits: []PortLimit{
			{Port: PortExtA, Band: "", Max: sr(1, 10)}, // |crosstalk| <= 0.10 in every band
			{Port: PortExtB, Band: "", Max: sr(3, 40)}, // |crosstalk| <= 0.075 in every band
			{Port: PortExtC, Band: "", Max: sr(1, 10)}, // |crosstalk| <= 0.10 in every band
		},
	}
}

// SyntheticExpectedGlobalWitness returns the uniquely feasible matrix-wide
// common gear combination of SyntheticAcceptanceMatrix: all components at
// gear 0 except the switch compensation component C_SW at gear 1
// (enumeration counter 8 under the declared component order).
func SyntheticExpectedGlobalWitness() Assignment {
	return Assignment{
		CompBalance: Gear0,
		CompPhase:   Gear0,
		CompTap:     Gear0,
		CompSwitch:  Gear1,
	}
}

// SyntheticAllZeroAssignment returns the all-gear-0 combination, which is
// the first enumerated assignment and the per-route witness of Route A.
func SyntheticAllZeroAssignment() Assignment {
	return Assignment{
		CompBalance: Gear0,
		CompPhase:   Gear0,
		CompTap:     Gear0,
		CompSwitch:  Gear0,
	}
}
