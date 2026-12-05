package mailreplay

import (
	"encoding/json"
	"fmt"
	"os"
)

// ParseScenario 从 JSON 字节解析投递树场景。JSON 结构与 Scenario/Notice/Event
// 的公开字段标签一致（见 model.go），例如：
//
//	{
//	  "notice": {"subject": "...", "paragraphs": ["..."], "to": ["a@x"], "bcc": ["b@x"]},
//	  "events": [
//	    {"id": "e1", "kind": "deliver", "deliver": {"ref": "c1", "mailbox": "a@x"}}
//	  ]
//	}
//
// 解析只做反序列化；引用完整性、事件顺序与截止点由 Replay 校验。
func ParseScenario(data []byte) (*Scenario, error) {
	var sc Scenario
	if err := json.Unmarshal(data, &sc); err != nil {
		return nil, fmt.Errorf("mailreplay: parse scenario JSON: %w", err)
	}
	return &sc, nil
}

// LoadScenarioFile 从本地 JSON 文件读取场景（仅读取用户给定的本地路径，
// 库本身不发起任何网络访问）。
func LoadScenarioFile(path string) (*Scenario, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("mailreplay: read scenario file %q: %w", path, err)
	}
	return ParseScenario(data)
}

// MarshalScenario 把场景序列化为缩进 JSON，便于保存合成夹具或审计输入。
func MarshalScenario(sc Scenario) ([]byte, error) {
	data, err := json.MarshalIndent(sc, "", "  ")
	if err != nil {
		return nil, fmt.Errorf("mailreplay: marshal scenario JSON: %w", err)
	}
	return append(data, '\n'), nil
}
