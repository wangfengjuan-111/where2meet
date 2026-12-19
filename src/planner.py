"""比较多人到各候选地点的最快公共交通方案，内部时间单位均为秒。"""
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class Business:
    business_area: str = ""
    opentime_today: str = ""
    opentime_week: str = ""
    tel: str = ""
    tag: str = ""
    rating: Optional[float] = None
    cost: Optional[float] = None
    parking_type: str = ""
    alias: str = ""


@dataclass(frozen=True)
class Photo:
    title: str
    url: str


@dataclass(frozen=True)
class Place:
    name: str
    location: str = ""
    address: str = ""
    uid: str = ""
    cost: str = ""
    business: Business = Business()
    photos: Tuple[Photo, ...] = ()
    navigation_location: str = ""

    @property
    def label(self):
        return " · ".join(s for s in (self.name, self.address) if s)

    @property
    def route_location(self):
        return self.navigation_location or self.location


@dataclass(frozen=True)
class Journey:
    seconds: int
    legs: Tuple[str, ...] = ()
    walk_m: Optional[int] = None
    fare: Optional[float] = None


@dataclass(frozen=True)
class Plan:
    place: Place
    trips: Tuple[Journey, ...]
    offsets: Tuple[int, ...] = ()

    @property
    def latest(self):
        """相对最早出发时刻的到齐时间，不等于最长单程。"""
        if not self.offsets:
            return self.worst
        return max(d + trip.seconds for d, trip in zip(self.offsets, self.trips))

    @property
    def total(self):
        return sum(t.seconds for t in self.trips)

    @property
    def worst(self):
        return max(t.seconds for t in self.trips)


def dominates(plan, worst, total):
    """严格支配目标值或其下界，保留目标完全相同的地点。"""
    return (plan.latest <= worst and plan.total <= total
            and (plan.latest < worst or plan.total < total))


class ParetoFrontier:
    """随着完整路线方案出现，增量维护非支配地点。"""

    def __init__(self):
        self.plans = []

    def dominator(self, worst, total):
        return next((p for p in self.plans if dominates(p, worst, total)), None)

    def add(self, plan):
        if self.dominator(plan.latest, plan.total) is None:
            self.plans = [p for p in self.plans if not dominates(plan, p.latest, p.total)]
            self.plans.append(plan)


def frontier(plans):
    """按到齐时间递增扫描，保留非支配解（同分地点均保留）。"""
    best = None
    for plan in sorted(plans, key=lambda p: (p.latest, p.total, p.place.name)):
        if best is None or plan.total < best.total:
            best = plan
            yield plan
        elif (plan.latest, plan.total) == (best.latest, best.total):
            yield plan


def choose(plans, slack_minutes):
    """在帕累托前沿上按 ε 约束选择最佳候选方案。"""
    from .solver import solve_plans

    plan, _ = solve_plans(list(frontier(plans)), slack_minutes)
    return plan


def demo():
    # 人工算例，仅用于验证时间和公平性计算。
    return [
        Plan(Place(name), tuple(Journey(m * 60) for m in minutes))
        for name, minutes in [
            ("示例地点甲", (19, 40, 61)),
            ("示例地点乙", (29, 45, 52)),
            ("示例地点丙", (33, 49, 47)),
            ("示例地点丁", (34, 48, 54)),
        ]
    ]
