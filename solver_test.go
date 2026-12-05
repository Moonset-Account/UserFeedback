package retention

import (
	"errors"
	"fmt"
	"math/rand"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// ---------------------------------------------------------------------------
// 合成数据夹具：两种用途共用一份原始表单，用途 P1 到期后仍需保留派生指标。
// ---------------------------------------------------------------------------

func mainInput() Input {
	items := []Item{
		{ID: "name", Size: 10},
		{ID: "city", Size: 4},
		{ID: "age", Size: 3},
		{ID: "income", Size: 8},
		{ID: "city_bucket", Size: 1, Fn: "bucket", Inputs: []string{"city"}},
		{ID: "income_bucket", Size: 2, Fn: "bucket", Inputs: []string{"income"}},
		{ID: "age_bucket", Size: 1, Fn: "bucket", Inputs: []string{"age"}},
	}
	forms := []Form{
		{ID: "f1", Values: map[string]int64{"name": 1, "city": 12, "age": 30, "income": 100}},
		{ID: "f2", Values: map[string]int64{"name": 2, "city": 15, "age": 31, "income": 105}},
		{ID: "f3", Values: map[string]int64{"name": 3, "city": 42, "age": 40, "income": 250}},
		{ID: "f4", Values: map[string]int64{"name": 4, "city": 48, "age": 44, "income": 257}},
	}
	purposes := []Purpose{
		{
			ID:       "P1",
			Deadline: 2,
			Queries:  []Query{{ID: "q_city", Needs: []string{"city"}}},
			// P1 到期后 f1/f2 必须不可再区分。
			MergePairs: []IdentityPair{{FormA: "f1", FormB: "f2"}},
		},
		{
			ID:       "P2",
			Deadline: 5,
			Queries: []Query{
				{ID: "q_age", Needs: []string{"age_bucket"}},
				{ID: "q_income", Needs: []string{"income_bucket"}},
			},
			// P2 到期后 f3/f4 必须不可再区分。
			MergePairs: []IdentityPair{{FormA: "f3", FormB: "f4"}},
		},
	}
	return Input{Items: items, Forms: forms, Purposes: purposes}
}

func findRecord(t *testing.T, vp VersionPlan, formID string) Record {
	t.Helper()
	for _, r := range vp.Records {
		if r.FormID == formID {
			return r
		}
	}
	t.Fatalf("record for form %s not found", formID)
	return Record{}
}

func TestMainScenarioThreeVersions(t *testing.T) {
	plan, err := PlanRetention(mainInput())
	if err != nil {
		t.Fatalf("PlanRetention failed: %v", err)
	}
	if len(plan.Versions) != 3 {
		t.Fatalf("want 3 versions, got %d", len(plan.Versions))
	}

	// 首版：必须包含全部原始字段，派生项按需由闭包回答，不额外占用。
	v0 := plan.Versions[0]
	if v0.Deadline != -1 {
		t.Fatalf("initial deadline = %d, want -1", v0.Deadline)
	}
	wantV0 := []string{"age", "city", "income", "name"}
	if !reflect.DeepEqual(v0.Stored, wantV0) {
		t.Fatalf("v0 stored = %v, want %v", v0.Stored, wantV0)
	}
	if v0.TotalSize != 25 || v0.Weight != 2 {
		t.Fatalf("v0 size=%d weight=%d, want 25/2", v0.TotalSize, v0.Weight)
	}
	if !reflect.DeepEqual(v0.ActivePurposes, []string{"P1", "P2"}) {
		t.Fatalf("v0 active = %v", v0.ActivePurposes)
	}
	// 首版仍可准确回答全部查询（派生闭包）。
	r1 := findRecord(t, v0, "f1")
	if r1.Values["city"] != 12 || r1.Values["income"] != 100 {
		t.Fatalf("v0 f1 raw values wrong: %v", r1.Values)
	}

	// 第二版（t=2，P1 到期）：仅保留 P2 查询所需的两个派生桶，体积 3。
	v1 := plan.Versions[1]
	if v1.Deadline != 2 {
		t.Fatalf("v1 deadline = %d, want 2", v1.Deadline)
	}
	wantV1 := []string{"age_bucket", "income_bucket"}
	if !reflect.DeepEqual(v1.Stored, wantV1) {
		t.Fatalf("v1 stored = %v, want %v", v1.Stored, wantV1)
	}
	if v1.TotalSize != 3 || v1.Weight != 3 {
		t.Fatalf("v1 size=%d weight=%d, want 3/3", v1.TotalSize, v1.Weight)
	}
	if !reflect.DeepEqual(v1.ActivePurposes, []string{"P2"}) {
		t.Fatalf("v1 active = %v", v1.ActivePurposes)
	}
	// 到期表单对 f1/f2 的存储结果必须逐字节相同。
	got1 := findRecord(t, v1, "f1").Values
	got2 := findRecord(t, v1, "f2").Values
	if !reflect.DeepEqual(got1, got2) {
		t.Fatalf("f1/f2 records differ after P1 expiry: %v vs %v", got1, got2)
	}
	if got1["age_bucket"] != 30 || got1["income_bucket"] != 100 {
		t.Fatalf("merged f1/f2 record wrong: %v", got1)
	}
	// 原始标识字段 name 与原始 city/age/income 已不可再区分。
	if _, ok := got1["name"]; ok {
		t.Fatalf("name must be dropped after P1 expiry")
	}
	// P2 查询仍可准确回答。
	if got1["age_bucket"] != 30 {
		t.Fatalf("age_bucket answer wrong")
	}
	// f3/f4 同样收敛为相同存储结果。
	got3 := findRecord(t, v1, "f3").Values
	got4 := findRecord(t, v1, "f4").Values
	if !reflect.DeepEqual(got3, got4) {
		t.Fatalf("f3/f4 records differ: %v vs %v", got3, got4)
	}
	if got3["income_bucket"] != 250 {
		t.Fatalf("income_bucket answer wrong: %v", got3)
	}

	// 第三版（t=5，P2 到期）：无有效用途，空记录，全部表单完全相同。
	v2 := plan.Versions[2]
	if v2.Deadline != 5 || v2.TotalSize != 0 || v2.Weight != 1 {
		t.Fatalf("v2 = deadline %d size %d weight %d", v2.Deadline, v2.TotalSize, v2.Weight)
	}
	if len(v2.ActivePurposes) != 0 || len(v2.Stored) != 0 {
		t.Fatalf("v2 must be empty, got %v %v", v2.ActivePurposes, v2.Stored)
	}
	for _, a := range v2.Records {
		if len(a.Values) != 0 {
			t.Fatalf("form %s not empty in final version: %v", a.FormID, a.Values)
		}
	}

	// 加权总占用：25*2 + 3*3 + 0*1 = 59。
	if plan.TotalOccupancy != 59 {
		t.Fatalf("total occupancy = %d, want 59", plan.TotalOccupancy)
	}

	// 迁移方案：两次迁移，动作来源可核验。
	if len(plan.Migrations) != 2 {
		t.Fatalf("want 2 migrations, got %d", len(plan.Migrations))
	}
	m1 := plan.Migrations[0]
	if m1.FromDeadline != -1 || m1.ToDeadline != 2 {
		t.Fatalf("migration 0 boundaries wrong: %+v", m1)
	}
	if len(m1.Actions) != 2 {
		t.Fatalf("migration 0 actions = %v", m1.Actions)
	}
	for _, a := range m1.Actions {
		if a.Source != "derived:bucket" || !a.Retained {
			t.Fatalf("action %+v must be derived from previous version", a)
		}
	}
	// 逐表单旧记录 -> 新记录映射。
	mp := m1.RecordMapping
	if len(mp) != 4 {
		t.Fatalf("record mappings = %d, want 4", len(mp))
	}
	map0 := mp[0]
	if map0.FormID != "f1" || map0.OldValues["city"] != 12 || map0.NewValues["age_bucket"] != 30 {
		t.Fatalf("f1 mapping wrong: %+v", map0)
	}
	if _, dropped := map0.NewValues["name"]; dropped {
		t.Fatalf("name must not appear in new record")
	}
	// 第二次迁移：无保留项，动作列表为空，新记录全部为空映射。
	m2 := plan.Migrations[1]
	if len(m2.Actions) != 0 || m2.ToDeadline != 5 {
		t.Fatalf("migration 1 wrong: %+v", m2)
	}
	for _, x := range m2.RecordMapping {
		if len(x.NewValues) != 0 {
			t.Fatalf("final new record must be empty: %+v", x)
		}
	}
}

func TestDeterministicAndStable(t *testing.T) {
	in := mainInput()
	p1, err := PlanRetention(in)
	if err != nil {
		t.Fatal(err)
	}
	p2, err := PlanRetention(in)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(p1, p2) {
		t.Fatalf("planner is not deterministic")
	}
}

// 同一截止点：两个用途同时到期，两组不可区分约束在同一版本共同生效。
func TestSameDeadlineInterleaving(t *testing.T) {
	in := mainInput()
	in.Purposes[1].Deadline = 2 // P1、P2 都在 t=2 到期
	plan, err := PlanRetention(in)
	if err != nil {
		t.Fatal(err)
	}
	if len(plan.Versions) != 2 {
		t.Fatalf("want 2 versions, got %d", len(plan.Versions))
	}
	v1 := plan.Versions[1]
	if v1.Deadline != 2 || v1.TotalSize != 0 {
		t.Fatalf("merged-deadline version wrong: %+v", v1)
	}
	// 两组表单对在同一版本全部收敛为空记录。
	for i := 1; i < len(v1.Records); i++ {
		if !reflect.DeepEqual(v1.Records[0].Values, v1.Records[i].Values) {
			t.Fatalf("records not identical: %v vs %v", v1.Records[0], v1.Records[i])
		}
	}
	// 权重：首版 2，末版默认 1；总占用 25*2 = 50。
	if plan.TotalOccupancy != 50 {
		t.Fatalf("total = %d, want 50", plan.TotalOccupancy)
	}
}

// 派生值在到期表单对上相等时允许保留，而区分性的原始字段必须移除。
func TestDerivedMetricSurvivesExpiry(t *testing.T) {
	in := Input{
		Items: []Item{
			{ID: "x", Size: 10},
			{ID: "d", Size: 1, Fn: "bucket", Inputs: []string{"x"}},
			{ID: "e", Size: 1, Fn: "sum", Inputs: []string{"x"}},
		},
		Forms: []Form{
			{ID: "g1", Values: map[string]int64{"x": 12}},
			{ID: "g2", Values: map[string]int64{"x": 15}},
		},
		Purposes: []Purpose{
			{ID: "P1", Deadline: 2, MergePairs: []IdentityPair{{"g1", "g2"}}},
			{ID: "P2", Deadline: 5, Queries: []Query{{ID: "q", Needs: []string{"d"}}}},
		},
	}
	plan, err := PlanRetention(in)
	if err != nil {
		t.Fatal(err)
	}
	v1 := plan.Versions[1]
	if !reflect.DeepEqual(v1.Stored, []string{"d"}) {
		t.Fatalf("v1 stored = %v, want [d]", v1.Stored)
	}
	a := findRecord(t, v1, "g1").Values
	b := findRecord(t, v1, "g2").Values
	if !reflect.DeepEqual(a, b) || a["d"] != 10 {
		t.Fatalf("merged derived records wrong: %v vs %v", a, b)
	}
	// e 与 x 都区分该表单对，不能出现在存储结果中。
	if _, ok := a["e"]; ok {
		t.Fatalf("distinguishing derived item e must be dropped")
	}
	if _, ok := a["x"]; ok {
		t.Fatalf("distinguishing raw field x must be dropped")
	}
	// 迁移动作必须标注 d 由前一版保留的 x 重新派生。
	act := plan.Migrations[0].Actions
	if len(act) != 1 || act[0].ItemID != "d" || act[0].Source != "derived:bucket" {
		t.Fatalf("migration action wrong: %+v", act)
	}
}

// 仍被需要的项在版本间直接保留时，迁移来源标注为 retained。
func TestRetainedAcrossVersions(t *testing.T) {
	in := Input{
		Items: []Item{{ID: "x", Size: 5}},
		Forms: []Form{
			{ID: "g1", Values: map[string]int64{"x": 1}},
			{ID: "g2", Values: map[string]int64{"x": 2}},
		},
		Purposes: []Purpose{
			{ID: "P1", Deadline: 2},
			{ID: "P2", Deadline: 5, Queries: []Query{{ID: "q", Needs: []string{"x"}}}},
		},
	}
	plan, err := PlanRetention(in)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(plan.Versions[1].Stored, []string{"x"}) {
		t.Fatalf("x must remain stored: %+v", plan.Versions[1])
	}
	acts := plan.Migrations[0].Actions
	if len(acts) != 1 || acts[0].Source != "retained" {
		t.Fatalf("want retained action, got %+v", acts)
	}
	if plan.Versions[2].TotalSize != 0 {
		t.Fatalf("final version must be empty")
	}
}

// 边界：用途仍需要的查询项恰好区分到期表单对 -> 不存在可行方案。
func TestInfeasibleRequiredItemDistinguishesPair(t *testing.T) {
	in := mainInput()
	// P2 直接需要原始 city，而 city 区分到期的 f1/f2。
	in.Purposes[1].Queries = []Query{{ID: "q_raw_city", Needs: []string{"city"}}}
	_, err := PlanRetention(in)
	if !errors.Is(err, ErrInfeasible) {
		t.Fatalf("want ErrInfeasible, got %v", err)
	}
}

// 边界：无任何用途时拒绝求解；空存储项/表单同样拒绝。
func TestEmptyInputsRejected(t *testing.T) {
	if _, err := PlanRetention(Input{Items: mainInput().Items, Forms: mainInput().Forms}); err == nil {
		t.Fatal("expected error for missing purposes")
	}
	base := mainInput()
	noItems := base
	noItems.Items = nil
	if _, err := PlanRetention(noItems); err == nil {
		t.Fatal("expected error for empty items")
	}
	noForms := base
	noForms.Forms = nil
	if _, err := PlanRetention(noForms); err == nil {
		t.Fatal("expected error for empty forms")
	}
}

func TestValidationErrors(t *testing.T) {
	cases := map[string]func(Input) Input{
		"unknown function": func(in Input) Input {
			in.Items[4].Fn = "mystery"
			return in
		},
		"duplicate item": func(in Input) Input {
			in.Items[1].ID = "name"
			return in
		},
		"unknown input": func(in Input) Input {
			in.Items[4].Inputs = []string{"ghost"}
			return in
		},
		"missing raw value": func(in Input) Input {
			delete(in.Forms[0].Values, "city")
			return in
		},
		"unknown query need": func(in Input) Input {
			in.Purposes[0].Queries[0].Needs = []string{"ghost"}
			return in
		},
		"unknown pair form": func(in Input) Input {
			in.Purposes[0].MergePairs[0].FormB = "ghost"
			return in
		},
		"self pair": func(in Input) Input {
			in.Purposes[0].MergePairs[0].FormB = "f1"
			return in
		},
		"non-positive deadline": func(in Input) Input {
			in.Purposes[0].Deadline = 0
			return in
		},
		"negative size": func(in Input) Input {
			in.Items[0].Size = -1
			return in
		},
		"duplicate input": func(in Input) Input {
			in.Items[4].Inputs = []string{"city", "city"}
			return in
		},
	}
	for name, mut := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := PlanRetention(mut(mainInput())); err == nil {
				t.Fatalf("expected validation error for %s", name)
			}
		})
	}

	t.Run("derivation cycle", func(t *testing.T) {
		in := Input{
			Items: []Item{
				{ID: "x", Size: 1},
				{ID: "d1", Size: 1, Fn: "sum", Inputs: []string{"d2"}},
				{ID: "d2", Size: 1, Fn: "sum", Inputs: []string{"d1"}},
			},
			Forms:    []Form{{ID: "g", Values: map[string]int64{"x": 1}}},
			Purposes: []Purpose{{ID: "P", Deadline: 1}},
		}
		_, err := PlanRetention(in)
		if err == nil || !strings.Contains(err.Error(), "cycle") {
			t.Fatalf("want cycle error, got %v", err)
		}
	})

	t.Run("bad weights", func(t *testing.T) {
		in := mainInput()
		in.Weights = []VersionWeight{{Deadline: 2, Weight: 0}}
		if _, err := PlanRetention(in); err == nil {
			t.Fatal("expected error for zero weight")
		}
	})
}

