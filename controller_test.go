package statefulscaledown

import "testing"

// TestHappyPathScaleDown 验证完整缩容流程：准备 -> 回执 -> 删除 -> 确认，
// 以及预备/删除在途副本在确认前始终计入现存副本。
func TestHappyPathScaleDown(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	// 每个分区在已有一个候选后，第二个候选会让幸存机架降到 1，被机架下限
	// 阻止；因此首批是两个分区各一个：p1b、p2b。
	actions := c.Plan()
	if got, want := actionReplicas(actions), []ReplicaID{"p1b", "p2b"}; !equalIDs(got, want) {
		t.Fatalf("首批准备 = %v，期望 %v", got, want)
	}
	assertPhase(t, c, "p1b", PhasePreparing)
	assertPhase(t, c, "p2b", PhasePreparing)
	if c.Status().Existing != 6 {
		t.Fatal("预备阶段副本必须仍算现存")
	}

	// 先确认 p1b，下一批只能发出它的 Delete（p2b 还在 Preparing）。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Kind != ActionDelete || actions[0].Replica != "p1b" {
		t.Fatalf("期望 p1b 的 Delete，实际 %#v", actions)
	}
	assertPhase(t, c, "p1b", PhaseDeletePending)
	if c.Status().Existing != 6 {
		t.Fatal("删除确认前副本仍算现存")
	}

	mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
	if c.Status().Existing != 5 {
		t.Fatalf("删除确认后现存 = %d，期望 5", c.Status().Existing)
	}
	assertPhase(t, c, "p1b", PhaseDeleted)

	// p2b 回执 -> Delete -> 确认，到达目标 4。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p2b", Partition: "P2", VolumeGeneration: 1})
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Replica != "p2b" || actions[0].Kind != ActionDelete {
		t.Fatalf("期望 p2b 的 Delete，实际 %#v", actions)
	}
	mustApply(t, c, DeleteAckEvent{Replica: "p2b"})
	if st := c.Status(); st.Existing != 4 || st.Pipeline != 0 {
		t.Fatalf("收敛状态 = %+v，期望 Existing=4 Pipeline=0", st)
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("到达目标后不应再有动作，实际 %v", got)
	}
	if len(c.RetainedVolumes()) != 2 {
		t.Fatalf("已迁移卷应全部保留，实际 %+v", c.RetainedVolumes())
	}
}

// TestBudgetCountsUnconfirmedActions 验证已经发出但未确认的动作计入预算：
// 预算为 2 时，两个在途 Prepare 会阻塞后续准备；回执腾名额后删除优先，
// 预算调大才能继续推进。
func TestBudgetCountsUnconfirmedActions(t *testing.T) {
	// 机架下限放宽，隔离“预算”这一约束：MinRack=1 时 p1b、p1c 可连续入队。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 1, 2)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	actions := c.Plan()
	if len(actions) != 2 {
		t.Fatalf("预算 2 时首批动作数 = %d，期望 2", len(actions))
	}
	if got, want := actionReplicas(actions), []ReplicaID{"p1b", "p1c"}; !equalIDs(got, want) {
		t.Fatalf("首批准备 = %v，期望 %v", got, want)
	}
	if c.Status().InFlight != 2 {
		t.Fatalf("在途动作 = %d，期望 2", c.Status().InFlight)
	}
	// 预算占满：即使仍有 3 个移除缺口，也不能再发动作。
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("预算占满时 Plan = %v，期望空", got)
	}

	// 一个回执把 Prepare 在途换成无在途的 Prepared，腾出 1 个名额，
	// 下一批先把 Delete 发出（删除优先），预算再次占满。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Kind != ActionDelete || actions[0].Replica != "p1b" {
		t.Fatalf("期望 p1b 的 Delete，实际 %#v", actions)
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("预算再次占满，Plan = %v，期望空", got)
	}

	// 预算调大后，下一批可以继续推进：P2 的两个非主副本 p2b、p2c
	// 在 MinRack=1 下均安全，连续入队（在途总数 4，仍在预算 5 内）。
	mustApply(t, c, BudgetEvent{Budget: 5})
	actions = c.Plan()
	if got, want := actionReplicas(actions), []ReplicaID{"p2b", "p2c"}; !equalIDs(got, want) {
		t.Fatalf("扩容预算后准备 = %v，期望 %v", got, want)
	}
	if c.Status().InFlight != 4 {
		t.Fatalf("在途动作 = %d，期望 4（p1c/p2b/p2c 准备 + p1b 删除）", c.Status().InFlight)
	}
}

