package statefulscaledown

import (
	"reflect"
	"testing"
)

// buildSixReplicaCluster 构造两个卷分区、各 3 个副本跨 3 个机架的集群：
// P1: p1a(R1, 主), p1b(R2), p1c(R3)
// P2: p2a(R1, 主), p2b(R2), p2c(R3)
// 所有副本初始卷世代均为 1。
func buildSixReplicaCluster(t *testing.T, c *Controller) {
	t.Helper()
	specs := []struct {
		id      ReplicaID
		part    PartitionID
		rack    RackID
		primary bool
	}{
		{"p1a", "P1", "R1", true},
		{"p1b", "P1", "R2", false},
		{"p1c", "P1", "R3", false},
		{"p2a", "P2", "R1", true},
		{"p2b", "P2", "R2", false},
		{"p2c", "P2", "R3", false},
	}
	for _, s := range specs {
		if err := c.AddReplica(Replica{
			ID:               s.id,
			Partition:        s.part,
			Rack:             s.rack,
			Primary:          s.primary,
			VolumeGeneration: 1,
			Phase:            PhaseActive,
		}); err != nil {
			t.Fatalf("AddReplica(%s): %v", s.id, err)
		}
	}
}

func mustApply(t *testing.T, c *Controller, e Event) {
	t.Helper()
	if err := c.ApplyEvent(e); err != nil {
		t.Fatalf("ApplyEvent(%#v): %v", e, err)
	}
}

func actionReplicas(actions []Action) []ReplicaID {
	ids := make([]ReplicaID, 0, len(actions))
	for _, a := range actions {
		ids = append(ids, a.Replica)
	}
	return ids
}

func assertPhase(t *testing.T, c *Controller, id ReplicaID, want Phase) {
	t.Helper()
	got, ok := c.Phase(id)
	if !ok {
		t.Fatalf("副本 %q 不存在", id)
	}
	if got != want {
		t.Fatalf("副本 %q 阶段 = %q，期望 %q", id, got, want)
	}
}