func TestExplicitWeights(t *testing.T) {
	in := mainInput()
	in.Weights = []VersionWeight{
		{Deadline: -1, Weight: 3},
		{Deadline: 2, Weight: 4},
		{Deadline: 5, Weight: 2},
	}
	plan, err := PlanRetention(in)
	if err != nil {
		t.Fatal(err)
	}
	// 25*3 + 3*4 + 0*2 = 87
	if plan.TotalOccupancy != 87 {
		t.Fatalf("total = %d, want 87", plan.TotalOccupancy)
	}
	if plan.Versions[0].Weight != 3 || plan.Versions[1].Weight != 4 || plan.Versions[2].Weight != 2 {
		t.Fatalf("weights not applied: %+v", plan.Versions)
	}
}

func TestTokenDeterminism(t *testing.T) {
	fns := DerivationFuncs()
	tok := fns["token"]
	if tok([]int64{42, 7}) != tok([]int64{42, 7}) {
		t.Fatal("token must be deterministic for identical inputs")
	}
	bucket := fns["bucket100"]
	if bucket([]int64{150}) != 100 {
		t.Fatalf("bucket100 = %d, want 100", bucket([]int64{150}))
	}
	if fns["count"]([]int64{0, 1, 2, 0}) != 2 {
		t.Fatal("count wrong")
	}
	if fns["min"]([]int64{3, -1, 2}) != -1 || fns["max"]([]int64{3, -1, 2}) != 3 {
		t.Fatal("min/max wrong")
	}
	// 空输入的防御性返回值。
	if fns["min"](nil) != 0 || fns["max"](nil) != 0 {
		t.Fatal("min/max on empty input must return 0")
	}
}

