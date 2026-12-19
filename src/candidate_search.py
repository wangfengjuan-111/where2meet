"""候选地点分页检索、去重及路线查询的地理优先级。"""
import math
from dataclasses import dataclass
from typing import Optional

from .arrival_range import common_bounds, in_common_range


VENUE_CATEGORIES = {
    "不限类别": "",
    "餐饮美食": "050000",
    "休闲娱乐": "080000",
    "景区公园": "110000",
    "购物场所": "060000",
}


def straight_line_distance(origin, destination):
    """同城近似直线距离，仅用于确定路线请求的优先级。"""
    try:
        lon1, lat1 = map(float, origin.split(","))
        lon2, lat2 = map(float, destination.split(","))
    except (AttributeError, ValueError):
        return math.inf
    scale = math.cos(math.radians((lat1 + lat2) / 2))
    return 111000 * math.hypot((lon1 - lon2) * scale, lat1 - lat2)


@dataclass(frozen=True)
class VenueFilters:
    min_rating: Optional[float] = None
    min_cost: Optional[float] = None
    max_cost: Optional[float] = None
    include_unknown: bool = False

    def __post_init__(self):
        for value in (self.min_rating, self.min_cost, self.max_cost):
            if value is not None and (type(value) not in (int, float)
                                      or not 0 <= value < math.inf):
                raise ValueError("评分与人均消费须为非负数字，或留空。")
        if self.min_rating is not None and self.min_rating > 5:
            raise ValueError("最低评分不能超过 5 分。")
        if self.min_cost is not None and self.max_cost is not None and self.min_cost > self.max_cost:
            raise ValueError("人均消费下限不能高于上限。")
        if type(self.include_unknown) is not bool:
            raise ValueError("请指定是否保留信息不全的地点。")

    def rejection(self, place):
        """每个地点仅计一个原因。已知值不达标时，保留未知值的选项不生效。"""
        rating, cost = place.business.rating, place.business.cost
        if self.min_rating is not None and rating is not None and rating < self.min_rating:
            return "rating"
        if cost is not None and ((self.min_cost is not None and cost < self.min_cost)
                                 or (self.max_cost is not None and cost > self.max_cost)):
            return "cost"
        cost_required = self.min_cost is not None or self.max_cost is not None
        if not self.include_unknown and ((self.min_rating is not None and rating is None)
                                         or (cost_required and cost is None)):
            return "unknown"
        return None


class CandidatePages:
    """按高德分页顺序读取候选地点，持续去重。"""

    def __init__(self, keyword, types="", ranges=None, filters=None):
        self.keyword = keyword
        self.types = types
        self.ranges = ranges
        self.polygon = common_bounds(ranges) if ranges is not None else None
        self.pages_read = 0
        self.seen = set()
        self.filters = filters or VenueFilters()
        self.excluded = {"rating": 0, "cost": 0, "unknown": 0}
        self.snapshots = []  # 保留未按商业信息筛选的原始页，放宽条件后可以重用。
        self.batches = []    # 实验回放只使用本次纳入路线比较的地点。
        self.cached_batches = ()
        self.exhausted = ranges is not None and self.polygon is None

    def read_next(self, client):
        if self.exhausted:
            return []
        page = self.pages_read + 1
        if page <= len(self.cached_batches):
            places, raw_count = self.cached_batches[page-1]
        elif self.ranges is None:
            places, raw_count = client.search_page(self.keyword, self.types, page)
        else:
            places, raw_count = client.polygon_search(self.polygon, self.keyword, self.types, page)
        self.snapshots.append((tuple(places), raw_count))
        self.pages_read = page
        # 高德的 POI 搜索每页最多 25 条，page_num 支持 1 到 100。
        self.exhausted = raw_count < 25 or page >= 100
        candidates = []
        for place in places:
            identity = place.uid or (place.name, place.location)
            if identity in self.seen:
                continue
            if self.ranges is not None and not in_common_range(place.route_location, self.ranges):
                continue
            self.seen.add(identity)
            reason = self.filters.rejection(place)
            if reason:
                self.excluded[reason] += 1
            else:
                candidates.append(place)
        self.batches.append((tuple(candidates), raw_count))
        return candidates
