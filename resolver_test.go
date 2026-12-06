package resolver_test

import (
	"errors"
	"testing"

	"promiseresolver"
)

// 本文件全部使用本地合成的对象拓扑与消息序列，不接触任何真实账户、
// 设备或外部系统。

func objRef(id resolver.ObjectID) resolver.Ref {
	return resolver.Ref{Object: id}
}

func promiseRef(p resolver.PromiseID, path ...string) resolver.Ref {
	return resolver.Ref{Promise: p, Path: resolver.FieldPath(path)}
}

func mustSend(t *testing.T, r *resolver.Resolver, req resolver.Request) resolver.PromiseID {
	t.Helper()
	p, err := r.Send(req)
	if err != nil {
		t.Fatalf("Send(%s) unexpected error: %v", req.ID, err)
	}
	return p
}

func callIDs(evs []resolver.Event) []resolver.RequestID {
	var out []resolver.RequestID
	for _, ev := range evs {
		if ev.Kind == resolver.EventCall {
			out = append(out, ev.Call)
		}
	}
	return out
}

func failIDs(evs []resolver.Event) []resolver.RequestID {
	var out []resolver.RequestID
	for _, ev := range evs {
		if ev.Kind == resolver.EventFail {
			out = append(out, ev.Failed)
		}
	}
	return out
}

func wantCounts(t *testing.T, r *resolver.Resolver, want map[resolver.PromiseID]int) {
	t.Helper()
	got := r.RefCounts()
	for p, n := range want {
		if got[p] != n {
			t.Errorf("RefCount(%s) = %d, want %d (all: %v)", p, got[p], n, got)
		}
	}
}

func containsID(xs []resolver.RequestID, id resolver.RequestID) bool {
	for _, x := range xs {
		if x == id {
			return true
		}
	}
	return false
}

// 基础：直接发往具体对象的调用在登记时立即派发，答复承诺初始有 1 条引用。
func TestDirectObjectDispatch(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "objA"}})
	if err != nil {
		t.Fatal(err)
	}
	p := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("objA"), Method: "Ping"})

	evs := r.Events()
	if len(evs) != 1 || evs[0].Kind != resolver.EventCall || evs[0].Call != "c1" || evs[0].Object != "objA" {
		t.Fatalf("events = %+v, want single call(c1 -> objA)", evs)
	}
	if r.CallStatus("c1") != "dispatched" {
		t.Fatalf("status = %q, want dispatched", r.CallStatus("c1"))
	}
	wantCounts(t, r, map[resolver.PromiseID]int{p: 1})
}

// 管道化：答复回来之前，调用先指向待决答复的字段路径；答复回来后按路径派发。
func TestPipelinedFieldPath(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "root", Fields: map[string]resolver.Ref{
			"child": objRef("leaf"),
		}},
		{ID: "leaf"},
	})
	if err != nil {
		t.Fatal(err)
	}

	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("root")})
	// c2 在 c1 的答复回来之前，就发到“答复.child”上。
	p2 := mustSend(t, r, resolver.Request{
		ID: "c2", Target: promiseRef(p1, "child"), Method: "ChildCall",
	})

	if len(r.Events()) != 1 {
		t.Fatalf("events before reply = %+v, want only c1", r.Events())
	}
	if r.CallStatus("c2") != "pending" {
		t.Fatalf("c2 status = %q, want pending", r.CallStatus("c2"))
	}
	// p1 同时被调用方和等待者 c2 引用。
	wantCounts(t, r, map[resolver.PromiseID]int{p1: 2, p2: 1})

	if err := r.ReplyObject(p1, "root"); err != nil {
		t.Fatal(err)
	}
	evs := r.Events()
	calls := callIDs(evs)
	if len(calls) != 2 || calls[0] != "c1" || calls[1] != "c2" {
		t.Fatalf("calls = %v, want [c1 c2]", calls)
	}
	if evs[1].Object != "leaf" || evs[1].Method != "ChildCall" {
		t.Fatalf("c2 dispatch = %+v, want -> leaf/ChildCall", evs[1])
	}
}