func TestAdditionalValidation(t *testing.T) {
	t.Run("raw field with function", func(t *testing.T) {
		in := mainInput()
		in.Items[0].Fn = "sum"
		if _, err := PlanRetention(in); err == nil {
			t.Fatal("expected error when raw field declares a function")
		}
	})
	t.Run("derived without function", func(t *testing.T) {
		in := mainInput()
		in.Items[4].Fn = ""
		if _, err := PlanRetention(in); err == nil {
			t.Fatal("expected error when derived item has no function")
		}
	})
	t.Run("duplicate weights", func(t *testing.T) {
		in := mainInput()
		in.Weights = []VersionWeight{
			{Deadline: 2, Weight: 1},
			{Deadline: 2, Weight: 2},
		}
		if _, err := PlanRetention(in); err == nil {
			t.Fatal("expected error for duplicate weights")
		}
	})
	t.Run("item count over solver cap", func(t *testing.T) {
		items := make([]Item, 25)
		vals := map[string]int64{}
		for i := range items {
			id := fmt.Sprintf("r%d", i)
			items[i] = Item{ID: id, Size: 1}
			vals[id] = 1
		}
		in := Input{
			Items:    items,
			Forms:    []Form{{ID: "g", Values: vals}},
			Purposes: []Purpose{{ID: "P", Deadline: 1}},
		}
		_, err := PlanRetention(in)
		if err == nil || !strings.Contains(err.Error(), "at most 24") {
			t.Fatalf("want item cap error, got %v", err)
		}
	})
	t.Run("missing form id", func(t *testing.T) {
		in := mainInput()
		in.Forms[0].ID = ""
		if _, err := PlanRetention(in); err == nil {
			t.Fatal("expected error for empty form id")
		}
	})
}

