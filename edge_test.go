package statefulscaledown

import "testing"

// TestMixedBatchDeleteThenPrepare 验证单次 Plan 可以在同一批中先发出
// Delete（已确认迁移的候选）再发出 Prepare（新候选），且全程受预算约束。
func TestMixedBatchDeleteThenPrepare(t *testing.T) {
	// 机架下限放宽到 1 以隔离“同批混合动作”行为。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 4, 4)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	// need=2：MinRack=1 下 P1 的两个非主副本均安全，首批 p1b、p1c 入队，
	// 预算占用 2/4。
	first := c.Plan()
	if got, want := actionReplicas(first), []ReplicaID{"p1b", "p1c"}; !equalIDs(got, want) {
		t.Fatalf("首批准备 = %v，期望 %v", got, want)
	}

	// p1b 迁移确认成为 Prepared（在途降到 1），此时流水线仍等于 need=2。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})

	// 接入一个新副本：现存升到 7、need 升到 3，而流水线只有 2，
	// 缺口重新打开；下一批因此同时包含 p1b 的 Delete 与一个新 Prepare。
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p1e", Partition: "P1", Rack: "R1", VolumeGeneration: 1, Phase: PhaseActive,
	}})
	batch := c.Plan()
	if len(batch) != 2 {
		t.Fatalf("混合批动作数 = %d，期望 2：%#v", len(batch), batch)
	}
	if batch[0].Kind != ActionDelete || batch[0].Replica != "p1b" {
		t.Fatalf("批内首个动作应为 p1b 的 Delete，实际 %#v", batch[0])
	}
	// 新接入的非主副本 p1e 按 ID 排序先于 P2 的候选，且 MinRack=1 下安全。
	if batch[1].Kind != ActionPrepare || batch[1].Replica != "p1e" {
		t.Fatalf("批内第二个动作应为 p1e 的 Prepare，实际 %#v", batch[1])
	}
	if c.Status().InFlight != 3 {
		t.Fatalf("批后在途 = %d，期望 3（p1c/p1e 准备 + p1b 删除）", c.Status().InFlight)
	}
	// 预算上限不可突破的补充断言：预算为 1 时，首批只能入队 1 个准备；
	// 其回执腾出的名额被同批 Delete 占满，新准备必须等下一轮。
	c2, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 4, 1)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c2)
	c2.Plan() // 仅 p1b 入队，预算 1 占满
	mustApply(t, c2, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	mustApply(t, c2, ReplicaAddedEvent{Replica: Replica{
		ID: "p1e", Partition: "P1", Rack: "R1", VolumeGeneration: 1, Phase: PhaseActive,
	}})
	b2 := c2.Plan()
	if len(b2) != 1 || b2[0].Kind != ActionDelete || b2[0].Replica != "p1b" {
		t.Fatalf("预算 1 时同批应只发 Delete，实际 %#v", b2)
	}
	if c2.Status().InFlight != 1 {
		t.Fatalf("预算 1 时在途 = %d，期望 1", c2.Status().InFlight)
	}
	// 下一轮预算仍被在途 Delete 占满，依旧不能发新准备。
	if got := c2.Plan(); len(got) != 0 {
		t.Fatalf("预算 1 被 Delete 占满时 Plan = %v，期望空", got)
	}
}

// TestLateReceiptAfterScaleUpCancellation 验证目标回升撤销在途准备后，
// 对应副本的迟到迁移回执被识别为 stale，且不产生保留卷。
func TestLateReceiptAfterScaleUpCancellation(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 2, 5)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // p1b、p1c、p2b、p2c 全部 Preparing

	// 目标回升，所有未确认准备被撤销。
	mustApply(t, c, ScaleTargetEvent{Target: 6})
	c.Plan()
	assertPhase(t, c, "p1c", PhaseActive)

	// 集群里已经没有 p1c 的在途准备：迟到回执只能拒绝。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 1})
	if c.StaleReceipts() != 1 {
		t.Fatalf("撤销后迟到回执 StaleReceipts = %d，期望 1", c.StaleReceipts())
	}
	assertPhase(t, c, "p1c", PhaseActive)
	if len(c.RetainedVolumes()) != 0 {
		t.Fatalf("被拒回执不应产生保留卷，实际 %+v", c.RetainedVolumes())
	}
}