// 多个引用落到同一对象：每条登记调用各自派发且只派发一次。
func TestMultipleRefsSameObjectDispatchOnceEach(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "root", Fields: map[string]resolver.Ref{
			"a": objRef("shared"),
			"b": objRef("shared"),
		}},
		{ID: "shared"},
	})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("root")})
	mustSend(t, r, resolver.Request{ID: "c2", Target: promiseRef(p1, "a")})
	mustSend(t, r, resolver.Request{ID: "c3", Target: promiseRef(p1, "b")})

	if err := r.ReplyObject(p1, "root"); err != nil {
		t.Fatal(err)
	}
	calls := callIDs(r.Events())
	if len(calls) != 3 {
		t.Fatalf("calls = %v, want exactly 3 dispatches", calls)
	}
	count := map[resolver.RequestID]int{}
	for _, id := range calls {
		count[id]++
	}
	for _, id := range []resolver.RequestID{"c1", "c2", "c3"} {
		if count[id] != 1 {
			t.Errorf("call %s dispatched %d times, want exactly 1", id, count[id])
		}
	}
	for _, ev := range r.Events() {
		if ev.Kind == resolver.EventCall && (ev.Call == "c2" || ev.Call == "c3") && ev.Object != "shared" {
			t.Errorf("%s landed on %s, want shared", ev.Call, ev.Object)
		}
	}
}

// 失败前件沿依赖传播原因；独立支路继续派发。
func TestFailurePropagatesIndependentBranchesContinue(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "root", Fields: map[string]resolver.Ref{
			"good": objRef("goodObj"),
			"bad":  objRef("badObj"),
		}},
		{ID: "goodObj"},
		{ID: "badObj"},
	})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("root")})
	mustSend(t, r, resolver.Request{ID: "cGood", Target: promiseRef(p1, "good")})
	mustSend(t, r, resolver.Request{ID: "cBad1", Target: promiseRef(p1, "bad")})
	mustSend(t, r, resolver.Request{
		ID: "cBad2",
		// 依赖 cBad1 的答复：cBad1 失败后该承诺被拒绝，cBad2 随之失败。
		Target: promiseRef(resolver.PromiseID("p:cBad1")),
	})

	if err := r.ReplyObject(p1, "root"); err != nil {
		t.Fatal(err)
	}
	if err := r.ReplyError(resolver.PromiseID("p:cBad1"), "boom"); err != nil {
		t.Fatal(err)
	}

	evs := r.Events()
	calls, fails := callIDs(evs), failIDs(evs)
	if !containsID(calls, "cGood") {
		t.Errorf("independent branch cGood not dispatched; calls=%v fails=%v", calls, fails)
	}
	if !containsID(fails, "cBad2") {
		t.Errorf("dependent cBad2 did not receive propagated failure; calls=%v fails=%v", calls, fails)
	}
	var f resolver.Failure
	for _, ev := range evs {
		if ev.Failed == "cBad2" {
			f = ev.Failure
		}
	}
	if f.Code != resolver.FailureRejected || f.Reason != "boom" {
		t.Errorf("cBad2 failure = %+v, want rejected/boom (propagated reason)", f)
	}
}

// After 声明的先后约束必须满足；前件未派发时后件等待，前件失败则传播。
func TestAfterOrderingConstraint(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "o1"}, {ID: "o2"},
	})
	if err != nil {
		t.Fatal(err)
	}
	// gate 先登记，产生 a 将要引用的待决承诺 p:gate。
	gate := mustSend(t, r, resolver.Request{ID: "gate", Target: objRef("o1")})
	// a 引用 gate 的待决答复，因此登记后保持等待。
	pa := mustSend(t, r, resolver.Request{ID: "a", Target: promiseRef(gate)})
	if r.CallStatus("a") != "pending" {
		t.Fatalf("a should be pending")
	}
	_ = pa
	mustSend(t, r, resolver.Request{
		ID: "b", Target: objRef("o2"), After: []resolver.RequestID{"a"},
	})

	// 此时 b 虽目标可解析，但 a 尚未派发，b 必须等待。
	if containsID(callIDs(r.Events()), "b") {
		t.Fatalf("b dispatched before prerequisite a: %+v", r.Events())
	}
	if err := r.ReplyObject(gate, "o1"); err != nil {
		t.Fatal(err)
	}
	calls := callIDs(r.Events())
	if len(calls) != 3 {
		t.Fatalf("calls = %v, want gate/a/b all dispatched", calls)
	}
	ia, ib := -1, -1
	for i, id := range calls {
		if id == "a" {
			ia = i
		}
		if id == "b" {
			ib = i
		}
	}
	if ia < 0 || ib < 0 || ib < ia {
		t.Fatalf("ordering violated: a at %d, b at %d in %v", ia, ib, calls)
	}
}