// ---------------------------------------------------------------------------
// 随机合成实例：独立暴力枚举校验 DP 的最优性，并全面复核方案不变量。
// ---------------------------------------------------------------------------

func TestExhaustiveRandomOptimality(t *testing.T) {
	rng := rand.New(rand.NewSource(20261206))
	for seed := 0; seed < 120; seed++ {
		in := randomInput(rng)
		plan, err := PlanRetention(in)
		cm, cerr := compile(in)
		if cerr != nil {
			t.Fatalf("seed %d: compile error %v", seed, cerr)
		}
		versions, verr := cm.buildVersions(in)
		if verr != nil {
			t.Fatalf("seed %d: version error %v", seed, verr)
		}
		bruteCost, bruteOK := bruteForce(cm, versions)
		if err != nil {
			if !errors.Is(err, ErrInfeasible) {
				t.Fatalf("seed %d: unexpected error %v", seed, err)
			}
			if bruteOK {
				t.Fatalf("seed %d: planner says infeasible but brute force found cost %d", seed, bruteCost)
			}
			continue
		}
		if !bruteOK {
			t.Fatalf("seed %d: planner found plan but brute force found none", seed)
		}
		if plan.TotalOccupancy != bruteCost {
			t.Fatalf("seed %d: DP cost %d != brute cost %d", seed, plan.TotalOccupancy, bruteCost)
		}
		validatePlanInvariants(t, in, cm, versions, plan)
	}
}