// TestScaleUpCancelsPreparedButRetainsVolume 验证目标回升时已 Prepared
// （迁移已确认、删除尚未发起）的候选被取消删除、副本回到 Active，
// 而其已迁移卷必须保留在保留池中并可重新挂接。
func TestScaleUpCancelsPreparedButRetainsVolume(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 2, 5)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // 四个非主副本 Preparing

	// 仅确认 p1c 的迁移，且不发起 Delete（目标随即回升）。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 1})
	assertPhase(t, c, "p1c", PhasePrepared)

	mustApply(t, c, ScaleTargetEvent{Target: 6})
	c.Plan()

	// p1c 删除被取消、回到 Active；卷保留。
	assertPhase(t, c, "p1c", PhaseActive)
	// 其余 Preparing 候选同样回到 Active。
	assertPhase(t, c, "p1b", PhaseActive)
	assertPhase(t, c, "p2b", PhaseActive)
	if c.Status().Pipeline != 0 {
		t.Fatalf("回升后流水线应为空，实际 %d", c.Status().Pipeline)
	}
	vols := c.RetainedVolumes()
	if len(vols) != 1 || vols[0].Replica != "p1c" {
		t.Fatalf("保留卷 = %+v，期望仅 p1c 的卷", vols)
	}

	// 保留卷可挂接到回升扩容的新副本。
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p3d", Partition: "P1", Rack: "R3", VolumeGeneration: 2, Phase: PhaseActive,
	}})
	mustApply(t, c, AttachVolumeEvent{RetainedReplica: "p1c", NewReplica: "p3d"})
	if c.RetainedVolumes()[0].AttachedTo != "p3d" {
		t.Fatalf("挂接后保留卷 = %+v", c.RetainedVolumes())
	}
}

// TestDeletePhaseBudgetExhaustionBreak 验证删除阶段在预算耗尽时停止发
// Delete，但不阻断后续准备阶段对剩余预算的使用（break 而非 return）。
func TestDeletePhaseBudgetExhaustionBreak(t *testing.T) {
	// 预算 1：一次只能有一个在途动作。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 2, 1)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // 仅 p1b 入队
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	// 预算空闲，Delete 发出并占满预算。
	batch := c.Plan()
	if len(batch) != 1 || batch[0].Kind != ActionDelete || batch[0].Replica != "p1b" {
		t.Fatalf("期望 p1b 的 Delete，实际 %#v", batch)
	}
	// 预算被在途 Delete 占满：无新动作。
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("预算占满时 Plan = %v，期望空", got)
	}
	// 删除确认释放预算后，下一个候选 p1c 可以入队。
	mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
	next := c.Plan()
	if len(next) != 1 || next[0].Kind != ActionPrepare || next[0].Replica != "p1c" {
		t.Fatalf("预算释放后期望准备 p1c，实际 %#v", next)
	}
}

// TestMultiplePreparedDeletesThrottledByBudget 验证多个 Prepared 候选同时
// 存在时，Delete 发出数量严格受预算限制，剩余候选下一轮再发。
func TestMultiplePreparedDeletesThrottledByBudget(t *testing.T) {
	// 预算 2，机架下限放宽：首批两个准备，回执后两个候选都处于 Prepared。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 4, 2)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // p1b、p1c Preparing
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 1})

	// 预算 2 空闲，两个 Delete 同批发出并占满预算。
	batch := c.Plan()
	if got, want := actionReplicas(batch), []ReplicaID{"p1b", "p1c"}; !equalIDs(got, want) {
		t.Fatalf("期望两个 Delete，实际 %v", got)
	}
	for _, a := range batch {
		if a.Kind != ActionDelete {
			t.Fatalf("期望全部为 Delete，实际 %#v", a)
		}
	}
	if c.Status().InFlight != 2 {
		t.Fatalf("在途 = %d，期望 2", c.Status().InFlight)
	}

	// 把预算压到 1，并再制造一个 Prepared 候选：删除阶段只能发出 1 个
	// Delete，另一个候选保留在 Prepared，等待预算释放。
	mustApply(t, c, BudgetEvent{Budget: 1})
	mustApply(t, c, DeleteAckEvent{Replica: "p1b"}) // 释放一个名额
	mustApply(t, c, DeleteAckEvent{Replica: "p1c"})
	// 现存 4 已达目标，调低目标制造新缺口并准备 p2b。
	mustApply(t, c, ScaleTargetEvent{Target: 3})
	prep := c.Plan()
	if len(prep) != 1 || prep[0].Replica != "p2b" {
		t.Fatalf("期望准备 p2b，实际 %#v", prep)
	}
	mustApply(t, c, MigrationReceiptEvent{Replica: "p2b", Partition: "P2", VolumeGeneration: 1})
	// 此时仅 p2b 一个 Prepared；预算 1 下发 Delete 后占满。
	one := c.Plan()
	if len(one) != 1 || one[0].Kind != ActionDelete || one[0].Replica != "p2b" {
		t.Fatalf("期望 p2b 的 Delete，实际 %#v", one)
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("预算 1 占满时 Plan = %v，期望空", got)
	}
}

