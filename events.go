package statefulscaledown

import "fmt"

// Event 是输入控制器的模拟集群事件。事件只描述观察到的外部变化，
// 控制器在 ApplyEvent 中据此推进内部状态，Plan 负责决策动作。
type Event interface {
	eventMarker()
}

// ScaleTargetEvent 变更期望保留的现存副本总数。
type ScaleTargetEvent struct {
	Target int
}

// BudgetEvent 变更并发动作预算（准备 + 删除在途动作共用）。
type BudgetEvent struct {
	Budget int
}

// ProgressEvent 上报某副本的卷压缩准备进度（0-100）。
// 进度仅用于可观测性，不会替代正式的卷迁移回执。
type ProgressEvent struct {
	Replica  ReplicaID
	Progress int
}

// SwitchoverEvent 表示一次主副切换：NewPrimary 成为新主。
// 新主的卷世代推进，旧世代上的在途准备动作随之失效。
type SwitchoverEvent struct {
	Partition  PartitionID
	NewPrimary ReplicaID
}

// MigrationReceiptEvent 是卷迁移确认回执。
// 只有世代与发起准备时记录的原卷世代完全一致才有效。
type MigrationReceiptEvent struct {
	Replica          ReplicaID
	Partition        PartitionID
	VolumeGeneration int
}

// DeleteAckEvent 确认某个副本的删除已经完成。
type DeleteAckEvent struct {
	Replica ReplicaID
}

// ReplicaRackMoveEvent 表示副本被跨机架重新调度。
// 控制器必须依据新机架重新核算各分区可用机架数。
type ReplicaRackMoveEvent struct {
	Replica ReplicaID
	NewRack RackID
}

// ReplicaAddedEvent 表示集群中新增一个现存副本（初始接入或目标回升扩容）。
type ReplicaAddedEvent struct {
	Replica Replica
}

// AttachVolumeEvent 表示目标回升后，把保留的已迁移卷重新挂接到新副本。
type AttachVolumeEvent struct {
	RetainedReplica ReplicaID // 保留卷原来所属（已删除）的副本
	NewReplica      ReplicaID
}

func (ScaleTargetEvent) eventMarker()      {}
func (BudgetEvent) eventMarker()           {}
func (ProgressEvent) eventMarker()         {}
func (SwitchoverEvent) eventMarker()       {}
func (MigrationReceiptEvent) eventMarker() {}
func (DeleteAckEvent) eventMarker()        {}
func (ReplicaRackMoveEvent) eventMarker()  {}
func (ReplicaAddedEvent) eventMarker()     {}
func (AttachVolumeEvent) eventMarker()     {}

// validateProgress 校验进度取值范围。
func validateProgress(p int) error {
	if p < 0 || p > 100 {
		return fmt.Errorf("进度必须落在 [0,100]，实际为 %d", p)
	}
	return nil
}