// 取消一个尚未派发的调用：只删自己，不撤掉别人的请求或引用。
func TestCancelOnlyAffectsOwnCall(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "root", Fields: map[string]resolver.Ref{"x": objRef("ox")}},
		{ID: "ox"},
	})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("root")})
	mustSend(t, r, resolver.Request{ID: "mine", Target: promiseRef(p1, "x")})
	mustSend(t, r, resolver.Request{ID: "other", Target: promiseRef(p1, "x")})

	// 两个等待者各持一条引用，加调用方一条，p1 共 3 条。
	wantCounts(t, r, map[resolver.PromiseID]int{p1: 3})
	if err := r.Cancel("mine"); err != nil {
		t.Fatal(err)
	}
	if r.CallStatus("mine") != "canceled" {
		t.Fatalf("mine status = %q", r.CallStatus("mine"))
	}
	// 只释放 mine 自己持有的那一条，other 仍在等待。
	wantCounts(t, r, map[resolver.PromiseID]int{p1: 2})
	if r.CallStatus("other") != "pending" {
		t.Fatalf("other must remain pending, got %q", r.CallStatus("other"))
	}

	if err := r.ReplyObject(p1, "root"); err != nil {
		t.Fatal(err)
	}
	calls, fails := callIDs(r.Events()), failIDs(r.Events())
	if containsID(calls, "mine") || !containsID(calls, "other") {
		t.Fatalf("after reply calls=%v fails=%v: other must dispatch, mine must not", calls, fails)
	}

	// 已取消的调用不可再次取消。
	if err := r.Cancel("mine"); !errors.Is(err, resolver.ErrUnknownRequest) {
		t.Fatalf("re-cancel error = %v, want ErrUnknownRequest", err)
	}
}

// 取消的前件把取消原因传播给依赖它的调用。
func TestCancelPropagatesToDependents(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}, {ID: "o2"}})
	if err != nil {
		t.Fatal(err)
	}
	holder := mustSend(t, r, resolver.Request{ID: "holder", Target: objRef("o1")})
	// gate 引用 holder 的待决答复，登记后保持等待。
	gate := mustSend(t, r, resolver.Request{ID: "gate", Target: promiseRef(holder)})
	_ = gate
	mustSend(t, r, resolver.Request{
		ID: "follower", Target: objRef("o2"), After: []resolver.RequestID{"gate"},
	})
	if err := r.Cancel("gate"); err != nil {
		t.Fatal(err)
	}
	if r.CallStatus("follower") != "failed" {
		t.Fatalf("follower status = %q, want failed", r.CallStatus("follower"))
	}
	var f resolver.Failure
	for _, ev := range r.Events() {
		if ev.Failed == "follower" {
			f = ev.Failure
		}
	}
	if f.Code != resolver.FailureCanceled {
		t.Fatalf("follower failure = %+v, want canceled code", f)
	}
}

// 提前释放可观测：等待中的承诺若引用先归零，等待调用以取消结清，
// 且 IsReleased/RefCount 能反映归零时刻。
func TestEarlyReleaseObservedByRefCount(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("o1")})
	mustSend(t, r, resolver.Request{ID: "c2", Target: promiseRef(p1)})

	// 调用方释放自己那一条；c2 仍持有一条，所以尚未归零。
	if err := r.Release(p1); err != nil {
		t.Fatal(err)
	}
	if r.IsReleased(p1) {
		t.Fatalf("p1 must not be released while c2 still holds a ref")
	}
	wantCounts(t, r, map[resolver.PromiseID]int{p1: 1})

	// 再由取消撤掉 c2 持有的最后一条，引用归零但承诺仍待决。
	if err := r.Cancel("c2"); err != nil {
		t.Fatal(err)
	}
	wantCounts(t, r, map[resolver.PromiseID]int{p1: 0})
	if !r.IsReleased(p1) {
		t.Fatalf("p1 should be marked released at zero refs while pending")
	}

	// 新调用再引用一个已提前释放的待决承诺：无法再结清，按取消失败。
	mustSend(t, r, resolver.Request{ID: "c3", Target: promiseRef(p1)})
	if r.CallStatus("c3") != "failed" {
		t.Fatalf("c3 status = %q, want failed against released promise", r.CallStatus("c3"))
	}

	// 过度释放必须报错而不是把计数减成负数。
	if err := r.Release(p1); !errors.Is(err, resolver.ErrOverReleased) {
		t.Fatalf("over-release error = %v, want ErrOverReleased", err)
	}
}