// TestDeleteBreakWithTwoPreparedAndTightBudget 专门覆盖删除阶段的
// break 分支：两个候选同时处于 Prepared，而预算只允许发出一个 Delete。
func TestDeleteBreakWithTwoPreparedAndTightBudget(t *testing.T) {
	// 先用预算 2 让两个候选走完准备与回执，再把预算压到 1。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 4, 2)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // p1b、p1c Preparing
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 1})
	assertPhase(t, c, "p1b", PhasePrepared)
	assertPhase(t, c, "p1c", PhasePrepared)

	// 预算压到 1：删除阶段发出 p1b 的 Delete 后立即触顶 break，
	// p1c 保留在 Prepared；准备阶段同样因预算已满不发新动作。
	mustApply(t, c, BudgetEvent{Budget: 1})
	batch := c.Plan()
	if len(batch) != 1 || batch[0].Kind != ActionDelete || batch[0].Replica != "p1b" {
		t.Fatalf("预算 1 时期望仅 p1b 的 Delete，实际 %#v", batch)
	}
	assertPhase(t, c, "p1b", PhaseDeletePending)
	assertPhase(t, c, "p1c", PhasePrepared)
	if c.Status().InFlight != 1 {
		t.Fatalf("在途 = %d，期望 1", c.Status().InFlight)
	}

	// p1b 删除确认释放名额后，p1c 的 Delete 才能发出。
	mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
	next := c.Plan()
	if len(next) != 1 || next[0].Kind != ActionDelete || next[0].Replica != "p1c" {
		t.Fatalf("名额释放后期望 p1c 的 Delete，实际 %#v", next)
	}
}

// TestProgressValidationAndAccessors 覆盖进度越界事件、未知副本查询与
// 配置访问器。
func TestProgressValidationAndAccessors(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	if err := c.ApplyEvent(ProgressEvent{Replica: "p1a", Progress: -1}); err == nil {
		t.Fatal("负进度应报错")
	}
	if err := c.ApplyEvent(ProgressEvent{Replica: "p1a", Progress: 101}); err == nil {
		t.Fatal("超过 100 的进度应报错")
	}
	// 合法边界值 0、100 被接受。
	mustApply(t, c, ProgressEvent{Replica: "p1a", Progress: 0})
	mustApply(t, c, ProgressEvent{Replica: "p1a", Progress: 100})
	if r, _ := c.Replica("p1a"); r.Progress != 100 {
		t.Fatalf("p1a 进度 = %d，期望 100", r.Progress)
	}

	if _, ok := c.Replica("ghost"); ok {
		t.Fatal("未知副本查询应返回 ok=false")
	}
	if _, ok := c.Phase("ghost"); ok {
		t.Fatal("未知副本阶段查询应返回 ok=false")
	}
	if c.Target() != 4 || c.Budget() != 3 {
		t.Fatalf("访问器 Target=%d Budget=%d，期望 4/3", c.Target(), c.Budget())
	}
	mustApply(t, c, ScaleTargetEvent{Target: 5})
	mustApply(t, c, BudgetEvent{Budget: 7})
	if c.Target() != 5 || c.Budget() != 7 {
		t.Fatalf("变更后 Target=%d Budget=%d，期望 5/7", c.Target(), c.Budget())
	}
}