// TestZeroBudgetBlocksEverything 验证预算为 0 时不发出任何动作，
// 调大预算后控制器才能推进。
func TestZeroBudgetBlocksEverything(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 0)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("预算 0 时 Plan = %v，期望空", got)
	}
	mustApply(t, c, BudgetEvent{Budget: 2})
	actions := c.Plan()
	if len(actions) != 2 {
		t.Fatalf("预算恢复后动作数 = %d，期望 2", len(actions))
	}
}

// TestRackSafetyBlocksPrepare 验证机架故障域约束：
// 当某个分区的候选若被移除会导致幸存机架数低于下限时，准备动作被阻止，
// 机架恢复后控制器自动继续；同时验证在途候选不会被错误当作幸存者。
func TestRackSafetyBlocksPrepare(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 5)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	// P2 的 p2c 被压到 R1：P2 = {p2a@R1, p2b@R2, p2c@R1}。
	// 首批：P1 选 p1b（之后 p1c 因幸存机架仅剩 1 被阻止），
	// P2 选 p2c（移除后幸存者 p2a@R1、p2b@R2 仍占 2 机架），
	// 而 p2b 移除后幸存者只剩 R1，被阻止。
	mustApply(t, c, ReplicaRackMoveEvent{Replica: "p2c", NewRack: "R1"})
	actions := c.Plan()
	if got, want := actionReplicas(actions), []ReplicaID{"p1b", "p2c"}; !equalIDs(got, want) {
		t.Fatalf("首批准备 = %v，期望 %v", got, want)
	}

	// 在途候选不被当作幸存者：若把 p2b 也移到 R1，P2 塌缩到单机架，
	// 任何新的准备都必须被阻止（已在途的 p2c 不取消）。
	mustApply(t, c, ReplicaRackMoveEvent{Replica: "p2b", NewRack: "R1"})
	if st := c.Status(); st.PartitionRacks["P2"] != 1 {
		t.Fatalf("P2 塌缩后机架数 = %d，期望 1", st.PartitionRacks["P2"])
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("单机架分区不允许新增准备，Plan = %v，期望空", got)
	}
	assertPhase(t, c, "p2c", PhasePreparing)

	// 机架恢复：p2b 回到 R2 后，P2 重新占 2 个机架；缺口已被在途的
	// p2c 占满，不新增候选，但在途流水线可以继续正常推进。
	mustApply(t, c, ReplicaRackMoveEvent{Replica: "p2b", NewRack: "R2"})
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("缺口已被流水线占用，Plan = %v，期望空", got)
	}

	// 走完 p1b、p2c 的确认与删除，现存到达目标 4。
	for _, id := range []ReplicaID{"p1b", "p2c"} {
		mustApply(t, c, MigrationReceiptEvent{Replica: id, Partition: c.replicas[id].Partition, VolumeGeneration: 1})
	}
	for _, a := range c.Plan() {
		if a.Kind != ActionDelete {
			t.Fatalf("期望仅 Delete 动作，实际 %#v", a)
		}
	}
	mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
	mustApply(t, c, DeleteAckEvent{Replica: "p2c"})
	if st := c.Status(); st.Existing != 4 {
		t.Fatalf("现存 = %d，期望 4", st.Existing)
	}

	// 新的缩容目标 3：此时 P2 仅剩 p2a@R1、p2b@R2 两个副本，
	// 在 MinDistinctRacks=2 下移除任何一个都会只剩单机架，安全下限
	// 优先于目标，控制器必须拒绝继续缩容。
	mustApply(t, c, ScaleTargetEvent{Target: 3})
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("触及机架安全下限后 Plan = %v，期望空", got)
	}

	// 调度器在新机架 R3 补入 p2d 后，非主副本 p2b 的幸存者为 p2a@R1、
	// p2d@R3，重新满足 2 机架约束；按非主优先策略选中 p2b。
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p2d", Partition: "P2", Rack: "R3", VolumeGeneration: 1, Phase: PhaseActive,
	}})
	actions = c.Plan()
	if len(actions) != 1 || actions[0].Kind != ActionPrepare || actions[0].Replica != "p2b" {
		t.Fatalf("新机架补入后期望准备 p2b，实际 %#v", actions)
	}
}

