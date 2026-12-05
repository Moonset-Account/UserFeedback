// Package retention 实现保留期转换（retention transformation）规划器。
//
// 背景：多份用途共用同一份原始表单。每项用途有自己的截止时间、需要回答的
// 查询，以及到期后必须“不可再区分”的原始表单对。候选存储项既包括原始字段，
// 也包括由有限确定性派生表计算得到的派生值，每项均有体积。规划器在每个
// 截止点选择最省空间的下一版记录：
//
//   - 仍有效的用途必须能准确回答其全部指定查询；
//   - 已到期用途声明的每一对表单在新版本中得到完全相同的存储结果；
//   - 迁移只能依赖前一版仍保留（或可由其重新派生）的值；
//   - 在若干连续截止点上使总占用最小，并逐次给出旧记录到新记录的映射。
//
// 本包只处理合成数据上的确定性、防御性保留期判断，不涉及任何真实账户、
// 设备或外部系统。
package retention

// Item 是一个候选存储项。
//
// 原始字段的 Inputs 必须为空；派生项的 Inputs 列出计算它所依赖的其它
// 存储项（原始字段或更早的派生项），Fn 为确定性派生函数名（见
// DerivationFuncs）。Size 为该项的存储体积，必须为非负整数。
type Item struct {
	ID     string
	Size   int
	Fn     string
	Inputs []string
}

// Form 是一份原始表单：字段/存储项 ID 到该表单上取值的映射。
// 派生项的值由派生表统一计算，调用方只需提供原始字段取值。
type Form struct {
	ID     string
	Values map[string]int64
}

// Query 是一项用途必须准确回答的查询，以“所需存储项 ID 列表”表达：
// 只要这些项在当前版本中被保留或可由保留值重新派生，查询即可准确回答。
type Query struct {
	ID    string
	Needs []string
}

// IdentityPair 声明用途到期后必须不可再区分的一对原始表单。
type IdentityPair struct {
	FormA string
	FormB string
}

// Purpose 是一种表单用途。
type Purpose struct {
	ID       string
	Deadline int64
	Queries  []Query
	// MergePairs 为该用途到期后必须得到相同存储结果的表单对。
	MergePairs []IdentityPair
}

// VersionWeight 给出一个版本区间的占用权重（该版本持续的时间单位数）。
// 若输入未提供权重，规划器按相邻截止点的时间差自动推导，末版默认权重 1。
type VersionWeight struct {
	Deadline int64
	Weight   int64
}

// Input 是保留期转换问题的完整输入。
type Input struct {
	Items    []Item
	Forms    []Form
	Purposes []Purpose
	Weights  []VersionWeight
}

// Action 描述一次迁移中单个存储项的处理方式。
type Action struct {
	ItemID   string
	Retained bool   // true：继续保留；false：丢弃
	Source   string // 新保留项的来源："retained"（前一版直接保留）或 "derived:<fn>"
}

// VersionPlan 是一个版本的规划结果。
type VersionPlan struct {
	// Deadline 为该版本生效的截止点；-1 表示首个（初始）版本。
	Deadline int64
	// Stored 为该版本物理保留的存储项 ID（字典序）。
	Stored []string
	// ActivePurposes 为在该版本仍然有效的用途 ID（字典序）。
	ActivePurposes []string
	// TotalSize 为该版本单份记录的体积（Stored 中各项 Size 之和）。
	TotalSize int
	// Weight 为该版本区间的占用权重。
	Weight int64
	// Records 为每份表单在该版本的实际存储结果（按表单 ID 字典序）。
	Records []Record
}

// Record 是一份表单在某一版本中的存储结果：保留项 ID 到取值的映射。
type Record struct {
	FormID string
	Values map[string]int64
}

// Migration 是相邻两个版本之间的逐表单迁移方案。
type Migration struct {
	FromDeadline int64
	ToDeadline   int64
	// Actions 按存储项 ID 字典序给出每个项的保留/丢弃及来源。
	Actions []Action
	// RecordMapping 为每份表单从旧记录到新记录的映射。
	RecordMapping []RecordMapping
}

// RecordMapping 是一份表单的旧记录 -> 新记录映射。
type RecordMapping struct {
	FormID    string
	OldValues map[string]int64
	NewValues map[string]int64
}

// Plan 是完整的可执行保留期转换方案。
type Plan struct {
	Versions       []VersionPlan
	Migrations     []Migration
	TotalOccupancy int64
}