// TestEventErrorPaths 覆盖事件处理的错误分支，保证非法输入不会污染状态。
func TestEventErrorPaths(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	// 重复接入副本。
	if err := c.AddReplica(Replica{ID: "p1a", Partition: "P1", Phase: PhaseActive}); err == nil {
		t.Fatal("重复副本 ID 应报错")
	}
	// 空 ID。
	if err := c.AddReplica(Replica{ID: ""}); err == nil {
		t.Fatal("空副本 ID 应报错")
	}
	// 新副本必须是 Active。
	if err := c.AddReplica(Replica{ID: "x", Phase: PhasePreparing}); err == nil {
		t.Fatal("非 Active 的新副本应报错")
	}

	// 主副切换：未知副本、分区不匹配。
	if err := c.ApplyEvent(SwitchoverEvent{Partition: "P1", NewPrimary: "ghost"}); err == nil {
		t.Fatal("切换到未知副本应报错")
	}
	if err := c.ApplyEvent(SwitchoverEvent{Partition: "P2", NewPrimary: "p1a"}); err == nil {
		t.Fatal("分区与副本归属不符的切换应报错")
	}

	// 机架迁移：未知副本。
	if err := c.ApplyEvent(ReplicaRackMoveEvent{Replica: "ghost", NewRack: "R9"}); err == nil {
		t.Fatal("未知副本的机架迁移应报错")
	}

	// 挂接保留卷：保留卷不存在、新副本未知、分区不符。
	if err := c.ApplyEvent(AttachVolumeEvent{RetainedReplica: "ghost", NewReplica: "p1a"}); err == nil {
		t.Fatal("不存在的保留卷挂接应报错")
	}
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p9d", Partition: "P9", Rack: "R1", VolumeGeneration: 1, Phase: PhaseActive,
	}})
	// 先制造一个真实保留卷：p1b 准备 -> 回执 -> 删除。
	c.Plan()
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	for _, a := range c.Plan() {
		if a.Kind == ActionDelete && a.Replica == "p1b" {
			mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
		}
	}
	if err := c.ApplyEvent(AttachVolumeEvent{RetainedReplica: "p1b", NewReplica: "ghost"}); err == nil {
		t.Fatal("挂接到未知新副本应报错")
	}
	if err := c.ApplyEvent(AttachVolumeEvent{RetainedReplica: "p1b", NewReplica: "p9d"}); err == nil {
		t.Fatal("分区不符的挂接应报错")
	}
	// 合法挂接成功，保留卷状态被更新。
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p1d", Partition: "P1", Rack: "R2", VolumeGeneration: 2, Phase: PhaseActive,
	}})
	mustApply(t, c, AttachVolumeEvent{RetainedReplica: "p1b", NewReplica: "p1d"})
	if c.RetainedVolumes()[0].AttachedTo != "p1d" {
		t.Fatalf("挂接后保留卷 = %+v", c.RetainedVolumes())
	}
}

// TestRackMoveOnDeletedReplicaRejected 验证已删除副本不能再被重新调度。
func TestRackMoveOnDeletedReplicaRejected(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan()
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	for _, a := range c.Plan() {
		if a.Kind == ActionDelete && a.Replica == "p1b" {
			mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
		}
	}
	if err := c.ApplyEvent(ReplicaRackMoveEvent{Replica: "p1b", NewRack: "R9"}); err == nil {
		t.Fatal("已删除副本的机架迁移应报错")
	}
}

// TestSwitchoverToDeletedReplicaRejected 验证不能把主切换到已删除副本。
func TestSwitchoverToDeletedReplicaRejected(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan()
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	for _, a := range c.Plan() {
		if a.Kind == ActionDelete && a.Replica == "p1b" {
			mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
		}
	}
	if err := c.ApplyEvent(SwitchoverEvent{Partition: "P1", NewPrimary: "p1b"}); err == nil {
		t.Fatal("切换到已删除副本应报错")
	}
}
