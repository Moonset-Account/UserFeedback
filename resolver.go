package resolver

import (
	"errors"
	"fmt"
)

// 常见的协议级错误：这些错误表示输入消息本身不合法，不产生派发事件。
var (
	// ErrUnknownPromise 引用了从未由任何请求产生的承诺。
	ErrUnknownPromise = errors.New("resolver: unknown promise")
	// ErrUnknownObject 引用了拓扑中不存在的对象。
	ErrUnknownObject = errors.New("resolver: unknown object")
	// ErrDuplicateRequest 请求 ID 与已登记请求冲突。
	ErrDuplicateRequest = errors.New("resolver: duplicate request id")
	// ErrDuplicateField 对象字段表中同一字段被定义了两次。
	ErrDuplicateField = errors.New("resolver: duplicate object field")
	// ErrDuplicateReply 同一承诺收到第二次结清答复。
	ErrDuplicateReply = errors.New("resolver: promise already settled")
	// ErrOverReleased 释放消息使承诺引用计数降到零以下。
	ErrOverReleased = errors.New("resolver: reference released too many times")
	// ErrUnknownRequest 取消了不存在或已结清的请求。
	ErrUnknownRequest = errors.New("resolver: unknown or settled request")
	// ErrMissingField 字段路径在已结清对象上不存在。
	ErrMissingField = errors.New("resolver: missing field")
	// ErrDuplicateObject 同一对象被定义两次。
	ErrDuplicateObject = errors.New("resolver: duplicate object definition")
)

// promiseKind 标记承诺的内部状态。
type promiseKind int

const (
	pPending  promiseKind = iota // 待决，可能登记有等待者
	pObject                      // 已由对象答复结清
	pRejected                    // 已由错误答复结清
	pForward                     // 已转交给另一承诺
)

type promise struct {
	id       PromiseID
	kind     promiseKind
	refCount int
	released bool // 引用计数是否曾降到零（提前释放检测）

	// pObject
	object ObjectID
	// pRejected
	failure Failure
	// pForward
	forwardTo PromiseID

	waiters []*queuedCall
}

type queuedCall struct {
	req Request
	// held 是该调用当前为等待目标而持有的承诺引用；
	// 目标已解析为对象时为空。
	held PromiseID
	// waitPath 是命中 held 承诺后仍需继续走的剩余字段路径。
	waitPath FieldPath
	// status: pending / dispatched / failed / canceled
	status string
}

// ObjectDef 描述一个具体对象及其字段表。字段可指向另一个具体对象，
// 也可指向某条承诺的字段（“字段里装着另一个承诺”）。
type ObjectDef struct {
	ID     ObjectID
	Fields map[string]Ref
}

// Resolver 是单线程事件驱动的承诺引用解析器。
//
// 所有输入消息按中间件队列顺序逐个调用对应方法处理；方法内部会级联地
// 派发所有因此变为可派发的调用。解析器不使用 goroutine，也不做内部
// 加锁，便于在测试中对事件顺序做确定性断言。
type Resolver struct {
	objects  map[ObjectID]map[string]Ref
	promises map[PromiseID]*promise
	calls    map[RequestID]*queuedCall
	order    []RequestID // 登记顺序，保证可复现的级联遍历顺序
	events   []Event
}

// New 用一组合成对象拓扑构造解析器。
func New(objects []ObjectDef) (*Resolver, error) {
	r := &Resolver{
		objects:  map[ObjectID]map[string]Ref{},
		promises: map[PromiseID]*promise{},
		calls:    map[RequestID]*queuedCall{},
	}
	// 第一遍：登记对象与重复字段。
	for _, def := range objects {
		if _, ok := r.objects[def.ID]; ok {
			return nil, fmt.Errorf("%w: %s", ErrDuplicateObject, def.ID)
		}
		fields := map[string]Ref{}
		for name, ref := range def.Fields {
			if _, ok := fields[name]; ok {
				return nil, fmt.Errorf("%w: field %s on %s", ErrDuplicateField, name, def.ID)
			}
			fields[name] = ref
		}
		r.objects[def.ID] = fields
	}
	// 第二遍：校验指向具体对象的字段引用（允许字段前向引用承诺，
	// 承诺在 Send 时才产生，解析时仍不存在则报 ErrUnknownPromise）。
	for _, def := range objects {
		for name, ref := range def.Fields {
			if ref.IsObject() {
				if _, ok := r.objects[ref.Object]; !ok {
					return nil, fmt.Errorf("%w: field %s on %s -> %s",
						ErrUnknownObject, name, def.ID, ref.Object)
				}
			}
		}
	}
	return r, nil
}