// 对象答复结清后，引用归零会产生 release 事件。
func TestReleaseEventAfterObjectSettlement(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("o1")})
	if err := r.ReplyObject(p1, "o1"); err != nil {
		t.Fatal(err)
	}
	if r.IsReleased(p1) {
		t.Fatalf("p1 still has the caller's one ref")
	}
	if err := r.Release(p1); err != nil {
		t.Fatal(err)
	}
	var releases []resolver.ObjectID
	for _, ev := range r.Events() {
		if ev.Kind == resolver.EventRelease {
			releases = append(releases, ev.Released)
		}
	}
	if len(releases) != 1 || releases[0] != "o1" {
		t.Fatalf("releases = %v, want [o1]", releases)
	}
}

// 承诺转交另一待决承诺：等待者与引用迁移，最终在目标结清时派发。
func TestForwardToPendingPromise(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "rootA"}, {ID: "rootB", Fields: map[string]resolver.Ref{"k": objRef("bk")}},
		{ID: "bk"},
	})
	if err != nil {
		t.Fatal(err)
	}
	pa := mustSend(t, r, resolver.Request{ID: "a", Target: objRef("rootA")})
	pb := mustSend(t, r, resolver.Request{ID: "b", Target: objRef("rootB")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(pa, "k")})

	// pa(调用方 1 + 等待者 1，共 2 条引用) 整体转交给 pb；
	// pb 自身调用方 1 条，迁入后合计 3。转发节点 pa 已结清，其计数槽位
	// 不再代表实体，用 IsReleased 表达其引用已迁空。
	if err := r.ReplyForward(pa, pb); err != nil {
		t.Fatal(err)
	}
	wantCounts(t, r, map[resolver.PromiseID]int{pb: 3})
	if !r.IsReleased(pa) {
		t.Fatalf("forwarded node %s should report released (refs moved away)", pa)
	}
	if r.CallStatus("w") != "pending" {
		t.Fatalf("w should remain pending after forward, got %q", r.CallStatus("w"))
	}

	if err := r.ReplyObject(pb, "rootB"); err != nil {
		t.Fatal(err)
	}
	var dispatch *resolver.Event
	for i := range r.Events() {
		if r.Events()[i].Kind == resolver.EventCall && r.Events()[i].Call == "w" {
			dispatch = &r.Events()[i]
		}
	}
	if dispatch == nil || dispatch.Object != "bk" {
		t.Fatalf("w not dispatched through forwarded promise to bk: %+v", r.Events())
	}
}

// 转交闭环：环上承诺以 cycle 结清，等待者收到 FailureCycle。
func TestForwardCycleRejectsWaiters(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}})
	if err != nil {
		t.Fatal(err)
	}
	pa := mustSend(t, r, resolver.Request{ID: "a", Target: objRef("o1")})
	pb := mustSend(t, r, resolver.Request{ID: "b", Target: objRef("o1")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(pa)})

	if err := r.ReplyForward(pa, pb); err != nil {
		t.Fatal(err)
	}
	if err := r.ReplyForward(pb, pa); err != nil {
		t.Fatal(err)
	}

	if r.CallStatus("w") != "failed" {
		t.Fatalf("w status = %q, want failed", r.CallStatus("w"))
	}
	var f resolver.Failure
	for _, ev := range r.Events() {
		if ev.Failed == "w" {
			f = ev.Failure
		}
	}
	if f.Code != resolver.FailureCycle {
		t.Fatalf("w failure = %+v, want cycle", f)
	}
}

