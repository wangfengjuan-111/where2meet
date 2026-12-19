"""同一批候选、同一耗时矩阵、同一累计预算。所有回放均离线执行。"""
from dataclasses import dataclass, replace
from datetime import datetime
from math import hypot
from random import Random
from statistics import mean

from .amap import RequestBudgetExceeded
from .planner import Journey, Place, Plan, frontier
from .route_matrix import QUERY_STRATEGIES
from .schedule import Schedule
from .search_service import SearchSession
from .solver import solve_plans


@dataclass
class Dataset:
    origins: tuple
    batches: list
    departure: datetime
    schedule: Schedule
    routes: dict

    @classmethod
    def recorded(cls, search):
        m = search.matrix
        if not search.complete or any(m.key(i, p) not in m.routes
                for batch, _ in search.candidates.batches for p in batch
                for i in range(len(m.origins))):
            return None
        routes = {m.key(i,p): m.routes[m.key(i,p)] for batch, _ in search.candidates.batches
                  for p in batch for i in range(len(m.origins))}
        return cls(m.origins, search.candidates.batches, m.departure, m.schedule, routes)

    def reference(self):
        feasible = []
        for batch, _ in self.batches:
            for p in batch:
                trips = tuple(self.routes[o.location, p.route_location,
                                          self.schedule.departure(self.departure, i)]
                              for i, o in enumerate(self.origins))
                if all(t and self.schedule.accepts(i, t.seconds) for i, t in enumerate(trips)):
                    plan = Plan(p, trips, self.schedule.offsets)
                    earliest = min(d+t.seconds for d, t in zip(plan.offsets, trips))
                    if self.schedule.max_wait is None or plan.latest-earliest <= self.schedule.max_wait:
                        feasible.append(plan)
        return list(frontier(feasible))


class ReplayClient:
    def __init__(self, data):
        self.data = data
        self.calls = self.last = 0
        self.call_limit = None

    def charge(self):
        if self.call_limit is not None and self.calls >= self.call_limit:
            raise RequestBudgetExceeded()
        self.calls += 1

    def search_page(self, keyword, types, page):
        self.charge()
        return self.data.batches[page - 1]

    def transit(self, start, place, departure):
        self.charge()
        return self.data.routes[start.location, place.route_location, departure]


def simulated_dataset(seed, members=4, count=80):
    rng = Random(seed)
    def points(n, scale):
        return [(rng.uniform(-scale, scale), rng.uniform(-scale, scale)) for _ in range(n)]

    def point(idx, xy):
        x, y = xy
        return Place(str(idx), f"{114+x/100:.6f},{22+y/111:.6f}")

    starts, ends = points(members, 9), points(count, 13)
    origins = tuple(point(i, xy) for i, xy in enumerate(starts))
    places = [point(j, xy) for j, xy in enumerate(ends)]
    departure = datetime(2026, 1, 1, 18)
    offsets = (0,) + tuple(rng.randrange(7) * 300 for _ in starts[1:])
    schedule = Schedule(offsets, (3600,) * members)
    routes = {}
    for p, (x, y) in zip(places, ends):
        access = rng.uniform(2, 15)
        for i, (a, b) in enumerate(starts):
            minutes = access + hypot(a-x, b-y) * 60 / rng.uniform(17, 36) + rng.uniform(0, 8)
            key = origins[i].location, p.route_location, schedule.departure(departure, i)
            routes[key] = None if rng.random() < .02 else Journey(round(60 * minutes))
    batches = [(places[j:j+25], len(places[j:j+25])) for j in range(0, count+1, 25)]
    return Dataset(origins, batches, departure, schedule, routes)


def objectives(plans):
    return {(p.latest, p.total) for p in plans}


def compare_dataset(data, budgets, slack=5, seed=42):
    reference = data.reference()
    target = objectives(reference)
    if reference:
        optimum, info = solve_plans(reference, slack)
        bound = info.minimum_latest_seconds + slack * 60
    for name in QUERY_STRATEGIES:
        client = ReplayClient(data)
        search = SearchSession(data.origins, "", "", data.departure, None,
                               schedule=data.schedule, strategy=name, seed=seed)
        for budget in sorted(set(budgets)):
            if not search.certified(slack):
                search.advance(client, budget - client.calls, lambda *_: None, slack_minutes=slack)
            front = search.matrix.front.plans
            found = objectives(front)
            if search.complete and found != target:
                raise AssertionError("搜索结果与全矩阵基准不一致")
            selected = solve_plans(front, slack)[0] if front else None
            exact = bool(selected and reference and (selected.latest, selected.total) ==
                         (optimum.latest, optimum.total))
            if search.certified(slack) and (bool(target) != bool(front) or (target and not exact)):
                raise AssertionError("已证明的解与完整矩阵不一致")
            comparable = [p.total for p in front if reference and p.latest <= bound]
            yield dict(strategy=name, budget=budget, calls=client.calls, routes=search.route_calls,
                       completed=int(search.complete), pruned=len(search.matrix.pruned),
                       exact=100*int(exact) if target else None,
                       certified=100*int(search.certified(slack)) if target else None,
                       success=100*int(bool(front)) if target else None,
                       coverage=100*len(found & target)/len(target) if target else None,
                       gap=(min(p.latest for p in front)-info.minimum_latest_seconds)/60 if front else None,
                       hit=100*int(bool(comparable)) if target else None,
                       loss=(min(comparable)-optimum.total)/60 if comparable else None)


def experiment(data=None, slack=5, repeats=30, seed=42, budgets=None, setup_calls=0):
    limit = len(data.routes)+len(data.batches) if data else 324
    setup = setup_calls if data else 5  # 模拟 1 次城市 + 4 次起点，实测回放另传匹配次数
    limit += setup
    budgets = budgets or sorted(set([min(limit, x) for x in [10, 20, 40, 60, 100, 160, 240]]+[limit]))
    groups = {}
    for i in range(1 if data else repeats):
        dataset = data or simulated_dataset(seed+i)
        for row in compare_dataset(dataset, [b-setup for b in budgets if b>setup], slack, seed+i):
            row["budget"] += setup
            row["calls"] += setup
            groups.setdefault((row["strategy"], row["budget"]), []).append(row)
    rows = []
    for (strategy, budget), group in groups.items():
        record = dict(strategy=strategy, budget=budget)
        for key in list(group[0])[2:]:
            vals = [r[key] for r in group if r[key] is not None]
            record[key] = round(mean(vals), 3) if vals else None
        for key in ("coverage", "gap", "loss"):
            record[key+"_n"] = sum(r[key] is not None for r in group)
        rows.append(record)
    return rows


def wait_sensitivity(seed=42, repeats=30):
    """按同一组完整矩阵逐级收紧最长等待时间。"""
    data = [simulated_dataset(seed+i) for i in range(repeats)]
    for minutes in (None, 20, 15, 10, 5, 0):
        limit = None if minutes is None else 60*minutes
        feasible = sum(bool(replace(d, schedule=replace(d.schedule, max_wait=limit)).reference())
                       for d in data)
        yield dict(wait_minutes="unlimited" if minutes is None else minutes,
                   feasible=feasible, scenarios=repeats)


if __name__ == "__main__":
    import csv
    import sys
    if "--wait" in sys.argv:
        results = list(wait_sensitivity())
    elif "--check40" in sys.argv:
        results = [dict(slack_minutes=slack, **row) for slack in (0, 5)
                   for row in experiment(slack=slack, seed=1000, repeats=500, budgets=[40])]
    else:
        results = experiment()
    writer = csv.DictWriter(sys.stdout, fieldnames=results[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(results)
