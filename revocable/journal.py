"""只追加事件日志：样本原文入库后封存的唯一落盘位置。

设计要点：

* 每条事件一行 JSON，append 写入后 flush + fsync，进程崩溃也不会出现
  半行（单行写入小于常规管道原子性限制，且 fsync 保证落盘）。
* 运行态不持有样本原文，重建状态时按顺序重放本日志即可。
* 重放天然幂等：存储层对重复授权、迟到撤回都按当前生效版本判断。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator

from .events import Event, event_from_dict


class Journal:
    """JSON Lines 只追加日志。"""

    def __init__(self, path: str):
        self.path = path
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        # 行缓冲文本模式；显式 flush + fsync 保证崩溃一致性。
        self._fh = open(path, "a", encoding="utf-8", buffering=1)

    def append(self, event: Event) -> None:
        line = json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True)
        self._fh.write(line + "\n")
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def replay(self) -> Iterator[Event]:
        # 重放走独立文件句柄，绝不修改日志。
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    yield event_from_dict(json.loads(line))
                except (ValueError, KeyError) as exc:
                    raise ValueError(
                        f"日志第 {line_no} 行损坏，无法重放: {exc}"
                    ) from exc

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._fh.close()

    def __enter__(self) -> "Journal":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