func bruteForce(cm *compiledModel, versions []versionSpec) (int64, bool) {
	n := cm.n
	size := make([]int, 1<<uint(n))
	for m := 1; m < len(size); m++ {
		bit := m & -m
		u := 0
		for b := bit; b > 1; b >>= 1 {
			u++
		}
		size[m] = size[m^bit] + cm.items[u].item.Size
	}
	feasibleAt := func(v int, mask uint64) bool {
		vs := versions[v]
		return cm.closure[mask]&vs.require == vs.require && mask&vs.forbidden == 0
	}
	var rawMask uint64
	for u, ci := range cm.items {
		if !ci.derived {
			rawMask |= 1 << uint(u)
		}
	}
	prev := map[uint64]int64{}
	full := uint64(1<<uint(n)) - 1
	for m := uint64(0); m <= full; m++ {
		if feasibleAt(0, m) && m&rawMask == rawMask {
			prev[m] = int64(size[m]) * versions[0].weight
		}
	}
	if len(prev) == 0 {
		return 0, false
	}
	for v := 1; v < len(versions); v++ {
		cur := map[uint64]int64{}
		for m := uint64(0); m <= full; m++ {
			if !feasibleAt(v, m) {
				continue
			}
			var best int64 = -1
			for pm, pc := range prev {
				if m&^cm.closure[pm] != 0 {
					continue
				}
				c := pc + int64(size[m])*versions[v].weight
				if best < 0 || c < best {
					best = c
				}
			}
			if best >= 0 {
				cur[m] = best
			}
		}
		if len(cur) == 0 {
			return 0, false
		}
		prev = cur
	}
	var best int64 = -1
	for _, c := range prev {
		if best < 0 || c < best {
			best = c
		}
	}
	return best, true
}

