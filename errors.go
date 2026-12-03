package segmentlog

import "errors"

// 模块内所有可判定的哨兵错误。调用方使用 errors.Is 进行分类。
var (
	// ErrInvalidSeed 创世密钥长度或内容非法。
	ErrInvalidSeed = errors.New("segmentlog: invalid genesis seed")
	// ErrAlreadyInitialized 目录中已存在写端状态或段文件，不能重复 Create。
	ErrAlreadyInitialized = errors.New("segmentlog: writer already initialized")
	// ErrNotInitialized 目录中不存在写端状态。
	ErrNotInitialized = errors.New("segmentlog: writer state not found")
	// ErrCorruptState 写端状态文件内容自相矛盾或无法解析。
	ErrCorruptState = errors.New("segmentlog: corrupt writer state")
	// ErrCorruptLog 段日志或回执帧结构损坏（魔数、长度、编码不合法）。
	ErrCorruptLog = errors.New("segmentlog: corrupt log frame")
	// ErrClosed 写端已关闭或在模拟崩溃后被标记为不可用。
	ErrClosed = errors.New("segmentlog: writer closed")
	// ErrAlreadySealed 当前时段的封段回执已存在，不能重复封段。
	ErrAlreadySealed = errors.New("segmentlog: segment already sealed")
	// ErrUnsealed 待验证段缺少封段回执，时段尚未封存。
	ErrUnsealed = errors.New("segmentlog: segment is not sealed")
	// ErrMaterialMissing 验证材料包中缺少对应时段的材料。
	ErrMaterialMissing = errors.New("segmentlog: verification material missing")
	// ErrSpliced 记录或回执认证失败、摘要链断裂、内容被卷接/篡改。
	ErrSpliced = errors.New("segmentlog: segment spliced or tampered")
	// ErrTruncated 段内现存记录数少于封段回执固定的条数，尾部被截去。
	ErrTruncated = errors.New("segmentlog: segment truncated")
	// ErrLinkBroken 时段之间的回执链接或密钥承诺对不上，前后卷接错误。
	ErrLinkBroken = errors.New("segmentlog: segment linkage broken")
	// ErrPayloadTooLarge 单条载荷超过允许的上限。
	ErrPayloadTooLarge = errors.New("segmentlog: payload too large")
	// ErrSimulatedCrash 故障注入钩子模拟的断电，调用方应丢弃该写端实例并重新 Open。
	ErrSimulatedCrash = errors.New("segmentlog: simulated power loss")
	// ErrNotExist 指定时段的文件不存在。
	ErrNotExist = errors.New("segmentlog: file not found")
)
