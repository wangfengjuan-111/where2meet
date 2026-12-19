"""逐页处理，预算中断后复用路线与组内顺序。"""
from dataclasses import dataclass
from random import Random

from .candidate_search import straight_line_distance
from .planner import ParetoFrontier, Place, Plan
from .schedule import Schedule


QUERY_STRATEGIES = {"adaptive": "跨页优先 + 到齐时间剪枝",
                    "pareto": "距离优先 + 帕累托剪枝", "distance": "距离优先",
                    "random": "随机搜索", "enumeration": "顺序枚举"}


@dataclass(frozen=True)
class Pruned:
    place: Place
    witness: Place
    evaluated_members: int
    lower_worst: int  # 到齐时间下界，同时出发时等于最长单程下界
    lower_total: int


@dataclass
class MatrixResult:
    plans: list
    rejected: list
    pruned: list
    frontier: list
    over_limit: list
    waiting: list


class MatrixSearch:
    def __init__(self, origins, departure, max_seconds=None, schedule=None,
                 strategy="pareto", seed=42):
        if not origins or strategy not in QUERY_STRATEGIES:
            raise ValueError("起点不能为空，策略必须有效。")
        self.origins = tuple(origins)
        self.departure = departure
        self.max_seconds = max_seconds
        self.schedule = schedule or Schedule((0,) * len(origins), (max_seconds,) * len(origins))
        if len(self.schedule.offsets) != len(origins):
            raise ValueError("出发时刻与成员数量不一致。")
        self.strategy = strategy
        self.random = Random(seed)
        self._queue = []
        self.deferred = []
        self.slack_seconds = None
        self.plans = []
        self.rejected = []
        self.pruned = []
        self.over_limit = []
        self.waiting = []
        self.front = ParetoFrontier()
        self.routes = {}

    @property
    def pending(self):
        return [place for group, _ in self._queue for place in group]

    @property
    def result(self):
        return MatrixResult(self.plans, self.rejected, self.pruned,
                            self.front.plans, self.over_limit, self.waiting)

    def add_candidates(self, candidates):
        groups = {}
        for index, place in enumerate(candidates):
            groups.setdefault(place.route_location or index, []).append(place)
        batch = []
        for group in groups.values():
            distances = [straight_line_distance(p.location, group[0].route_location)
                         for p in self.origins]
            order = list(range(len(self.origins)))
            if self.strategy == "random":
                self.random.shuffle(order)
            elif self.strategy != "enumeration":
                order.sort(key=lambda i: -distances[i])
            batch.append(((max(distances), sum(distances)), group, order))
        if self.strategy == "random":
            self.random.shuffle(batch)
        elif self.strategy != "enumeration":
            batch.sort(key=lambda entry: entry[0])
        self._queue.extend((group, order) for _, group, order in batch)

        if self.strategy == "adaptive":
            self._rank_pool()

    def _rank_pool(self):
        """24 km/h 仅作排序的尺度换算，绝不当作速度上限。"""
        def priority(entry):
            group, order = entry
            place = group[0]
            estimate = [straight_line_distance(o.location, place.route_location) * 0.15
                        for o in self.origins]
            arrivals = [d+t for d, t in zip(self.schedule.offsets, estimate)]
            # 优先复用缓存，再验证预计最晚到达的人。
            order.sort(key=lambda i: (self.key(i, place) not in self.routes, -arrivals[i]))
            cached = all(self.key(i, place) in self.routes for i in order)
            return (not cached, max(arrivals) + 0.5 * sum(estimate)/len(order))
        self._queue.sort(key=priority)

    @property
    def active(self):
        return bool(self._queue)

    def cutoff(self, slack_seconds):
        if slack_seconds is None or not self.front.plans:
            return float("inf")
        return min(p.latest for p in self.front.plans) + slack_seconds

    def set_slack(self, slack_seconds):
        """放宽 ε 后恢复可能重新进入范围的终点。保留已查的路线。"""
        self.slack_seconds = slack_seconds
        if not self.deferred:
            return
        cutoff = self.cutoff(slack_seconds)
        resumed = [(group, order) for lower, group, order in self.deferred if lower <= cutoff]
        if resumed:
            self.deferred = [entry for entry in self.deferred if entry[0] > cutoff]
            self._queue.extend(resumed)
            self._rank_pool()

    def key(self, i, place):
        return (self.origins[i].location, place.route_location,
                self.schedule.departure(self.departure, i))

    def _evaluate(self, client, group, order, progress):
        place = group[0]
        trips = [None] * len(order)
        lower_latest = max(self.schedule.offsets)
        lower_total = 0
        earliest_seen = float("inf")
        failure = None
        if self.strategy == "adaptive":
            order.sort(key=lambda i: self.key(i, place) not in self.routes)
        for evaluated, i in enumerate(order, 1):
            start = self.origins[i]
            progress(place, i)
            key = self.key(i, place)
            # 网络失败时不缓存，调用方保留本组，续查时重试。
            if not key[0] or not key[1]:
                trip = client.transit(start, place, key[2])
            else:
                if key not in self.routes:
                    self.routes[key] = client.transit(start, place, key[2])
                trip = self.routes[key]
            if trip is None:
                failure = failure or (self.rejected, start.name, "未返回可用的公交或地铁方案")
            elif not self.schedule.accepts(i, trip.seconds):
                failure = failure or (self.over_limit, start.name, trip.seconds)
            if failure:
                if self.strategy != "enumeration":
                    break
                continue
            trips[i] = trip
            arrival = self.schedule.offsets[i] + trip.seconds
            lower_latest = max(lower_latest, arrival)
            earliest_seen = min(earliest_seen, arrival)
            lower_total += trip.seconds
            # 未查询的人只会扩大到达时间范围，不能缩短已知等候下界。
            wait = lower_latest - earliest_seen
            if self.schedule.max_wait is not None and wait > self.schedule.max_wait:
                failure = (self.waiting, place.name, wait)
                if self.strategy != "enumeration":
                    break
                continue
            if self.strategy in ("pareto", "adaptive") and evaluated < len(order):
                bound = lower_total
                if self.strategy == "adaptive" and self.schedule.max_wait is not None:
                    # 可行的每位成员必须在到齐时间减去等候上限以后抵达。
                    earliest_allowed = lower_latest - self.schedule.max_wait
                    for j in order[evaluated:]:
                        required = max(0, earliest_allowed - self.schedule.offsets[j])
                        if not self.schedule.accepts(j, required):
                            cap = self.schedule.limit(j)
                            excess = lower_latest - self.schedule.offsets[j] - cap
                            self.waiting.extend((p.name, self.origins[j].name, excess) for p in group)
                            return
                        bound += required
                witness = self.front.dominator(lower_latest, bound)
                if witness is not None:
                    self.pruned.extend(Pruned(p, witness.place, evaluated, lower_latest, bound)
                                       for p in group)
                    return
                # 当前最早到齐只会降低。超过当前 ε 窗口的点不能改变任一阶段的解。
                if self.strategy == "adaptive" and lower_latest > self.cutoff(self.slack_seconds):
                    self.deferred.append((lower_latest, group, order))
                    return
        if failure:
            target, name, reason = failure
            target.extend((p.name, name, reason) for p in group)
            return
        for p in group:
            plan = Plan(p, tuple(trips), self.schedule.offsets)
            self.plans.append(plan)
            self.front.add(plan)

    def advance(self, client, progress, one_group=False):
        while self._queue:
            self._evaluate(client, *self._queue[0], progress)
            self._queue.pop(0)
            if one_group:
                break


def compare(client, origins, candidates, departure, progress, max_seconds=None):
    search = MatrixSearch(origins, departure, max_seconds)
    search.add_candidates(candidates)
    search.advance(client, progress)
    return search.result