// 自环转交也要识别为闭环。
func TestForwardSelfCycle(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}})
	if err != nil {
		t.Fatal(err)
	}
	pa := mustSend(t, r, resolver.Request{ID: "a", Target: objRef("o1")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(pa)})
	if err := r.ReplyForward(pa, pa); err != nil {
		t.Fatal(err)
	}
	var f resolver.Failure
	for _, ev := range r.Events() {
		if ev.Failed == "w" {
			f = ev.Failure
		}
	}
	if f.Code != resolver.FailureCycle {
		t.Fatalf("self-cycle failure = %+v, want cycle", f)
	}
}

// 多跳转交链（含经过已结清对象承诺）后仍能正确派发并释放。
func TestMultiHopForwardChain(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "o1"}, {ID: "o2", Fields: map[string]resolver.Ref{"q": objRef("o3")}},
		{ID: "o3"},
	})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("o1")})
	p2 := mustSend(t, r, resolver.Request{ID: "c2", Target: objRef("o2")})
	p3 := mustSend(t, r, resolver.Request{ID: "c3", Target: objRef("o2")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(p1, "q")})

	if err := r.ReplyForward(p1, p2); err != nil {
		t.Fatal(err)
	}
	if err := r.ReplyForward(p2, p3); err != nil {
		t.Fatal(err)
	}
	// p1、p2 的引用已逐跳迁到链尾 p3：p3 自身 1 + 迁入(p1 调用方 1、
	// w 等待 1、p2 调用方 1) = 4；两个转发节点标记为已迁空。
	wantCounts(t, r, map[resolver.PromiseID]int{p3: 4})
	if !r.IsReleased(p1) || !r.IsReleased(p2) {
		t.Fatalf("forwarded nodes should report released: %v", r.RefCounts())
	}
	if err := r.ReplyObject(p3, "o2"); err != nil {
		t.Fatal(err)
	}
	var dispatch *resolver.Event
	for i := range r.Events() {
		ev := r.Events()[i]
		if ev.Kind == resolver.EventCall && ev.Call == "w" {
			dispatch = &ev
		}
	}
	if dispatch == nil || dispatch.Object != "o3" {
		t.Fatalf("w did not resolve through multi-hop chain to o3: %+v", r.Events())
	}
}

// 交错消息：发送、释放、取消、答复穿插到达，验证确定性顺序与记账。
func TestInterleavedMessageSequence(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "root", Fields: map[string]resolver.Ref{
			"a": objRef("oa"),
			"b": objRef("ob"),
		}},
		{ID: "oa"}, {ID: "ob"},
	})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("root")})
	pa := mustSend(t, r, resolver.Request{ID: "ca", Target: promiseRef(p1, "a")})
	pb := mustSend(t, r, resolver.Request{ID: "cb", Target: promiseRef(p1, "b")})
	mustSend(t, r, resolver.Request{ID: "dep", Target: promiseRef(pa)})

	// 调用方提前释放自己的答复句柄；等待者仍持有引用，承诺不能释放。
	if err := r.Release(p1); err != nil {
		t.Fatal(err)
	}
	if r.IsReleased(p1) {
		t.Fatalf("p1 still referenced by ca/cb waiters")
	}

	// 取消 cb：只动它自己和它的答复承诺的依赖，不影响 ca。
	if err := r.Cancel("cb"); err != nil {
		t.Fatal(err)
	}
	if r.CallStatus("ca") != "pending" {
		t.Fatalf("ca must stay pending, got %q", r.CallStatus("ca"))
	}
	// p1：调用方那条已在上面释放，cb 持有的一条随取消撤掉，
	// 只剩 ca 仍持有一条；pb 是 cb 自己的答复承诺，调用方引用仍在。
	wantCounts(t, r, map[resolver.PromiseID]int{p1: 1, pb: 1})

	// 答复回来：ca 派发到 oa，dep 仍等 ca 的答复；cb 不再出现。
	if err := r.ReplyObject(p1, "root"); err != nil {
		t.Fatal(err)
	}
	calls := callIDs(r.Events())
	if containsID(calls, "cb") {
		t.Fatalf("canceled cb must never be dispatched: %v", calls)
	}
	if !containsID(calls, "ca") {
		t.Fatalf("ca must be dispatched: %v", calls)
	}
	if r.CallStatus("dep") != "pending" {
		t.Fatalf("dep still waits for ca's answer, got %q", r.CallStatus("dep"))
	}

	// ca 以对象答复，dep 随即派发。
	if err := r.ReplyObject(pa, "oa"); err != nil {
		t.Fatal(err)
	}
	if !containsID(callIDs(r.Events()), "dep") {
		t.Fatalf("dep should dispatch after ca settles: %+v", r.Events())
	}
}

