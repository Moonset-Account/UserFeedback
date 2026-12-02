package statefulscaledown

import (
	"fmt"
	"sort"
)

// candidate 记录一个进入删除流水线的副本及其准备动作的原卷世代。
type candidate struct {
	id               ReplicaID
	partition        PartitionID
	phase            Phase
	volumeGeneration int // 发起 Prepare 时快照的原卷世代
}

// Controller 是有状态服务缩容控制器。零值不可用，请使用 New 构造。
type Controller struct {
	cfg Config

	replicas   map[ReplicaID]*Replica
	order      []ReplicaID // 副本接入顺序，保证决策确定性
	candidates map[ReplicaID]*candidate
	migrated   map[ReplicaID]*MigratedVolume

	target int
	budget int

	staleReceipts int
}

// New 创建控制器。target 为期望保留的现存副本数，budget 为
// 准备与删除在途动作共享的并发预算。
func New(cfg Config, target, budget int) (*Controller, error) {
	if err := cfg.Validate(); err != nil {
		return nil, err
	}
	if target < 0 {
		return nil, fmt.Errorf("target 不能为负数，实际为 %d", target)
	}
	if budget < 0 {
		return nil, fmt.Errorf("budget 不能为负数，实际为 %d", budget)
	}
	return &Controller{
		cfg:        cfg,
		replicas:   map[ReplicaID]*Replica{},
		candidates: map[ReplicaID]*candidate{},
		migrated:   map[ReplicaID]*MigratedVolume{},
		target:     target,
		budget:     budget,
	}, nil
}

// AddReplica 接入一个现存副本（初始集群搭建或目标回升后的新副本）。
func (c *Controller) AddReplica(r Replica) error {
	if r.ID == "" {
		return fmt.Errorf("副本 ID 不能为空")
	}
	if _, ok := c.replicas[r.ID]; ok {
		return fmt.Errorf("副本 %q 已存在", r.ID)
	}
	if r.Phase == "" {
		r.Phase = PhaseActive
	}
	if r.Phase != PhaseActive {
		return fmt.Errorf("新接入副本 %q 必须处于 Active 阶段", r.ID)
	}
	if err := validateProgress(r.Progress); err != nil {
		return err
	}
	cp := r
	c.replicas[r.ID] = &cp
	c.order = append(c.order, r.ID)
	return nil
}

// Plan 依据当前观察状态输出下一批可安全发起的动作，并同步推进
// 内部流水线阶段（动作一经输出即视为已发出，在确认前占用预算）。
// 重复调用在没有新事件时返回空切片且幂等。
func (c *Controller) Plan() []Action {
	actions := []Action{}

	if c.existingCount() > c.target {
		c.planScaleDown(&actions)
	} else {
		// 目标回升（或恰好持平但流水线仍占名额）：收缩删除流水线，
		// 已发起删除无法撤回，其余候选全部回到 Active，已迁移卷保留。
		c.reconcilePipelineOnScaleUp()
	}
	return actions
}

// planScaleDown 处理缩容方向的决策：先把已确认迁移的候选推进到删除，
// 再在安全约束与预算内为新候选发起准备。两个阶段共享同一预算，
// 因此删除阶段耗尽预算时只结束本阶段，不阻断准备阶段对剩余名额的使用。
func (c *Controller) planScaleDown(actions *[]Action) {
	need := c.existingCount() - c.target

	// 1. 已 Prepared 的候选优先发起 Delete（动作按副本 ID 排序，保证确定性）。
	for _, id := range c.sortedCandidateIDs() {
		cand := c.candidates[id]
		if cand.phase != PhasePrepared {
			continue
		}
		if c.inFlight() >= c.budget {
			break
		}
		r := c.replicas[id]
		*actions = append(*actions, Action{
			Kind:             ActionDelete,
			Replica:          id,
			Partition:        cand.partition,
			VolumeGeneration: cand.volumeGeneration,
		})
		cand.phase = PhaseDeletePending
		r.Phase = PhaseDeletePending
	}

	// 2. 为新候选发起 Prepare。流水线总量不得超过需要移除的副本数，
	// 在途动作（含本批新发出的）不得超过预算。
	pipeline := c.pipelineCount()
	for _, id := range c.eligibleActiveReplicaIDs() {
		if pipeline >= need || c.inFlight() >= c.budget {
			break
		}
		r := c.replicas[id]
		if _, ok := c.candidates[id]; ok {
			continue
		}
		if !c.safeToEnqueue(r) {
			continue
		}
		*actions = append(*actions, Action{
			Kind:             ActionPrepare,
			Replica:          id,
			Partition:        r.Partition,
			VolumeGeneration: r.VolumeGeneration,
		})
		c.candidates[id] = &candidate{
			id:               id,
			partition:        r.Partition,
			phase:            PhasePreparing,
			volumeGeneration: r.VolumeGeneration,
		}
		r.Phase = PhasePreparing
		pipeline++
	}
}