// TestMinReplicasFloor 验证每分区最少副本数约束优先于目标：
// 目标再低，也不能把某个分区删到低于 MinReplicasPerPartition。
func TestMinReplicasFloor(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 2}, 0, 5)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	// 目标 0 但每个分区必须保留 2 个现存副本：流水线最多装 1 个/分区
	// （在途候选不被当作幸存者，第二个候选会让幸存数降到 1，低于下限）。
	actions := c.Plan()
	if got, want := actionReplicas(actions), []ReplicaID{"p1b", "p2b"}; !equalIDs(got, want) {
		t.Fatalf("首批准备 = %v，期望 %v", got, want)
	}
	// 全部确认并删除后，再次规划也不能动剩余副本（每分区只剩 2 个）。
	for _, id := range []ReplicaID{"p1b", "p2b"} {
		mustApply(t, c, MigrationReceiptEvent{Replica: id, Partition: c.replicas[id].Partition, VolumeGeneration: 1})
	}
	for _, a := range c.Plan() {
		if a.Kind != ActionDelete {
			t.Fatalf("期望仅 Delete，实际 %#v", a)
		}
	}
	for _, id := range []ReplicaID{"p1b", "p2b"} {
		mustApply(t, c, DeleteAckEvent{Replica: id})
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("触及每分区最少副本下限后 Plan = %v，期望空", got)
	}
	st := c.Status()
	if st.Existing != 4 || st.PartitionReplicaCount["P1"] != 2 || st.PartitionReplicaCount["P2"] != 2 {
		t.Fatalf("安全下限状态 = %+v，期望两分区各剩 2 个", st)
	}
}

// TestStaleReceiptGenerationMismatch 验证回执只能对应原卷世代：
// 世代推进后的迟到回执、未知副本回执、重复回执都被拒绝并计数。
func TestStaleReceiptGenerationMismatch(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // p1b、p2b 进入 Preparing（世代 1）

	// 1. 错误世代的回执（候选仍在等待世代 1 的回执）。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 99})
	if c.StaleReceipts() != 1 {
		t.Fatalf("错误世代回执 StaleReceipts = %d，期望 1", c.StaleReceipts())
	}
	assertPhase(t, c, "p1b", PhasePreparing)

	// 2. 未知副本回执。
	mustApply(t, c, MigrationReceiptEvent{Replica: "ghost", Partition: "P1", VolumeGeneration: 1})
	if c.StaleReceipts() != 2 {
		t.Fatal("未知副本回执应计入 stale")
	}

	// 3. 正确世代回执正常确认。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	assertPhase(t, c, "p1b", PhasePrepared)

	// 4. 重复回执：候选已不在 Preparing，拒绝。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	if c.StaleReceipts() != 3 {
		t.Fatal("重复回执应计入 stale")
	}
	assertPhase(t, c, "p1b", PhasePrepared)

	// 5. 分区不匹配的回执（p2b 属于 P2，却声称来自 P1）。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p2b", Partition: "P1", VolumeGeneration: 1})
	if c.StaleReceipts() != 4 {
		t.Fatal("分区不匹配回执应计入 stale")
	}
	assertPhase(t, c, "p2b", PhasePreparing)
}

