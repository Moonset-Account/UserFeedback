package flightrecorder_test

import (
	"math/rand"
	"testing"

	fr "flightrecorder"
)

// TestRandomizedSnapshotParity 用固定种子生成随机交错操作流，多次在中途
// 封存并恢复，断言恢复后的记录器在每一步都与连续运行的参照记录器逐视图
// 一致（范围、状态、每个序号的可读性/缺口/open、可读字节、撤销理由）。
func TestRandomizedSnapshotParity(t *testing.T) {
	const capacity = 60
	const steps = 400
	seeds := []int64{1, 2, 42, 20261203}

	for _, seed := range seeds {
		seed := seed
		t.Run("", func(t *testing.T) {
			rng := rand.New(rand.NewSource(seed))
			ref := fr.New(capacity)
			sealed := fr.New(capacity)

			var head int64 // 已写入的事件数（序号 1..head 已分配）
			nextTriggerID := 0
			sealEvery := 20 + rng.Intn(40)

			for step := 0; step < steps; step++ {
				switch rng.Intn(4) {
				case 0, 1, 2: // 60% 概率写入事件
					size := rng.Intn(capacity + 25) // 故意混入超限事件
					data := make([]byte, size)
					rng.Read(data)
					ref.Ingest(data)
					sealed.Ingest(data)
					head++
				case 3: // 25% 概率登记触发
					if head == 0 {
						continue
					}
					anchor := int64(1 + rng.Intn(int(head)))
					before := int64(rng.Intn(6))
					after := int64(rng.Intn(6))
					id := "trg" + itoa(nextTriggerID)
					nextTriggerID++
					prio := rng.Intn(4) // 0..3，制造同优先级交错
					if err := ref.AddTrigger(id, anchor, before, after, prio); err != nil {
						t.Fatalf("seed %d ref AddTrigger: %v", seed, err)
					}
					if err := sealed.AddTrigger(id, anchor, before, after, prio); err != nil {
						t.Fatalf("seed %d sealed AddTrigger: %v", seed, err)
					}
				}

				if step > 0 && step%sealEvery == 0 {
					snap, err := sealed.Snapshot()
					if err != nil {
						t.Fatalf("seed %d Snapshot: %v", seed, err)
					}
					restored, err := fr.Restore(snap)
					if err != nil {
						t.Fatalf("seed %d Restore: %v", seed, err)
					}
					if restored.Head() != ref.Head() ||
						restored.UsedBytes() != ref.UsedBytes() {
						t.Fatalf("seed %d step %d scalar mismatch: head %d/%d used %d/%d",
							seed, step, restored.Head(), ref.Head(),
							restored.UsedBytes(), ref.UsedBytes())
					}
					assertViewsEqual(t, restored.TriggerViews(), ref.TriggerViews())
					sealed = restored
				}

				// 每一步都要求两条路径视图完全一致。
				assertViewsEqual(t, sealed.TriggerViews(), ref.TriggerViews())
				if ref.UsedBytes() > ref.Capacity() {
					t.Fatalf("seed %d step %d capacity invariant broken: %d > %d",
						seed, step, ref.UsedBytes(), ref.Capacity())
				}
			}

			// 最终快照字节也要一致（确定性编码）。
			a, err := ref.Snapshot()
			if err != nil {
				t.Fatalf("seed %d final snapshot ref: %v", seed, err)
			}
			b, err := sealed.Snapshot()
			if err != nil {
				t.Fatalf("seed %d final snapshot sealed: %v", seed, err)
			}
			if len(a) != len(b) {
				t.Fatalf("seed %d snapshot length mismatch %d vs %d", seed, len(a), len(b))
			}
			for i := range a {
				if a[i] != b[i] {
					t.Fatalf("seed %d snapshot byte %d differs", seed, i)
				}
			}
		})
	}
}

// itoa 避免引入 strconv，保持测试依赖最小。
func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var buf [20]byte
	i := len(buf)
	for n > 0 {
		i--
		buf[i] = byte('0' + n%10)
		n /= 10
	}
	return string(buf[i:])
}