// ---------------- 输入消息 ----------------

// Send 登记一条请求并创建其答复承诺。
//
// 若目标是待决承诺字段，调用进入等待并持有该承诺的一条引用；调用方
// 同时持有自己答复承诺的一条初始引用。承诺引用在派发、失败或转交时
// 按规则转移或释放。
func (r *Resolver) Send(req Request) (PromiseID, error) {
	if req.ID == "" {
		return "", errors.New("resolver: request id is required")
	}
	if _, ok := r.calls[req.ID]; ok {
		return "", fmt.Errorf("%w: %s", ErrDuplicateRequest, req.ID)
	}
	if req.Target.IsObject() {
		if _, ok := r.objects[req.Target.Object]; !ok {
			return "", fmt.Errorf("%w: %s", ErrUnknownObject, req.Target.Object)
		}
	} else {
		if _, ok := r.promises[req.Target.Promise]; !ok {
			return "", fmt.Errorf("%w: %s", ErrUnknownPromise, req.Target.Promise)
		}
	}
	for _, dep := range req.After {
		if _, ok := r.calls[dep]; !ok {
			return "", fmt.Errorf("%w: after %s", ErrUnknownRequest, dep)
		}
	}

	answer := PromiseID("p:" + req.ID)
	if _, ok := r.promises[answer]; ok {
		return "", fmt.Errorf("%w: promise %s", ErrDuplicateReply, answer)
	}
	r.promises[answer] = &promise{id: answer, kind: pPending, refCount: 1}

	qc := &queuedCall{req: req, status: "pending"}
	if !req.Target.IsObject() {
		// 目标承诺可能已在此前的消息中结清或被提前释放：
		// 仅当其实体承诺仍待决且仍有引用时才持有并登记为等待者，
		// 否则留给 cascade 立即派发或失败。
		if root := r.resolve(req.Target.Promise); root != nil &&
			root.kind == pPending && root.refCount > 0 {
			qc.held = root.id
			qc.waitPath = append(FieldPath{}, req.Target.Path...)
			r.addRef(root.id)
			root.waiters = append(root.waiters, qc)
		}
	}
	r.calls[req.ID] = qc
	r.order = append(r.order, req.ID)

	r.cascade()
	return answer, nil
}

// Cancel 取消一条尚未派发的调用。
//
// 只移除该调用自身并释放它持有的引用，绝不触碰其他调用的请求或引用。
// 已经派发或已经失败/取消的调用返回 ErrUnknownRequest（无法撤销）。
// 依赖该调用的后续调用会在级联中收到 FailureCanceled。
func (r *Resolver) Cancel(id RequestID) error {
	qc, ok := r.calls[id]
	if !ok || qc.status != "pending" {
		return fmt.Errorf("%w: %s", ErrUnknownRequest, id)
	}
	qc.status = "canceled"
	if qc.held != "" {
		r.releaseHeld(qc)
	}
	r.events = append(r.events, Event{Kind: EventFail, Failed: id,
		Failure: Failure{Code: FailureCanceled, Reason: "canceled before dispatch"}})
	r.cascade()
	return nil
}

// Release 处理一条释放消息：调用方放弃对某承诺持有的一条引用。
func (r *Resolver) Release(p PromiseID) error {
	pb, ok := r.promises[p]
	if !ok {
		return fmt.Errorf("%w: %s", ErrUnknownPromise, p)
	}
	if pb.refCount <= 0 {
		return fmt.Errorf("%w: %s", ErrOverReleased, p)
	}
	r.dropRef(p)
	return nil
}

// ReplyObject 用一个具体对象结清承诺答复。
func (r *Resolver) ReplyObject(p PromiseID, obj ObjectID) error {
	pb, ok := r.promises[p]
	if !ok {
		return fmt.Errorf("%w: %s", ErrUnknownPromise, p)
	}
	if _, ok := r.objects[obj]; !ok {
		return fmt.Errorf("%w: %s", ErrUnknownObject, obj)
	}
	if pb.kind != pPending {
		return fmt.Errorf("%w: %s", ErrDuplicateReply, p)
	}
	pb.kind = pObject
	pb.object = obj
	r.cascade()
	return nil
}