// 字段中嵌入另一个待决承诺：外层答复回来后先停在该承诺上，
// 内层承诺结清后再沿剩余路径解析到最终对象。
func TestNestedPromiseInsideField(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "holder", Fields: map[string]resolver.Ref{
			"slot": promiseRef("p:inner", "deep"),
		}},
		{ID: "innerRoot", Fields: map[string]resolver.Ref{"deep": objRef("finalObj")}},
		{ID: "finalObj"},
	})
	if err != nil {
		t.Fatal(err)
	}
	// 先登记 inner，创建字段所前向引用的承诺 p:inner。
	inner := mustSend(t, r, resolver.Request{ID: "inner", Target: objRef("innerRoot")})
	if inner != "p:inner" {
		t.Fatalf("unexpected inner promise id %q", inner)
	}
	ph := mustSend(t, r, resolver.Request{ID: "h", Target: objRef("holder")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(ph, "slot")})

	// 外层先结清：slot 里的 inner 仍待决，w 必须继续等待而不是失败/派发。
	if err := r.ReplyObject(ph, "holder"); err != nil {
		t.Fatal(err)
	}
	if r.CallStatus("w") != "pending" {
		t.Fatalf("w should wait on nested promise, got %q", r.CallStatus("w"))
	}
	// inner 此时应被 w 持有（自身 1 + w 1 = 2）。
	wantCounts(t, r, map[resolver.PromiseID]int{inner: 2})

	// 内层结清后沿剩余路径 deep 解析到 finalObj。
	if err := r.ReplyObject(inner, "innerRoot"); err != nil {
		t.Fatal(err)
	}
	var dispatch *resolver.Event
	for i := range r.Events() {
		ev := r.Events()[i]
		if ev.Kind == resolver.EventCall && ev.Call == "w" {
			dispatch = &ev
		}
	}
	if dispatch == nil || dispatch.Object != "finalObj" {
		t.Fatalf("w did not resolve nested promise path to finalObj: %+v", r.Events())
	}
}

// 缺失字段：路径无法解析，调用以 rejected 失败且不会挂起。
func TestMissingFieldFailsCall(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "root", Fields: map[string]resolver.Ref{"present": objRef("o2")}},
		{ID: "o2"},
	})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("root")})
	mustSend(t, r, resolver.Request{ID: "c2", Target: promiseRef(p1, "missing")})
	if err := r.ReplyObject(p1, "root"); err != nil {
		t.Fatal(err)
	}
	if r.CallStatus("c2") != "failed" {
		t.Fatalf("c2 status = %q, want failed", r.CallStatus("c2"))
	}
	var f resolver.Failure
	for _, ev := range r.Events() {
		if ev.Failed == "c2" {
			f = ev.Failure
		}
	}
	if f.Code != resolver.FailureRejected {
		t.Fatalf("c2 failure = %+v, want rejected", f)
	}
}

// 协议错误：重复答复、未知目标等必须显式报错。
func TestProtocolErrors(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}})
	if err != nil {
		t.Fatal(err)
	}
	p1 := mustSend(t, r, resolver.Request{ID: "c1", Target: objRef("o1")})

	if _, err := r.Send(resolver.Request{ID: "c1", Target: objRef("o1")}); !errors.Is(err, resolver.ErrDuplicateRequest) {
		t.Fatalf("duplicate send error = %v", err)
	}
	if err := r.ReplyObject(p1, "o1"); err != nil {
		t.Fatal(err)
	}
	if err := r.ReplyObject(p1, "o1"); !errors.Is(err, resolver.ErrDuplicateReply) {
		t.Fatalf("duplicate reply error = %v", err)
	}
	if err := r.ReplyObject("p:nope", "o1"); !errors.Is(err, resolver.ErrUnknownPromise) {
		t.Fatalf("unknown promise error = %v", err)
	}
	if _, err := r.Send(resolver.Request{ID: "x", Target: objRef("missing")}); !errors.Is(err, resolver.ErrUnknownObject) {
		t.Fatalf("unknown object error = %v", err)
	}
}