// reconcilePipelineOnScaleUp 在目标回升时撤销尚未删除的候选。
func (c *Controller) reconcilePipelineOnScaleUp() {
	for _, id := range c.sortedCandidateIDs() {
		cand := c.candidates[id]
		switch cand.phase {
		case PhasePreparing:
			// 准备尚未确认：直接撤销，预算随之释放。
			delete(c.candidates, id)
			if r, ok := c.replicas[id]; ok {
				r.Phase = PhaseActive
			}
		case PhasePrepared:
			// 迁移卷已确认：保留卷（留在 migrated 池），仅取消删除。
			delete(c.candidates, id)
			if r, ok := c.replicas[id]; ok {
				r.Phase = PhaseActive
			}
		case PhaseDeletePending:
			// 删除动作已发出，无法撤回，等待 DeleteAckEvent。
		}
	}
}

// safeToEnqueue 判定把 r 纳入删除流水线后，其所在分区在所有在途移除
// 全部完成时，是否仍同时满足最少副本数与最少不同机架数约束。
//
// 进入流水线的副本按题面要求当前仍算现存（参与 Status 的即时机架统计），
// 但准入控制面向收敛后的安全状态，因此幸存者集合必须排除：
// r 本身、已删除副本，以及已经在删除流水线中、终将被移除的副本。
func (c *Controller) safeToEnqueue(r *Replica) bool {
	racks := map[RackID]struct{}{}
	survivors := 0
	for _, id := range c.order {
		other := c.replicas[id]
		if other.ID == r.ID || other.Phase == PhaseDeleted || other.Partition != r.Partition {
			continue
		}
		if _, pipelined := c.candidates[id]; pipelined {
			continue
		}
		survivors++
		racks[other.Rack] = struct{}{}
	}
	if survivors < c.cfg.MinReplicasPerPartition {
		return false
	}
	if len(racks) < c.cfg.MinDistinctRacks {
		return false
	}
	return true
}

// eligibleActiveReplicaIDs 返回可作为新删除候选的 Active 副本，
// 优先非主副本，组内按 ID 排序，保证选择确定且尽量不打断主副本。
func (c *Controller) eligibleActiveReplicaIDs() []ReplicaID {
	var primaries, others []ReplicaID
	for _, id := range c.sortedReplicaIDs() {
		r := c.replicas[id]
		if r.Phase != PhaseActive {
			continue
		}
		if r.Primary {
			primaries = append(primaries, id)
		} else {
			others = append(others, id)
		}
	}
	return append(others, primaries...)
}

func (c *Controller) existingCount() int {
	n := 0
	for _, id := range c.order {
		if c.replicas[id].Phase != PhaseDeleted {
			n++
		}
	}
	return n
}

// pipelineCount 统计删除流水线中的副本数（预备阶段在删除确认前
// 仍算现存副本，但占用一个“待移除”名额）。
func (c *Controller) pipelineCount() int {
	return len(c.candidates)
}

// inFlight 统计已发出尚未确认的动作数：Preparing 对应在途 Prepare，
// DeletePending 对应在途 Delete。Prepared 没有在途动作，不占预算。
func (c *Controller) inFlight() int {
	n := 0
	for _, cand := range c.candidates {
		if cand.phase == PhasePreparing || cand.phase == PhaseDeletePending {
			n++
		}
	}
	return n
}

func (c *Controller) sortedReplicaIDs() []ReplicaID {
	ids := make([]ReplicaID, len(c.order))
	copy(ids, c.order)
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	return ids
}