// TestInterleavedLateReceiptAndRackReallocation 是题面要求的核心交错场景：
// 卷迁移回执迟到（期间发生主副切换导致世代推进）与机架重新分配交错发生，
// 控制器最终仍能安全收敛，且目标回升时保留已迁移卷。
func TestInterleavedLateReceiptAndRackReallocation(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 2)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	// 1. 首批动作：p1b、p2b 进入预备（每个分区各移除 1 个后仍占 2 个机架，
	//    同分区第二个候选 p1c/p2c 被机架下限阻止）。预算 2 被占满。
	actions := c.Plan()
	if got, want := actionReplicas(actions), []ReplicaID{"p1b", "p2b"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("首批准备副本 = %v，期望 %v", got, want)
	}
	for _, a := range actions {
		if a.Kind != ActionPrepare || a.VolumeGeneration != 1 {
			t.Fatalf("动作 %#v 不是世代 1 的 Prepare", a)
		}
	}
	if st := c.Status(); st.InFlight != 2 || st.Pipeline != 2 || st.Existing != 6 {
		t.Fatalf("首批后状态 = %+v，期望 InFlight=2 Pipeline=2 Existing=6", st)
	}
	// 预备阶段副本仍算现存：两个分区仍各占 3 个机架。
	if st := c.Status(); st.PartitionRacks["P1"] != 3 || st.PartitionRacks["P2"] != 3 {
		t.Fatalf("预备阶段机架数 P1=%d P2=%d，期望均为 3（预备副本仍算现存）",
			st.PartitionRacks["P1"], st.PartitionRacks["P2"])
	}

	// 2. 压缩进度上报只是观察值，不能替代正式迁移回执。
	mustApply(t, c, ProgressEvent{Replica: "p1b", Progress: 80})
	assertPhase(t, c, "p1b", PhasePreparing)
	if r, _ := c.Replica("p1b"); r.Progress != 80 {
		t.Fatalf("p1b 进度 = %d，期望 80", r.Progress)
	}

	// 3. p2c 被跨机架重新调度 R3 -> R1，P2 可用机架从 3 降为 2，
	//    控制器必须即时重新核算分区机架。
	mustApply(t, c, ReplicaRackMoveEvent{Replica: "p2c", NewRack: "R1"})
	if st := c.Status(); st.PartitionRacks["P2"] != 2 {
		t.Fatalf("重调度后 P2 机架数 = %d，期望 2", st.PartitionRacks["P2"])
	}

	// 4. 流水线名额已满（need=2），无新动作；在途动作不因机架移动被取消。
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("流水线满载时 Plan = %v，期望空", got)
	}
	assertPhase(t, c, "p2b", PhasePreparing)

	// 5. p1b 的迁移回执到达 -> Prepared，下一批只发出 p1b 的 Delete
	//    （p2b 仍在 Preparing，预算在 Delete 发出后再次占满）。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Kind != ActionDelete || actions[0].Replica != "p1b" {
		t.Fatalf("期望仅发出 p1b 的 Delete，实际 %#v", actions)
	}
	assertPhase(t, c, "p1b", PhaseDeletePending)
	// 删除确认前仍算现存，仍占预算。
	if st := c.Status(); st.Existing != 6 || st.InFlight != 2 {
		t.Fatalf("删除在途状态 = %+v，期望 Existing=6 InFlight=2", st)
	}

	// 6. 删除确认后现存降到 5，仍高于目标 4。
	mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
	assertPhase(t, c, "p1b", PhaseDeleted)
	if st := c.Status(); st.Existing != 5 {
		t.Fatalf("确认删除后 Existing = %d，期望 5", st.Existing)
	}

	// 7. 剩余缺口 1 已被在途准备的 p2b 占用，不新增候选。
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("缺口已被流水线占用，Plan = %v，期望空", got)
	}

	// 8. P2 主副切换：p2c 成为新主，卷世代 1 -> 2。
	mustApply(t, c, SwitchoverEvent{Partition: "P2", NewPrimary: "p2c"})
	if r, _ := c.Replica("p2c"); !r.Primary || r.VolumeGeneration != 2 {
		t.Fatalf("切换后 p2c = %+v，期望主副本且世代 2", r)
	}
	if r, _ := c.Replica("p2a"); r.Primary {
		t.Fatal("切换后 p2a 不应仍是主副本")
	}
	// p2b 不是新主，世代不变，在途准备保持有效。
	assertPhase(t, c, "p2b", PhasePreparing)
	if st := c.Status(); st.InFlight != 1 || st.Pipeline != 1 {
		t.Fatalf("切换后状态 = %+v，期望 InFlight=1 Pipeline=1", st)
	}

	// 9. 构造“迟到回执”：直接把主从 p2c 切到 p2b。p2b 成为新主，
	//    卷世代 1 -> 2，其旧世代 1 的在途准备随之失效、预算释放；
	//    p2a 未参与切换，世代保持 1。
	mustApply(t, c, SwitchoverEvent{Partition: "P2", NewPrimary: "p2b"})
	if r, _ := c.Replica("p2b"); !r.Primary || r.VolumeGeneration != 2 {
		t.Fatalf("切换后 p2b = %+v，期望主副本且世代 2", r)
	}
	assertPhase(t, c, "p2b", PhaseActive)
	if st := c.Status(); st.InFlight != 0 || st.Pipeline != 0 {
		t.Fatalf("在途准备作废后状态 = %+v，期望 InFlight=0 Pipeline=0", st)
	}

	// 10. p2b 旧世代 1 的迟到回执：世代不匹配，拒绝且不改变任何状态。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p2b", Partition: "P2", VolumeGeneration: 1})
	if c.StaleReceipts() != 1 {
		t.Fatalf("StaleReceipts = %d，期望 1", c.StaleReceipts())
	}
	assertPhase(t, c, "p2b", PhaseActive)
	// 只有已确认迁移的 p1b 卷进入保留池，被拒回执不产生保留卷。
	if vols := c.RetainedVolumes(); len(vols) != 1 || vols[0].Replica != "p1b" {
		t.Fatalf("保留卷 = %+v，期望仅 p1b", vols)
	}

	// 11. 重新规划：现存 5、目标 4，还需移除 1 个。此时 P2 机架为
	//     {p2a@R1, p2b@R2, p2c@R1}，移除 p2a/p2c 后幸存者仍占 R1、R2 两机架，
	//     安全；非主的 p2a 先被选中（p2b 现在是主）。
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Kind != ActionPrepare || actions[0].Replica != "p2a" {
		t.Fatalf("重新规划后期望准备 p2a，实际 %#v", actions)
	}
	if actions[0].VolumeGeneration != 1 {
		t.Fatalf("p2a 准备世代 = %d，期望 1", actions[0].VolumeGeneration)
	}

	// 12. p2a 在预备期间被跨机架重新调度 R1 -> R3：在途动作保留，
	//     机架安全按新分配即时重新核算。
	mustApply(t, c, ReplicaRackMoveEvent{Replica: "p2a", NewRack: "R3"})
	assertPhase(t, c, "p2a", PhasePreparing)
	// P2 现在为 p2b@R2、p2c@R1、p2a@R3，重新占满 3 个机架。
	if st := c.Status(); st.PartitionRacks["P2"] != 3 || st.InFlight != 1 {
		t.Fatalf("回迁后状态 = %+v，期望 P2 机架 3、InFlight=1", st)
	}

	// 13. 世代仍为 1 的有效回执到达 -> Prepared -> Delete -> 确认，安全收敛。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p2a", Partition: "P2", VolumeGeneration: 1})
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Kind != ActionDelete || actions[0].Replica != "p2a" {
		t.Fatalf("期望发出 p2a 的 Delete，实际 %#v", actions)
	}
	mustApply(t, c, DeleteAckEvent{Replica: "p2a"})
	if st := c.Status(); st.Existing != 4 || st.Pipeline != 0 {
		t.Fatalf("收敛后状态 = %+v，期望 Existing=4 Pipeline=0", st)
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("到达目标后 Plan = %v，期望空", got)
	}

	// 14. 目标回升到 6：已确认迁移的卷必须保留，等待重新挂接。
	mustApply(t, c, ScaleTargetEvent{Target: 6})
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("回升后无在途候选可撤销，Plan = %v，期望空", got)
	}
	// P1 现存 p1a@R1、p1c@R3，新副本 p1d 放到空出的 R2；
	// P2 现存 p2b@R2、p2c@R1，新副本 p2d 放到空出的 R3。
	// 这样两个分区都恢复到 3 机架分布。
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p1d", Partition: "P1", Rack: "R2", VolumeGeneration: 2, Phase: PhaseActive,
	}})
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p2d", Partition: "P2", Rack: "R3", VolumeGeneration: 2, Phase: PhaseActive,
	}})
	mustApply(t, c, AttachVolumeEvent{RetainedReplica: "p1b", NewReplica: "p1d"})
	// p2a 的迁移在重调度到 R3 后才确认，保留卷记录确认时刻的机架与世代。
	mustApply(t, c, AttachVolumeEvent{RetainedReplica: "p2a", NewReplica: "p2d"})

	retained := c.RetainedVolumes()
	if len(retained) != 2 {
		t.Fatalf("保留卷数量 = %d，期望 2：%+v", len(retained), retained)
	}
	want := map[ReplicaID]MigratedVolume{
		"p1b": {Replica: "p1b", Partition: "P1", FromRack: "R2", VolumeGeneration: 1, AttachedTo: "p1d"},
		"p2a": {Replica: "p2a", Partition: "P2", FromRack: "R3", VolumeGeneration: 1, AttachedTo: "p2d"},
	}
	for _, m := range retained {
		wm, ok := want[m.Replica]
		if !ok || m != wm {
			t.Fatalf("保留卷 %+v 与期望 %+v 不符", m, wm)
		}
	}

	// 15. 最终状态稳定：现存 6、无在途动作、机架分布满足安全约束。
	st := c.Status()
	if st.Existing != 6 || st.InFlight != 0 || st.StaleReceipts != 1 {
		t.Fatalf("最终状态 = %+v，期望 Existing=6 InFlight=0 StaleReceipts=1", st)
	}
	if st.PartitionRacks["P1"] != 3 || st.PartitionRacks["P2"] != 3 {
		t.Fatalf("最终机架分布 P1=%d P2=%d，期望均为 3", st.PartitionRacks["P1"], st.PartitionRacks["P2"])
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("稳定状态 Plan = %v，期望空", got)
	}
}