// TestSwitchoverInvalidatesInflightPrepare 验证主副切换推进卷世代并
// 作废旧世代的在途准备；新世代的准备与回执需要重新发起后才有效。
func TestSwitchoverInvalidatesInflightPrepare(t *testing.T) {
	// MinDistinctRacks=1、目标 2、预算 5：流水线可容纳全部 4 个非主副本。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 2, 5)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // p1b、p1c、p2b、p2c 全部 Preparing

	// 第一次切换：p1c 成为新主，世代 1 -> 2，其旧世代在途准备作废。
	mustApply(t, c, SwitchoverEvent{Partition: "P1", NewPrimary: "p1c"})
	assertPhase(t, c, "p1c", PhaseActive)
	if r, _ := c.Replica("p1c"); !r.Primary || r.VolumeGeneration != 2 {
		t.Fatalf("p1c = %+v，期望主副本且世代 2", r)
	}
	// p1b 未参与切换，在途准备不受影响。
	assertPhase(t, c, "p1b", PhasePreparing)

	// 旧世代 1 的迟到回执被拒绝。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 1})
	if c.StaleReceipts() != 1 {
		t.Fatal("旧世代迟到回执应被拒绝")
	}

	// 第二次切换：主交给 p1a，p1c 回到非主角色但世代保持 2。
	mustApply(t, c, SwitchoverEvent{Partition: "P1", NewPrimary: "p1a"})
	if r, _ := c.Replica("p1c"); r.Primary || r.VolumeGeneration != 2 {
		t.Fatalf("二次切换后 p1c = %+v，期望非主且世代仍为 2", r)
	}

	// 重新规划：流水线仅剩 1 个名额，p1c 以非主身份重新进入预备，
	// 动作快照的必须是新世代 2。
	actions := c.Plan()
	if len(actions) != 1 || actions[0].Replica != "p1c" || actions[0].Kind != ActionPrepare {
		t.Fatalf("期望 p1c 重新准备，实际 %#v", actions)
	}
	if actions[0].VolumeGeneration != 2 {
		t.Fatalf("p1c 重新准备世代 = %d，期望 2", actions[0].VolumeGeneration)
	}

	// 世代 1 的迟到回执仍然 stale；世代 2 回执有效。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 1})
	if c.StaleReceipts() != 2 {
		t.Fatal("旧世代迟到回执应再次被拒绝")
	}
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1c", Partition: "P1", VolumeGeneration: 2})
	assertPhase(t, c, "p1c", PhasePrepared)
}

// TestScaleTargetRiseRetainsMigratedVolumes 验证目标回升时：
// 在途准备被撤销、已 Prepared 的删除被取消但卷保留、在途删除无法撤回。
func TestScaleTargetRiseRetainsMigratedVolumes(t *testing.T) {
	// 机架下限放宽到 1，使每个分区最多可移除 2 个副本（保留主副本）。
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 2, 5)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	c.Plan() // p1b、p1c、p2b、p2c 进入 Preparing（need=4，预算 5）

	// p1b 拿到回执成为 Prepared（卷已迁移，须保留）。
	mustApply(t, c, MigrationReceiptEvent{Replica: "p1b", Partition: "P1", VolumeGeneration: 1})
	// 发起 p1b 的 Delete，使它处于 DeletePending（无法撤回）。
	actions := c.Plan()
	var deleting ReplicaID
	for _, a := range actions {
		if a.Kind == ActionDelete {
			deleting = a.Replica
		}
	}
	if deleting != "p1b" {
		t.Fatalf("期望 p1b 进入 DeletePending，动作 = %#v", actions)
	}

	// 目标回升到 6。
	mustApply(t, c, ScaleTargetEvent{Target: 6})
	c.Plan()

	// p1b 删除在途：阶段不变，确认后才消失。
	assertPhase(t, c, "p1b", PhaseDeletePending)
	// p1c、p2b、p2c 仍在 Preparing：准备未确认，全部撤销并释放预算。
	for _, id := range []ReplicaID{"p1c", "p2b", "p2c"} {
		assertPhase(t, c, id, PhaseActive)
	}
	if c.Status().InFlight != 1 {
		t.Fatalf("回升后在途动作 = %d，期望仅 p1b 的 Delete=1", c.Status().InFlight)
	}

	// p1b 删除确认，其迁移卷仍在保留池中。
	mustApply(t, c, DeleteAckEvent{Replica: "p1b"})
	retained := c.RetainedVolumes()
	if len(retained) != 1 || retained[0].Replica != "p1b" {
		t.Fatalf("回升后保留卷 = %+v，期望仅 p1b 的卷", retained)
	}
	if c.Status().Existing != 5 {
		t.Fatalf("现存 = %d，期望 5", c.Status().Existing)
	}

	// 新副本接入并挂接保留卷。
	mustApply(t, c, ReplicaAddedEvent{Replica: Replica{
		ID: "p1d", Partition: "P1", Rack: "R2", VolumeGeneration: 2, Phase: PhaseActive,
	}})
	mustApply(t, c, AttachVolumeEvent{RetainedReplica: "p1b", NewReplica: "p1d"})
	if c.RetainedVolumes()[0].AttachedTo != "p1d" {
		t.Fatalf("挂接后保留卷 = %+v", c.RetainedVolumes())
	}
	// 重复挂接被拒绝。
	if err := c.ApplyEvent(AttachVolumeEvent{RetainedReplica: "p1b", NewReplica: "p1d"}); err == nil {
		t.Fatal("重复挂接应当报错")
	}
}