func (c *Controller) sortedCandidateIDs() []ReplicaID {
	ids := make([]ReplicaID, 0, len(c.candidates))
	for id := range c.candidates {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	return ids
}

// ApplyEvent 应用一个模拟集群事件并推进控制器状态。
func (c *Controller) ApplyEvent(e Event) error {
	switch ev := e.(type) {
	case ScaleTargetEvent:
		if ev.Target < 0 {
			return fmt.Errorf("target 不能为负数，实际为 %d", ev.Target)
		}
		c.target = ev.Target
	case BudgetEvent:
		if ev.Budget < 0 {
			return fmt.Errorf("budget 不能为负数，实际为 %d", ev.Budget)
		}
		c.budget = ev.Budget
	case ProgressEvent:
		r, ok := c.replicas[ev.Replica]
		if !ok {
			return fmt.Errorf("进度事件引用未知副本 %q", ev.Replica)
		}
		if err := validateProgress(ev.Progress); err != nil {
			return err
		}
		r.Progress = ev.Progress
	case SwitchoverEvent:
		return c.applySwitchover(ev)
	case MigrationReceiptEvent:
		return c.applyReceipt(ev)
	case DeleteAckEvent:
		return c.applyDeleteAck(ev)
	case ReplicaRackMoveEvent:
		return c.applyRackMove(ev)
	case ReplicaAddedEvent:
		return c.AddReplica(ev.Replica)
	case AttachVolumeEvent:
		return c.applyAttach(ev)
	default:
		return fmt.Errorf("未知事件类型 %T", e)
	}
	return nil
}

func (c *Controller) applySwitchover(ev SwitchoverEvent) error {
	np, ok := c.replicas[ev.NewPrimary]
	if !ok {
		return fmt.Errorf("切换事件引用未知副本 %q", ev.NewPrimary)
	}
	if np.Phase == PhaseDeleted {
		return fmt.Errorf("不能切换到已删除副本 %q", ev.NewPrimary)
	}
	if np.Partition != ev.Partition {
		return fmt.Errorf("副本 %q 属于分区 %q，与切换事件分区 %q 不符",
			ev.NewPrimary, np.Partition, ev.Partition)
	}
	for _, id := range c.order {
		r := c.replicas[id]
		if r.Partition == ev.Partition && r.Primary {
			r.Primary = false
		}
	}
	np.Primary = true
	np.VolumeGeneration++

	// 新主卷世代推进后，其旧世代上的在途准备动作失效：
	// 撤销候选并释放预算；旧世代的迟到回执之后将被识别为 stale。
	for id, cand := range c.candidates {
		if cand.partition != ev.Partition || cand.phase != PhasePreparing {
			continue
		}
		r := c.replicas[id]
		if cand.volumeGeneration != r.VolumeGeneration {
			delete(c.candidates, id)
			r.Phase = PhaseActive
		}
	}
	return nil
}

func (c *Controller) applyReceipt(ev MigrationReceiptEvent) error {
	cand, ok := c.candidates[ev.Replica]
	r, replicaKnown := c.replicas[ev.Replica]

	// 回执只能对应一个仍在等待准备确认的候选，且分区与原卷世代必须一致。
	stale := !ok || !replicaKnown ||
		cand.phase != PhasePreparing ||
		cand.partition != ev.Partition ||
		cand.volumeGeneration != ev.VolumeGeneration ||
		r.VolumeGeneration != ev.VolumeGeneration
	if stale {
		c.staleReceipts++
		return nil
	}

	cand.phase = PhasePrepared
	r.Phase = PhasePrepared
	c.migrated[cand.id] = &MigratedVolume{
		Replica:          cand.id,
		Partition:        cand.partition,
		FromRack:         r.Rack,
		VolumeGeneration: cand.volumeGeneration,
	}
	return nil
}

func (c *Controller) applyDeleteAck(ev DeleteAckEvent) error {
	r, ok := c.replicas[ev.Replica]
	if !ok {
		return fmt.Errorf("删除确认引用未知副本 %q", ev.Replica)
	}
	cand, hasCandidate := c.candidates[ev.Replica]
	if !hasCandidate || cand.phase != PhaseDeletePending {
		return fmt.Errorf("副本 %q 不存在在途删除动作", ev.Replica)
	}
	r.Phase = PhaseDeleted
	delete(c.candidates, ev.Replica)
	return nil
}

func (c *Controller) applyRackMove(ev ReplicaRackMoveEvent) error {
	r, ok := c.replicas[ev.Replica]
	if !ok {
		return fmt.Errorf("机架迁移事件引用未知副本 %q", ev.Replica)
	}
	if r.Phase == PhaseDeleted {
		return fmt.Errorf("已删除副本 %q 不能被重新调度", ev.Replica)
	}
	r.Rack = ev.NewRack
	// 不取消任何在途动作；机架安全在下次 Plan 时按新机架重新核算。
	return nil
}

func (c *Controller) applyAttach(ev AttachVolumeEvent) error {
	m, ok := c.migrated[ev.RetainedReplica]
	if !ok {
		return fmt.Errorf("保留卷（原副本 %q）不存在", ev.RetainedReplica)
	}
	nr, ok := c.replicas[ev.NewReplica]
	if !ok {
		return fmt.Errorf("挂接事件引用未知新副本 %q", ev.NewReplica)
	}
	if nr.Partition != m.Partition {
		return fmt.Errorf("新副本 %q 分区 %q 与保留卷分区 %q 不符",
			ev.NewReplica, nr.Partition, m.Partition)
	}
	if m.AttachedTo != "" {
		return fmt.Errorf("保留卷（原副本 %q）已挂接到 %q", ev.RetainedReplica, m.AttachedTo)
	}
	m.AttachedTo = ev.NewReplica
	return nil
}

// Status 是控制器当前状态的只读快照。
type Status struct {
	Target                int
	Budget                int
	Existing              int
	Pipeline              int
	InFlight              int
	StaleReceipts         int
	Replicas              []Replica
	PartitionRacks        map[PartitionID]int // 各分区现存副本占用的不同机架数
	PartitionReplicaCount map[PartitionID]int // 各分区现存副本数
	RetainedVolumes       []MigratedVolume
}

// Status 返回当前状态快照，机架统计始终按最新机架分配即时核算。
func (c *Controller) Status() Status {
	st := Status{
		Target:                c.target,
		Budget:                c.budget,
		Existing:              c.existingCount(),
		Pipeline:              c.pipelineCount(),
		InFlight:              c.inFlight(),
		StaleReceipts:         c.staleReceipts,
		PartitionRacks:        map[PartitionID]int{},
		PartitionReplicaCount: map[PartitionID]int{},
		RetainedVolumes:       c.RetainedVolumes(),
	}
	for _, id := range c.sortedReplicaIDs() {
		st.Replicas = append(st.Replicas, *c.replicas[id])
	}
	racks := map[PartitionID]map[RackID]struct{}{}
	for _, id := range c.order {
		r := c.replicas[id]
		if r.Phase == PhaseDeleted {
			continue
		}
		st.PartitionReplicaCount[r.Partition]++
		if racks[r.Partition] == nil {
			racks[r.Partition] = map[RackID]struct{}{}
		}
		racks[r.Partition][r.Rack] = struct{}{}
	}
	for p, set := range racks {
		st.PartitionRacks[p] = len(set)
	}
	return st
}

// Replica 返回副本当前状态的拷贝。
func (c *Controller) Replica(id ReplicaID) (Replica, bool) {
	r, ok := c.replicas[id]
	if !ok {
		return Replica{}, false
	}
	return *r, true
}

// Phase 返回副本当前阶段。
func (c *Controller) Phase(id ReplicaID) (Phase, bool) {
	r, ok := c.replicas[id]
	if !ok {
		return "", false
	}
	return r.Phase, true
}

// RetainedVolumes 返回目标回升时仍保留的已迁移卷（按原副本 ID 排序）。
func (c *Controller) RetainedVolumes() []MigratedVolume {
	ids := make([]ReplicaID, 0, len(c.migrated))
	for id := range c.migrated {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	out := make([]MigratedVolume, 0, len(ids))
	for _, id := range ids {
		out = append(out, *c.migrated[id])
	}
	return out
}

// StaleReceipts 返回被拒绝的世代不匹配/无在途准备的回执数量。
func (c *Controller) StaleReceipts() int { return c.staleReceipts }

// Target 返回当前伸缩目标。
func (c *Controller) Target() int { return c.target }

// Budget 返回当前并发预算。
func (c *Controller) Budget() int { return c.budget }
