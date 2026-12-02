// Package statefulscaledown 实现一个针对有状态服务的轻量缩容控制器。
//
// 控制器消费模拟的集群事件（机架分配、卷压缩准备进度、主副切换、
// 伸缩目标与预算变更、卷迁移回执、删除确认、跨机架重新调度等），
// 在每次 Plan 调用时输出下一批可安全发起的 Prepare（迁移准备）与
// Delete（删除）动作。
//
// 核心安全不变量：
//
//   - 进入预备阶段（CandidatePreparing/CandidatePrepared/CandidateDeletePending）
//     的副本在删除确认前仍算现存副本，参与机架分区安全核算。
//   - 卷迁移回执只能对应发起准备时记录的原卷世代（VolumeGeneration）；
//     世代不匹配的迟到回执被拒绝并计入 StaleReceipts，不改变任何状态。
//   - 副本被跨机架重新调度时，依据新机架重新核算每个卷分区可用机架数，
//     安全约束不满足的分区不再新增准备动作，已在途动作不受影响。
//   - 已经发出但尚未确认的动作同样占用并发预算。
//   - 伸缩目标回升时不取消已确认的迁移卷，已迁移卷进入保留池以便复用。
package statefulscaledown

import "fmt"

// ReplicaID 是副本标识。
type ReplicaID string

// RackID 是机架标识。
type RackID string

// PartitionID 是卷分区标识（一个副本承载一个分区的数据）。
type PartitionID string

// ActionKind 标识控制器输出动作的类型。
type ActionKind string

const (
	// ActionPrepare 发起卷迁移/压缩准备。对应副本进入预备阶段，
	// 在迁移回执到达前一直占用一个预算名额。
	ActionPrepare ActionKind = "Prepare"
	// ActionDelete 在迁移准备确认后删除副本。删除确认前仍占用预算。
	ActionDelete ActionKind = "Delete"
)

// Action 是控制器单次 Plan 输出的一个可发起动作。
type Action struct {
	Kind             ActionKind
	Replica          ReplicaID
	Partition        PartitionID
	VolumeGeneration int // 发起准备时的原卷世代，迁移回执必须与之匹配
}

// Phase 是副本生命周期阶段。
type Phase string

const (
	// PhaseActive 正常服务中的副本。
	PhaseActive Phase = "Active"
	// PhasePreparing 已发起准备、等待卷迁移回执。
	PhasePreparing Phase = "Preparing"
	// PhasePrepared 迁移已确认、等待删除动作。
	PhasePrepared Phase = "Prepared"
	// PhaseDeletePending 已发起删除、等待删除确认；仍算现存副本。
	PhaseDeletePending Phase = "DeletePending"
	// PhaseDeleted 删除已确认，不再算现存副本。
	PhaseDeleted Phase = "Deleted"
)

// Replica 描述一个有状态副本的当前观察状态。
type Replica struct {
	ID               ReplicaID
	Partition        PartitionID
	Rack             RackID
	Primary          bool
	VolumeGeneration int // 当前卷世代；主副切换等场景会推进世代
	Phase            Phase

	// Progress 是最近一次观察到的卷压缩准备进度，取值 [0,100]。
	Progress int
}

// MigratedVolume 记录一个已确认迁移的卷，用于目标回升后的保留与复用。
type MigratedVolume struct {
	Replica          ReplicaID
	Partition        PartitionID
	FromRack         RackID
	VolumeGeneration int       // 回执确认时匹配的原卷世代
	AttachedTo       ReplicaID // 非空表示已重新挂接到回升后的新副本
}

// Config 是控制器的静态安全配置。
type Config struct {
	// MinDistinctRacks 是每个卷分区在现存副本中必须保留的最少
	// 不同机架数（机架级故障域安全约束）。
	MinDistinctRacks int
	// MinReplicasPerPartition 是每个分区必须保留的最少现存副本数。
	MinReplicasPerPartition int
}

// Validate 校验控制器配置。
func (c Config) Validate() error {
	if c.MinDistinctRacks < 1 {
		return fmt.Errorf("MinDistinctRacks 必须 >= 1，实际为 %d", c.MinDistinctRacks)
	}
	if c.MinReplicasPerPartition < 1 {
		return fmt.Errorf("MinReplicasPerPartition 必须 >= 1，实际为 %d", c.MinReplicasPerPartition)
	}
	return nil
}
