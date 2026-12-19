"""网页和课堂算例共用的输入校验、数据适配及求解。"""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .amap import Amap, RequestBudgetExceeded
from .candidate_search import VENUE_CATEGORIES, VenueFilters
from .experiment import Dataset, ReplayClient
from .planner import Business, Journey, Place
from .schedule import Schedule
from .search_service import SearchSession
from .solver import solve_plans

TZ = timezone(timedelta(hours=8))
STARTS = ("松林站", "美术馆站", "星港站")
EXAMPLE = (
    ("松庭老火锅", "湖心路 18 号", (28, 29, 29)),
    ("云桥里火锅", "滨河路 26 号 · 云桥广场 3 层", (46, 35, 15)),
    ("南岸小馆", "春和路 8 号 · 南岸中心 2 层", (38, 28, 20)),
    ("望江铜锅", "观澜路 12 号", (25, 23, 30)),
    ("榕树下火锅", "西街 6 号", (15, 21, 42)),
    ("山城小院", "青山巷 11 号", (57, 44, 22)),
    ("北门涮肉", "北门路 5 号", (64, 31, 12)),
    ("码头火锅", "沿江路 40 号", (52, 37, 16)),
)


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"请输入 {low} 到 {high} 之间的整数。")
    return value


def field(value):
    if not isinstance(value, str) or len(value) > 100:
        raise ValueError("文字过长或格式无效。")
    return value.strip()


def schedule_for(form, count):
    if len(form["times"]) != count or len(form["caps"]) != count:
        raise ValueError("请为每人填好出发时间和单程上限。")
    def parse(t):
        return datetime.strptime(form["date"]+" "+t, "%Y-%m-%d %H:%M")

    times = [parse(t) for t in form["times"]]
    base = min(times)
    offsets = tuple(int((t-base).total_seconds()) for t in times)
    deadline = int((parse(form["deadline"])-base).total_seconds()) if form.get("deadline") else None
    if deadline is not None and deadline < max(offsets):
        raise ValueError("最晚到齐时间早于某位成员的出发时刻，请修改同一天内的时间。")
    caps = tuple(integer(c, 1, 1440)*60 for c in form["caps"])
    wait = form.get("wait")
    return base, Schedule(offsets, caps, deadline, None if wait is None else integer(wait, 0, 1440)*60)


# 只用于离线体验，顺序与 EXAMPLE 一致。保留几处缺失字段以便演示筛选规则。
DEMO_BUSINESS = (
    (4.3, 98, "湖心商圈", "牛油锅底"),
    (4.6, 118, "云桥广场", "鲜切牛肉、手打虾滑"),
    (4.8, 86, "南岸中心", "番茄锅、菌菇拼盘"),
    (4.2, 69, "滨江商圈", "铜锅涮肉"),
    (4.7, 92, "西街", "潮汕牛肉"),
    (None, 78, "青山巷", "川味火锅"),
    (4.1, 65, "北门", "羊肉卷"),
    (4.9, None, "江畔商圈", "海鲜拼盘"),
)


def venue_filters(form):
    return VenueFilters(form.get("minRating"), form.get("minCost"), form.get("maxCost"),
                        form.get("includeUnknown", False))


def demo_search(form):
    base, schedule = schedule_for(form, 3)
    origins = tuple(Place(name, str(i)) for i, name in enumerate(STARTS))
    places = []
    for j, (name, address, _) in enumerate(EXAMPLE):
        rating, cost, area, tag = DEMO_BUSINESS[j]
        business = Business(business_area=area, opentime_today="11:00–22:00",
                            tag=tag, rating=rating, cost=cost)
        places.append(Place(name, str(j+10), address, business=business))
    routes = {(o.location, p.location, schedule.departure(base, i)): Journey(EXAMPLE[j][2][i]*60)
              for i, o in enumerate(origins) for j, p in enumerate(places)}
    data = Dataset(origins, [(places, len(places))], base, schedule, routes)
    search = SearchSession(origins, "", "", base, None, schedule=schedule, strategy="enumeration",
                           filters=venue_filters(form))
    search.advance(ReplayClient(data), 25, lambda *_: None)
    return search