// ReplyError 用一个错误结清承诺答复，原因会传播给所有依赖调用。
func (r *Resolver) ReplyError(p PromiseID, reason string) error {
	pb, ok := r.promises[p]
	if !ok {
		return fmt.Errorf("%w: %s", ErrUnknownPromise, p)
	}
	if pb.kind != pPending {
		return fmt.Errorf("%w: %s", ErrDuplicateReply, p)
	}
	pb.kind = pRejected
	pb.failure = Failure{Code: FailureRejected, Reason: reason}
	r.cascade()
	return nil
}

// ReplyForward 把承诺 p 转交给另一（仍可待决的）承诺 target。
//
// p 持有的引用与等待者整体迁移到 target。若转交形成闭环，环上所有承诺
// 都以 FailureCycle 结清，等待者一并收到该失败。
func (r *Resolver) ReplyForward(p, target PromiseID) error {
	pb, ok := r.promises[p]
	if !ok {
		return fmt.Errorf("%w: %s", ErrUnknownPromise, p)
	}
	tb, ok := r.promises[target]
	if !ok {
		return fmt.Errorf("%w: %s", ErrUnknownPromise, target)
	}
	if pb.kind != pPending {
		return fmt.Errorf("%w: %s", ErrDuplicateReply, p)
	}

	// 沿 forward 链收集到链尾实体承诺，检测是否回到链上（含 p 自身）。
	chain := map[PromiseID]bool{p: true}
	cur := tb
	for cur.kind == pForward {
		if chain[cur.id] {
			// cur 已是环上节点，从它开始拒绝整环。
			r.rejectCycle(cur)
			r.cascade()
			return nil
		}
		chain[cur.id] = true
		cur = r.promises[cur.forwardTo]
	}
	// cur 是链尾实体承诺；若它已在链上，则 target 链回到 p（含 p->p 自环）。
	if chain[cur.id] {
		r.rejectCycle(cur)
		r.cascade()
		return nil
	}

	pb.kind = pForward
	pb.forwardTo = cur.id

	// 引用与等待者迁移到链尾实体承诺。
	cur.refCount += pb.refCount
	cur.released = false
	pb.refCount = 0
	pb.released = true
	cur.waiters = append(cur.waiters, pb.waiters...)
	pb.waiters = nil

	r.cascade()
	return nil
}

// rejectCycle 从环上一个承诺出发，把整个 forward 环标记为闭环拒绝。
// 调用时环可能尚未写完（如 p->p 自环时 forwardTo 为空），故用已见集合
// 做防御性遍历，绝不解引用空指针。
func (r *Resolver) rejectCycle(start *promise) {
	loop := map[PromiseID]bool{}
	cur := start
	for cur != nil && !loop[cur.id] {
		loop[cur.id] = true
		if cur.forwardTo == "" {
			break
		}
		cur = r.promises[cur.forwardTo]
	}
	for id := range loop {
		lb := r.promises[id]
		lb.kind = pRejected
		lb.failure = Failure{Code: FailureCycle,
			Reason: "promise forward cycle: " + string(id)}
		lb.forwardTo = ""
	}
}

// ---------------- 输出 ----------------

// Events 返回到目前为止产生的全部事件（派发/失败/释放），按产生顺序。
func (r *Resolver) Events() []Event {
	out := make([]Event, len(r.events))
	copy(out, r.events)
	return out
}

// RefCount 返回某条承诺当前仍有的引用数量；未知承诺返回 -1。
func (r *Resolver) RefCount(p PromiseID) int {
	pb, ok := r.promises[p]
	if !ok {
		return -1
	}
	return pb.refCount
}

// RefCounts 返回所有承诺的当前引用数量快照。
func (r *Resolver) RefCounts() map[PromiseID]int {
	out := make(map[PromiseID]int, len(r.promises))
	for id, pb := range r.promises {
		out[id] = pb.refCount
	}
	return out
}

// IsReleased 报告承诺引用是否曾降到零（提前释放可观测点）。
func (r *Resolver) IsReleased(p PromiseID) bool {
	pb, ok := r.promises[p]
	return ok && pb.released
}

// CallStatus 返回登记调用的当前状态：pending/dispatched/failed/canceled，
// 未知请求返回空串。
func (r *Resolver) CallStatus(id RequestID) string {
	qc, ok := r.calls[id]
	if !ok {
		return ""
	}
	return qc.status
}

// ---------------- 内部机制 ----------------

func (r *Resolver) addRef(p PromiseID) {
	pb := r.promises[p]
	pb.refCount++
	if pb.refCount > 0 {
		pb.released = false
	}
}