func validatePlanInvariants(t *testing.T, in Input, cm *compiledModel, versions []versionSpec, plan *Plan) {
	t.Helper()
	// 1. 版本数、权重、体积与总占用一致。
	if len(plan.Versions) != len(versions) {
		t.Fatalf("version count mismatch")
	}
	var recomputed int64
	for v, vp := range plan.Versions {
		if vp.Weight != versions[v].weight {
			t.Fatalf("weight mismatch at v%d", v)
		}
		sum := 0
		for _, id := range vp.Stored {
			sum += cm.items[cm.itemIndex[id]].item.Size
		}
		if sum != vp.TotalSize {
			t.Fatalf("size mismatch at v%d: %d vs %d", v, sum, vp.TotalSize)
		}
		recomputed += int64(vp.TotalSize) * vp.Weight
	}
	if recomputed != plan.TotalOccupancy {
		t.Fatalf("total occupancy mismatch: %d vs %d", recomputed, plan.TotalOccupancy)
	}

	// 2. 查询覆盖：有效用途的每个需要项都在保留集合的派生闭包中。
	for v, vs := range versions {
		mask := uint64(0)
		for _, id := range plan.Versions[v].Stored {
			mask |= 1 << uint(cm.itemIndex[id])
		}
		if cm.closure[mask]&vs.require != vs.require {
			t.Fatalf("v%d query coverage violated", v)
		}
		if mask&vs.forbidden != 0 {
			t.Fatalf("v%d indistinguishability violated", v)
		}
	}

	// 3. 迁移只能依赖前一版闭包；映射值与派生表一致。
	for v := 1; v < len(versions); v++ {
		var oldMask, newMask uint64
		for _, id := range plan.Versions[v-1].Stored {
			oldMask |= 1 << uint(cm.itemIndex[id])
		}
		for _, id := range plan.Versions[v].Stored {
			newMask |= 1 << uint(cm.itemIndex[id])
		}
		if newMask&^cm.closure[oldMask] != 0 {
			t.Fatalf("v%d migration uses values unavailable in previous version", v)
		}
		for _, rm := range plan.Migrations[v-1].RecordMapping {
			f := cm.formIndex[rm.FormID]
			for id, val := range rm.NewValues {
				if cm.formValues[f][cm.itemIndex[id]] != val {
					t.Fatalf("v%d mapped value mismatch for %s/%s", v, rm.FormID, id)
				}
			}
			for id, val := range rm.OldValues {
				if cm.formValues[f][cm.itemIndex[id]] != val {
					t.Fatalf("v%d old value mismatch for %s/%s", v, rm.FormID, id)
				}
			}
		}
	}

	// 4. 到期表单对的实际存储记录完全相同。
	for v, vs := range versions {
		expired := map[string]bool{}
		for _, p := range in.Purposes {
			if p.Deadline <= vs.deadline {
				for _, pr := range p.MergePairs {
					expired[pairKey(pr.FormA, pr.FormB)] = true
				}
			}
		}
		recs := map[string]map[string]int64{}
		for _, r := range plan.Versions[v].Records {
			recs[r.FormID] = r.Values
		}
		for key := range expired {
			parts := strings.Split(key, "\x00")
			if !reflect.DeepEqual(recs[parts[0]], recs[parts[1]]) {
				t.Fatalf("v%d pair %s records differ", v, key)
			}
		}
	}
}