def lookup(key, form):
    if not key:
        raise ValueError("请在 config/amap.local.toml 设置高德 Web 服务 Key。")
    city = field(form["city"])
    labels = [field(label) for label in form["origins"]]
    if not city or not 2 <= len(labels) <= 20 or not all(labels):
        raise ValueError("请填写城市与 2 至 20 个出发地点。")
    api = Amap(key)
    api.call_limit = integer(form.get("budget", 40), 1, 500)
    try:
        return match_points(api, city, labels)
    except RequestBudgetExceeded:
        raise ValueError("核对起点已用完请求预算，请提高总上限后重新核对。") from None
    finally:
        api.call_limit = None


def match_points(api, city, labels):
    match = api.resolve_city(city)
    if not match:
        raise ValueError("未匹配到城市，请填写城市全名。")
    api.city, api.citycode = match
    choices = []
    matches = {}
    for label in labels:
        if label not in matches:
            matches[label] = api.lookup(label)
        options = matches[label]
        if not options:
            raise ValueError(f"未找到「{label}」，请补充街道或站点名称。")
        choices.append(options)
    return api, choices


def start(choices, form):
    if len(form["indices"]) != len(choices):
        raise ValueError("请核对起点数量。")
    origins = [opts[integer(j, 0, len(opts)-1)] for j, opts in zip(form["indices"], choices)]
    base, schedule = schedule_for(form, len(origins))
    keyword = field(form["keyword"])
    types = VENUE_CATEGORIES[form["category"]]
    if not (keyword or types):
        raise ValueError("请选择场所类别或填写关键词。")
    return SearchSession(origins, keyword, types, base, None, schedule=schedule,
                         strategy=form["strategy"], filters=venue_filters(form))


def photo_urls(photos):
    for photo in photos:
        url = photo.url
        if url.startswith("https://"):
            yield url
        elif url.startswith("http://"):
            try:
                host = urlsplit(url).hostname or ""
            except ValueError:
                continue
            if host.endswith((".autonavi.com", ".amap.com")):
                yield "https://" + url[7:]


def describe(search, slack):
    m = search.matrix
    result = m.result
    best = solve_plans(result.frontier, slack)[0] if result.frontier else None
    front = set(result.frontier)
    def encode(plan):
        p = plan.place
        return dict(name=p.name, address=p.address, latest=plan.latest, worst=plan.worst,
                    total=plan.total, front=plan in front, best=plan is best,
                    times=[t.seconds for t in plan.trips], legs=[t.legs for t in plan.trips],
                    walk=[t.walk_m for t in plan.trips], fare=[t.fare for t in plan.trips],
                    uid=p.uid, location=p.location, cost=p.business.cost, rating=p.business.rating,
                    area=p.business.business_area, tag=p.business.tag, tel=p.business.tel,
                    hours=p.business.opentime_today, week=p.business.opentime_week,
                    photos=list(photo_urls(p.photos)))
    reasons = [f"{p} · {n} 单程 {s/60:.1f} 分钟，超出个人上限或到齐期限"
               for p, n, s in result.over_limit]
    reasons.extend(f"{p} · 最长等候至少 {w/60:.1f} 分钟，超过 {m.schedule.max_wait//60} 分钟上限"
                   for p, _, w in result.waiting)
    reasons.extend(f"{p} · {n} {r}" for p, n, r in result.rejected)
    reasons.extend(f"{r.place.name} · 已查 {r.evaluated_members} 人，目标下界被 {r.witness.name} 支配"
                   for r in result.pruned)
    return dict(plans=[encode(p) for p in sorted(result.plans, key=lambda p: (p.latest, p.total, p.place.name))],
                names=[o.name for o in m.origins], offsets=m.schedule.offsets,
                base=m.departure.hour*3600 + m.departure.minute*60,
                date=m.departure.strftime("%Y-%m-%d"), reasons=reasons,
                certified=search.certified(slack), exhausted=search.candidates.exhausted,
                deferred=sum(len(group) for _, group, _ in m.deferred),
                complete=search.complete, calls=search.calls, routes=search.route_calls,
                pages=search.candidates.pages_read, seen=len(search.candidates.seen),
                excluded=search.candidates.excluded,
                pending=len(m.pending), pruned=len(m.pruned), over=len(m.over_limit),
                missing=len(m.rejected), waiting=len(m.waiting), replay=Dataset.recorded(search) is not None)
