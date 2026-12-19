"""同一自然日出发。偏移量和截止时间都以最早出发时刻为零点。"""
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional


@dataclass(frozen=True)
class Schedule:
    offsets: tuple
    limits: tuple
    deadline: Optional[int] = None
    max_wait: Optional[int] = None

    def __post_init__(self):
        if not self.offsets or len(self.offsets) != len(self.limits) or min(self.offsets) != 0:
            raise ValueError("每人需要出发偏移与单程上限，最早出发偏移必须为零。")
        if self.max_wait is not None and self.max_wait < 0:
            raise ValueError("等候上限不能为负。")
        if any(limit is not None and limit < 0 for limit in self.limits):
            raise ValueError("单程上限不能为负。")

    def departure(self, base, i):
        if self.offsets[i] and base is None:
            raise ValueError("错峰出发需要指定日期与时间。")
        return base + timedelta(seconds=self.offsets[i]) if base else None

    def limit(self, i):
        cap = self.limits[i]
        if self.deadline is None:
            return cap
        remaining = self.deadline - self.offsets[i]
        return min(cap, remaining) if cap is not None else remaining

    def accepts(self, i, seconds):
        limit = self.limit(i)
        return limit is None or seconds <= limit