// 转交到一个已经以对象结清的承诺：等待者随迁移立即按对象结果派发。
func TestForwardToSettledObject(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{
		{ID: "o1"}, {ID: "o2", Fields: map[string]resolver.Ref{"k": objRef("o3")}},
		{ID: "o3"},
	})
	if err != nil {
		t.Fatal(err)
	}
	pa := mustSend(t, r, resolver.Request{ID: "a", Target: objRef("o1")})
	pb := mustSend(t, r, resolver.Request{ID: "b", Target: objRef("o2")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(pa, "k")})

	// pb 先结清，pa 之后才转交到它。
	if err := r.ReplyObject(pb, "o2"); err != nil {
		t.Fatal(err)
	}
	if err := r.ReplyForward(pa, pb); err != nil {
		t.Fatal(err)
	}
	var dispatch *resolver.Event
	for i := range r.Events() {
		ev := r.Events()[i]
		if ev.Kind == resolver.EventCall && ev.Call == "w" {
			dispatch = &ev
		}
	}
	if dispatch == nil || dispatch.Object != "o3" {
		t.Fatalf("w should resolve through forward to settled object o3: %+v", r.Events())
	}
	if r.CallStatus("w") != "dispatched" {
		t.Fatalf("w status = %q, want dispatched", r.CallStatus("w"))
	}
}

// 转交到一个已被拒绝的承诺：等待者收到该承诺的拒绝原因。
func TestForwardToRejectedPromise(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}})
	if err != nil {
		t.Fatal(err)
	}
	pa := mustSend(t, r, resolver.Request{ID: "a", Target: objRef("o1")})
	pb := mustSend(t, r, resolver.Request{ID: "b", Target: objRef("o1")})
	mustSend(t, r, resolver.Request{ID: "w", Target: promiseRef(pa)})

	if err := r.ReplyError(pb, "target already dead"); err != nil {
		t.Fatal(err)
	}
	if err := r.ReplyForward(pa, pb); err != nil {
		t.Fatal(err)
	}
	if r.CallStatus("w") != "failed" {
		t.Fatalf("w status = %q, want failed", r.CallStatus("w"))
	}
	var f resolver.Failure
	for _, ev := range r.Events() {
		if ev.Failed == "w" {
			f = ev.Failure
		}
	}
	if f.Code != resolver.FailureRejected || f.Reason != "target already dead" {
		t.Fatalf("w failure = %+v, want propagated rejection reason", f)
	}
}

// 菱形依赖：两条支路共享同一前件，汇合调用声明两条 After 约束，
// 派发顺序必须满足全部约束且每条调用只派发一次。
func TestDiamondOrdering(t *testing.T) {
	r, err := resolver.New([]resolver.ObjectDef{{ID: "o1"}, {ID: "o2"}})
	if err != nil {
		t.Fatal(err)
	}
	gate := mustSend(t, r, resolver.Request{ID: "gate", Target: objRef("o1")})
	// gate 的答复待决；b1/b2 都等它，m 再等 b1 与 b2（菱形）。
	mustSend(t, r, resolver.Request{ID: "b1", Target: promiseRef(gate)})
	mustSend(t, r, resolver.Request{ID: "b2", Target: promiseRef(gate)})
	mustSend(t, r, resolver.Request{
		ID: "m", Target: objRef("o2"), After: []resolver.RequestID{"b1", "b2"},
	})
	if containsID(callIDs(r.Events()), "m") {
		t.Fatalf("m must not dispatch before its two prerequisites")
	}
	if err := r.ReplyObject(gate, "o1"); err != nil {
		t.Fatal(err)
	}
	calls := callIDs(r.Events())
	want := []resolver.RequestID{"gate", "b1", "b2", "m"}
	if len(calls) != len(want) {
		t.Fatalf("calls = %v, want %v", calls, want)
	}
	pos := map[resolver.RequestID]int{}
	for i, id := range calls {
		if _, dup := pos[id]; dup {
			t.Fatalf("call %s dispatched more than once: %v", id, calls)
		}
		pos[id] = i
	}
	if pos["gate"] >= pos["b1"] || pos["gate"] >= pos["b2"] {
		t.Fatalf("gate must precede both branches: %v", calls)
	}
	if pos["b1"] >= pos["m"] || pos["b2"] >= pos["m"] {
		t.Fatalf("merge m must follow b1 and b2: %v", calls)
	}
}