// dropRef 释放内部持有的引用（不计协议错误，内部记账不会过度释放）。
// 调用方必须传当前持有引用的实体承诺；forward 节点的引用已在转交时
// 整体迁走，不能再在它上面扣减。
func (r *Resolver) dropRef(p PromiseID) {
	pb := r.promises[p]
	if pb.kind == pForward {
		// 记账不变量被破坏时不应静默吞掉，直接暴露。
		panic("resolver: internal error: dropping ref on forwarded promise " + string(p))
	}
	pb.refCount--
	if pb.refCount == 0 {
		pb.released = true
		// 已结清为对象的承诺：引用归零意味着该对象可释放。
		if pb.kind == pObject {
			r.events = append(r.events, Event{
				Kind: EventRelease, Released: pb.object,
			})
		}
	}
}

// detach 从指定承诺的等待者列表中移除一个调用。
func (r *Resolver) detach(pb *promise, qc *queuedCall) {
	out := pb.waiters[:0]
	for _, w := range pb.waiters {
		if w != qc {
			out = append(out, w)
		}
	}
	pb.waiters = out
}

// resolve 沿 forward 链找到实体承诺。正常输入下写时已消除环，
// 这里保留防御性环检测。
func (r *Resolver) resolve(p PromiseID) *promise {
	seen := map[PromiseID]bool{}
	cur := r.promises[p]
	for cur != nil && cur.kind == pForward {
		if seen[cur.id] {
			return nil
		}
		seen[cur.id] = true
		cur = r.promises[cur.forwardTo]
	}
	return cur
}

// evalResult 描述一次目标求值的结果。
type evalResult int

const (
	evReady       evalResult = iota // 已解析为具体对象
	evWait                          // 仍在等待某承诺
	evRejected                      // 命中被拒绝承诺
	evReleased                      // 命中引用已归零的待决承诺
	evProtocolErr                   // 拓扑/字段错误
)

type evaluation struct {
	result evalResult
	object ObjectID
	waitOn PromiseID
	rest   FieldPath
	fail   Failure
	err    error
}

// evaluate 依据调用当前的等待状态（held/waitPath）做无副作用求值。
// 等待者迁移与剩余路径更新由 cascade 依据返回结果记账。
func (r *Resolver) evaluate(qc *queuedCall) evaluation {
	if qc.held == "" {
		// 尚未挂到任何承诺：从原始目标开始。
		t := qc.req.Target
		if t.IsObject() {
			return r.walkObject(t.Object, t.Path)
		}
		pb := r.resolve(t.Promise)
		if pb == nil {
			return evaluation{result: evProtocolErr, err: fmt.Errorf("%w: %s", ErrUnknownPromise, t.Promise)}
		}
		return r.enter(pb, t.Path)
	}
	// 已挂在某承诺上：该承诺此时应已结清，从其结果继续走剩余路径。
	pb := r.resolve(qc.held)
	if pb == nil {
		return evaluation{result: evProtocolErr, err: fmt.Errorf("%w: %s", ErrUnknownPromise, qc.held)}
	}
	return r.enter(pb, qc.waitPath)
}

// enter 处理“拿到承诺 pb 的结果、随后还要走 path”这一步。
func (r *Resolver) enter(pb *promise, path FieldPath) evaluation {
	switch pb.kind {
	case pRejected:
		return evaluation{result: evRejected, fail: pb.failure}
	case pPending:
		if pb.refCount == 0 {
			return evaluation{result: evReleased}
		}
		return evaluation{result: evWait, waitOn: pb.id, rest: append(FieldPath{}, path...)}
	case pObject:
		return r.walkObject(pb.object, path)
	default:
		return evaluation{result: evProtocolErr, err: errors.New("resolver: unresolved forward chain")}
	}
}

// walkObject 从具体对象出发沿字段路径继续解析；路径中若遇到嵌套承诺，
// 返回带剩余路径的等待结果，待该承诺结清后再继续。
func (r *Resolver) walkObject(start ObjectID, path FieldPath) evaluation {
	curObj := start
	for i, name := range path {
		fields, ok := r.objects[curObj]
		if !ok {
			return evaluation{result: evProtocolErr, err: fmt.Errorf("%w: object %s", ErrUnknownObject, curObj)}
		}
		ref, ok := fields[name]
		if !ok {
			return evaluation{result: evProtocolErr,
				err: fmt.Errorf("%w: %s.%s", ErrMissingField, curObj, name)}
		}
		rest := append(FieldPath{}, path[i+1:]...)
		if ref.IsObject() {
			curObj = ref.Object
			continue
		}
		// 字段里装着另一个承诺：字段引用自身可带相对该承诺答复的
		// 路径，要与外层尚未走完的剩余路径拼接后再进入承诺。
		combined := append(append(FieldPath{}, ref.Path...), rest...)
		pb := r.resolve(ref.Promise)
		if pb == nil {
			return evaluation{result: evProtocolErr, err: fmt.Errorf("%w: %s", ErrUnknownPromise, ref.Promise)}
		}
		switch pb.kind {
		case pObject:
			// 承诺已结清为对象：从该对象继续走拼接后的路径。
			return r.walkObject(pb.object, combined)
		default:
			// 待决/被拒绝/转发链异常统一交给 enter 处理。
			return r.enter(pb, combined)
		}
	}
	return evaluation{result: evReady, object: curObj}
}

