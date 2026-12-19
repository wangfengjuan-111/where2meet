"""从单设施选址的非支配方案中按 ε 约束选择地点。"""
from dataclasses import dataclass
from math import isfinite
from numbers import Integral


@dataclass(frozen=True)
class Solution:
    index: int
    minimum_latest_seconds: int
    latest_seconds: int
    worst_seconds: int
    total_seconds: int

    @property
    def minimum_worst_seconds(self):
        """兼容原有的同时出发界面。"""
        return self.minimum_latest_seconds


def solve(time_matrix, epsilon_seconds=0, offsets=None):
    """接收 T[i][j] 形式的非负整数耗时矩阵，返回候选地点列索引及目标值。

    输入已满足硬约束。第一阶段最小化到齐时间；第二阶段在公平性上限内最小化总耗时。
    总耗时相同时优先选择到齐时间更早的地点，再按输入列顺序确定结果。
    """
    rows = [tuple(row) for row in time_matrix]
    if not rows or not rows[0]:
        raise ValueError("耗时矩阵必须包含至少一位成员和一个候选地点。")
    count = len(rows[0])
    if any(len(row) != count for row in rows):
        raise ValueError("每位成员必须对应相同数量的候选地点。")
    if any(not isinstance(t, Integral) or t < 0 for row in rows for t in row):
        raise ValueError("交通耗时必须是非负整数秒。")
    if not isfinite(epsilon_seconds) or epsilon_seconds < 0:
        raise ValueError("到齐时间容忍度必须为有限非负值。")

    columns = list(zip(*rows))
    totals = [sum(column) for column in columns]
    offsets = tuple(offsets) if offsets is not None else (0,) * len(rows)
    if len(offsets) != len(rows) or any(not isinstance(d, Integral) or d < 0 for d in offsets):
        raise ValueError("请为每位成员提供非负整数秒的出发偏移。")
    latest = [max(d + t for d, t in zip(offsets, column)) for column in columns]
    minimum = min(latest)
    index = min((j for j in range(count) if latest[j] <= minimum + epsilon_seconds),
                key=lambda j: (totals[j], latest[j], j))
    return Solution(index, minimum, latest[index], max(columns[index]), totals[index])


def solve_plans(plans, slack_minutes):
    """将候选方案转换为成员 × 地点耗时矩阵，返回所选方案及求解信息。"""
    ordered = sorted(plans, key=lambda p: p.place.name)
    columns = [tuple(trip.seconds for trip in plan.trips) for plan in ordered]
    if columns and any(len(column) != len(columns[0]) for column in columns):
        raise ValueError("每个候选地点必须包含相同数量的成员路线。")
    if any(p.offsets != ordered[0].offsets for p in ordered):
        raise ValueError("所有地点必须使用相同的出发时刻。")
    solution = solve(zip(*columns), epsilon_seconds=slack_minutes * 60,
                     offsets=(ordered[0].offsets or None) if ordered else None)
    return ordered[solution.index], solution