// randomInput 生成结构合法的小型随机合成实例（仅本地合成数据）。
func randomInput(rng *rand.Rand) Input {
	nRaw := 1 + rng.Intn(3)
	nDerived := rng.Intn(3)
	n := nRaw + nDerived
	items := make([]Item, 0, n)
	for i := 0; i < nRaw; i++ {
		items = append(items, Item{ID: fmt.Sprintf("r%d", i), Size: 1 + rng.Intn(20)})
	}
	for i := 0; i < nDerived; i++ {
		// 输入只允许来自更早的项，保证无环。
		k := 1 + rng.Intn(nRaw)
		inputs := []string{}
		perm := rng.Perm(nRaw)
		for j := 0; j < k; j++ {
			inputs = append(inputs, items[perm[j]].ID)
		}
		sort.Strings(inputs)
		fn := []string{"sum", "min", "max", "count", "bucket", "bucket100", "token"}[rng.Intn(7)]
		items = append(items, Item{ID: fmt.Sprintf("d%d", i), Size: 1 + rng.Intn(8), Fn: fn, Inputs: inputs})
	}
	nForms := 2 + rng.Intn(2)
	forms := make([]Form, nForms)
	for f := 0; f < nForms; f++ {
		vals := map[string]int64{}
		for i := 0; i < nRaw; i++ {
			// 小取值域，制造大量“派生值相等/不等”的交错情况。
			vals[fmt.Sprintf("r%d", i)] = int64(rng.Intn(12))
		}
		forms[f] = Form{ID: fmt.Sprintf("g%d", f), Values: vals}
	}
	nPurposes := 1 + rng.Intn(3)
	purposes := make([]Purpose, nPurposes)
	deadlines := []int64{2, 5, 9}
	for p := 0; p < nPurposes; p++ {
		pur := Purpose{ID: fmt.Sprintf("P%d", p), Deadline: deadlines[rng.Intn(3)]}
		nq := rng.Intn(3)
		for q := 0; q < nq; q++ {
			need := items[rng.Intn(len(items))].ID
			pur.Queries = append(pur.Queries, Query{ID: fmt.Sprintf("q%d_%d", p, q), Needs: []string{need}})
		}
		np := rng.Intn(2)
		for k := 0; k < np; k++ {
			a, b := rng.Intn(nForms), rng.Intn(nForms)
			for b == a {
				b = rng.Intn(nForms)
			}
			pur.MergePairs = append(pur.MergePairs, IdentityPair{
				FormA: forms[a].ID, FormB: forms[b].ID,
			})
		}
		purposes[p] = pur
	}
	return Input{Items: items, Forms: forms, Purposes: purposes}
}