// checkPrereqs 校验 After 顺序约束；返回失败原因与是否可派发。
func (r *Resolver) checkPrereqs(qc *queuedCall) (Failure, bool) {
	for _, dep := range qc.req.After {
		d := r.calls[dep]
		switch d.status {
		case "dispatched":
			continue
		case "failed", "canceled":
			code := FailureRejected
			if d.status == "canceled" {
				code = FailureCanceled
			}
			return Failure{Code: code,
				Reason: fmt.Sprintf("prerequisite %s %s", dep, d.status)}, false
		default:
			return Failure{}, false // 前件仍 pending
		}
	}
	return Failure{}, true
}

// cascade 反复扫描等待中的调用，派发/失败/迁移等待者，直到不动点。
func (r *Resolver) cascade() {
	for {
		changed := false
		for _, id := range r.order {
			qc := r.calls[id]
			if qc.status != "pending" {
				continue
			}
			// 1) 顺序约束先判定：失败前件直接传播。
			if fail, ok := r.checkPrereqs(qc); !ok {
				if fail.Code != "" {
					r.failCall(qc, fail)
					changed = true
				}
				break
			}
			// 2) 目标求值。
			ev := r.evaluate(qc)
			switch ev.result {
			case evReady:
				r.dispatch(qc, ev.object)
				changed = true
			case evRejected:
				r.failCall(qc, ev.fail)
				changed = true
			case evReleased:
				r.failCall(qc, Failure{Code: FailureCanceled,
					Reason: "target promise released before settlement"})
				changed = true
			case evWait:
				if qc.held != ev.waitOn {
					// 承诺转交或首次挂起：先释放旧持有，再把引用与
					// 等待者登记迁到新的实体承诺。命中该承诺后仍需走
					// 的剩余路径由求值结果给出，登记到 waitPath。
					if qc.held != "" {
						r.releaseHeld(qc)
					}
					qc.held = ev.waitOn
					qc.waitPath = ev.rest
					r.addRef(ev.waitOn)
					r.promises[ev.waitOn].waiters =
						append(r.promises[ev.waitOn].waiters, qc)
					changed = true
				}
			case evProtocolErr:
				r.failCall(qc, Failure{Code: FailureRejected, Reason: ev.err.Error()})
				changed = true
			}
			if changed {
				break // 重新从最早登记的调用开始，保证顺序确定
			}
		}
		if !changed {
			return
		}
	}
}

// normalizeHeld 把 held 沿 forward 链解析到当前实体承诺并回写，
// 返回该实体承诺；调用已不持有引用时返回 nil。
func (r *Resolver) normalizeHeld(qc *queuedCall) *promise {
	if qc.held == "" {
		return nil
	}
	root := r.resolve(qc.held)
	if root == nil {
		return nil
	}
	qc.held = root.id
	return root
}

// releaseHeld 摘除等待者登记并释放该调用持有的一条承诺引用。
func (r *Resolver) releaseHeld(qc *queuedCall) {
	root := r.normalizeHeld(qc)
	if root == nil {
		qc.held = ""
		return
	}
	if root.kind == pPending {
		r.detach(root, qc)
	}
	r.dropRef(root.id)
	qc.held = ""
}

func (r *Resolver) dispatch(qc *queuedCall, obj ObjectID) {
	if qc.held != "" {
		r.releaseHeld(qc)
	}
	qc.status = "dispatched"
	r.events = append(r.events, Event{
		Kind: EventCall, Call: qc.req.ID, Object: obj, Method: qc.req.Method,
	})
}

func (r *Resolver) failCall(qc *queuedCall, f Failure) {
	if qc.held != "" {
		r.releaseHeld(qc)
	}
	qc.status = "failed"
	r.events = append(r.events, Event{Kind: EventFail, Failed: qc.req.ID, Failure: f})
}
