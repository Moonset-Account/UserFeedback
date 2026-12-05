package retention_test

import (
	"fmt"

	"retention"
)

// ExamplePlanRetention 演示两种用途共用原始表单、用途到期后保留派生指标的
// 完整转换过程。全部数据均为本地合成数据。
func ExamplePlanRetention() {
	in := retention.Input{
		Items: []retention.Item{
			{ID: "city", Size: 4},
			{ID: "income", Size: 8},
			{ID: "income_bucket", Size: 2, Fn: "bucket", Inputs: []string{"income"}},
		},
		Forms: []retention.Form{
			{ID: "f1", Values: map[string]int64{"city": 12, "income": 100}},
			{ID: "f2", Values: map[string]int64{"city": 15, "income": 105}},
		},
		Purposes: []retention.Purpose{
			{
				ID:         "marketing",
				Deadline:   2,
				MergePairs: []retention.IdentityPair{{FormA: "f1", FormB: "f2"}},
			},
			{
				ID:       "analytics",
				Deadline: 5,
				Queries:  []retention.Query{{ID: "q_income", Needs: []string{"income_bucket"}}},
			},
		},
	}
	plan, err := retention.PlanRetention(in)
	if err != nil {
		panic(err)
	}
	for _, v := range plan.Versions {
		fmt.Printf("version(deadline=%d) stored=%v size=%d weight=%d\n",
			v.Deadline, v.Stored, v.TotalSize, v.Weight)
	}
	for _, m := range plan.Migrations {
		for _, a := range m.Actions {
			fmt.Printf("migrate %d->%d: %s via %s\n", m.FromDeadline, m.ToDeadline, a.ItemID, a.Source)
		}
	}
	fmt.Printf("total occupancy = %d\n", plan.TotalOccupancy)
	// Output:
	// version(deadline=-1) stored=[city income] size=12 weight=2
	// version(deadline=2) stored=[income_bucket] size=2 weight=3
	// version(deadline=5) stored=[] size=0 weight=1
	// migrate -1->2: income_bucket via derived:bucket
	// total occupancy = 30
}
