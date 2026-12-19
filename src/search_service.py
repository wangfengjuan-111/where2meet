"""协调全市 POI 分页、API 预算和可续查的帕累托路线矩阵。"""
from .amap import RequestBudgetExceeded
from .candidate_search import CandidatePages
from .route_matrix import MatrixSearch


class SearchSession:
    def __init__(self, origins, keyword, types, departure, max_seconds, ranges=None,
                 schedule=None, strategy="pareto", seed=42, filters=None):
        self.candidates = CandidatePages(keyword, types, ranges, filters)
        self.matrix = MatrixSearch(origins, departure, max_seconds, schedule, strategy, seed)
        self.calls = 0
        self.route_calls = 0
        self.last_round_calls = 0
        self.last_call = 0
        self.in_group = False

    @property
    def complete(self):
        return self.candidates.exhausted and not self.matrix.active and not self.matrix.deferred

    def certified(self, slack_minutes):
        """只证明本次分页候选集内、给定 ε 下的推荐。"""
        if not self.candidates.exhausted or self.matrix.active:
            return False
        cutoff = self.matrix.cutoff(slack_minutes * 60)
        return all(lower > cutoff for lower, _, _ in self.matrix.deferred)

    def advance(self, client, budget, progress, slack_minutes=None):
        if budget < 1:
            raise ValueError("API 请求预算必须至少为一次。")
        adaptive = self.matrix.strategy == "adaptive"
        self.matrix.set_slack(None if slack_minutes is None else slack_minutes * 60)
        before = client.calls
        previous_limit = client.call_limit
        client.call_limit = before + budget
        if previous_limit is not None:
            client.call_limit = min(client.call_limit, previous_limit)
        client.last = max(client.last, self.last_call)
        try:
            while self.matrix.active or not self.candidates.exhausted:
                # 先评估一组，再按约每人一条路线的频度扩充全局候选池。
                # 一组若跨越预算边界，先恢复该组再调度翻页。
                expand = (adaptive and not self.in_group and
                          self.candidates.pages_read <= self.route_calls // len(self.matrix.origins))
                cached = adaptive and self.candidates.pages_read < len(self.candidates.cached_batches)
                if not self.candidates.exhausted and (not self.matrix.active or expand or cached):
                    self.matrix.add_candidates(self.candidates.read_next(client))
                    continue
                route_before = client.calls
                self.in_group = True
                try:
                    self.matrix.advance(client, progress, one_group=adaptive)
                    self.in_group = False
                finally:
                    self.route_calls += client.calls - route_before
        except RequestBudgetExceeded:
            pass
        finally:
            self.last_round_calls = client.calls - before
            self.calls += self.last_round_calls
            self.last_call = client.last
            client.call_limit = previous_limit