// TestPlanIdempotentWithoutEvents 验证无新事件时重复 Plan 幂等。
func TestPlanIdempotentWithoutEvents(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 2)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)

	first := c.Plan()
	if len(first) != 2 {
		t.Fatalf("首批动作数 = %d，期望 2", len(first))
	}
	if got := c.Plan(); len(got) != 0 {
		t.Fatalf("无事件重复 Plan = %v，期望空", got)
	}
	st1, st2 := c.Status(), c.Status()
	if st1.InFlight != st2.InFlight || st1.Pipeline != st2.Pipeline {
		t.Fatal("重复 Plan 改变了控制器状态")
	}
}

// TestPrimaryReplicasChosenLast 验证候选选择优先非主副本，
// 只有非主副本受安全约束无法删除时才考虑主副本。
func TestPrimaryReplicasChosenLast(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 0, 10)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	actions := c.Plan()
	got := actionReplicas(actions)
	// 四个非主副本先被选中（顺序确定），主副本 p1a/p2a 排在最后但受
	// 每分区最少 1 副本约束不会被选入。
	want := []ReplicaID{"p1b", "p1c", "p2b", "p2c"}
	if !equalIDs(got, want) {
		t.Fatalf("候选顺序 = %v，期望 %v（主副本最后且受下限保护）", got, want)
	}
}

// TestConfigAndEventValidation 验证配置与事件的输入校验。
func TestConfigAndEventValidation(t *testing.T) {
	if _, err := New(Config{MinDistinctRacks: 0, MinReplicasPerPartition: 1}, 1, 1); err == nil {
		t.Fatal("MinDistinctRacks=0 应报错")
	}
	if _, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 0}, 1, 1); err == nil {
		t.Fatal("MinReplicasPerPartition=0 应报错")
	}
	if _, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, -1, 1); err == nil {
		t.Fatal("负数 target 应报错")
	}
	if _, err := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 1, -1); err == nil {
		t.Fatal("负数 budget 应报错")
	}

	c, _ := New(Config{MinDistinctRacks: 1, MinReplicasPerPartition: 1}, 1, 1)
	if err := c.AddReplica(Replica{ID: "x", Progress: 101}); err == nil {
		t.Fatal("越界进度应报错")
	}
	if err := c.ApplyEvent(ProgressEvent{Replica: "x", Progress: 50}); err == nil {
		t.Fatal("未知副本进度事件应报错")
	}
	if err := c.ApplyEvent(ScaleTargetEvent{Target: -1}); err == nil {
		t.Fatal("负目标事件应报错")
	}
	if err := c.ApplyEvent(BudgetEvent{Budget: -1}); err == nil {
		t.Fatal("负预算事件应报错")
	}
	if err := c.ApplyEvent(nil); err == nil {
		t.Fatal("未知事件类型应报错")
	}
}

// TestDeleteAckRequiresInflightDelete 验证删除确认必须对应在途删除动作。
func TestDeleteAckRequiresInflightDelete(t *testing.T) {
	c, err := New(Config{MinDistinctRacks: 2, MinReplicasPerPartition: 1}, 4, 3)
	if err != nil {
		t.Fatal(err)
	}
	buildSixReplicaCluster(t, c)
	if err := c.ApplyEvent(DeleteAckEvent{Replica: "p1b"}); err == nil {
		t.Fatal("无在途删除时确认删除应报错")
	}
	if err := c.ApplyEvent(DeleteAckEvent{Replica: "ghost"}); err == nil {
		t.Fatal("未知副本删除确认应报错")
	}
}

func equalIDs(a, b []ReplicaID) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
