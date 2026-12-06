// Package resolver 为消息中间件实现承诺引用（promise pipelining）解析器。
//
// 调用方可以在一个远程请求的答复尚未返回之前，就把后续调用发送到“该答复
// 某个结果字段”上。本包负责登记这些调用，等待承诺（待决答复）结清后把
// 字段路径解析成具体对象再派发，并维护每条承诺的引用计数，以便及时发现
// 提前释放。
package resolver

// RequestID 标识一条由调用方发起的远程调用请求。
type RequestID string

// ObjectID 标识中间件拓扑中的一个具体远程对象。
type ObjectID string

// PromiseID 标识一个待决答复承诺。每个请求发送后都会产生一个对应承诺，
// 调用方凭该承诺在其结果字段上继续管道化调用。
type PromiseID string

// FieldPath 是相对某个答复对象的字段路径，空路径表示对象本身。
type FieldPath []string

// Ref 是请求目标：一个具体对象，或某条待决答复承诺的某个结果字段。
type Ref struct {
	// Object 非空时表示目标已经是具体对象，此时 Promise/Path 必须为空。
	Object ObjectID
	// Promise 非空时表示目标指向某条待决答复（或其字段）。
	Promise PromiseID
	// Path 是相对承诺答复根对象的字段路径，可为空。
	Path FieldPath
}

// IsObject 报告该引用是否指向具体对象。
func (r Ref) IsObject() bool { return r.Object != "" }

// Request 是一条登记进中间件的远程调用。
type Request struct {
	ID     RequestID
	Target Ref
	// Method 仅用于在派发事件中原样回显，不参与解析。
	Method string
	// After 给出调用方声明的先后约束：本调用必须在这些请求都派发之后
	// 才能派发。空切片表示无额外约束（仍受目标解析完成的约束）。
	After []RequestID
}

// FailureCode 区分调用失败的来源。
type FailureCode string

const (
	// FailureRejected 前件答复以错误结清，原因沿依赖传播。
	FailureRejected FailureCode = "rejected"
	// FailureCanceled 本调用在派发前被取消，或依赖了被取消的调用。
	FailureCanceled FailureCode = "canceled"
	// FailureCycle 承诺转交给仍待决的承诺并形成闭环，无法结清。
	FailureCycle FailureCode = "cycle"
)

// Failure 记录一次调用失败及其原因。
type Failure struct {
	Code   FailureCode
	Reason string
}

// EventKind 区分派发事件流中的事件类型。
type EventKind string

const (
	// EventCall 表示一条登记调用真正派发到了具体对象上。
	EventCall EventKind = "call"
	// EventFail 表示一条登记调用因前件失败/取消/闭环而结清为失败，
	// 永远不会再派发。
	EventFail EventKind = "fail"
	// EventRelease 表示某个对象的引用计数归零被释放。
	EventRelease EventKind = "release"
)

// Event 是解析器输出的实际派发/结清/释放事件，严格按产生顺序排列。
type Event struct {
	Kind EventKind
	// Kind == EventCall 时填写。
	Call   RequestID
	Object ObjectID
	Method string
	// Kind == EventFail 时填写。
	Failed  RequestID
	Failure Failure
	// Kind == EventRelease 时填写。
	Released ObjectID
}
