"""在哪儿见 · 同城多人公共交通选址。"""
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import streamlit as st

from src.settings import get_key, get_amap_setting
from src.amap import Amap, MapError
from src.arrival_range import parse_ranges, request_ranges
from src.candidate_search import VENUE_CATEGORIES
from src.planner import demo, frontier
from src.search_service import SearchSession
from src.solver import solve_plans

st.set_page_config(page_title="在哪儿见", page_icon="📍", layout="wide")


def minutes(seconds):
    return f"{seconds / 60:.1f}"


def show_results(plans, names, online, non_dominated=None, max_seconds=None):
    st.divider()
    st.subheader("怎样分配路上的时间？")
    extra = st.slider("允许最远的人比最短可行上限多花几分钟？", 0, 30, 0,
                      format="%d 分钟", key="slack" if online else "demo_slack")
    if non_dominated is None:
        non_dominated = list(frontier(plans))
    try:
        best, solution = solve_plans(non_dominated, extra)
    except ValueError as exc:
        st.error(str(exc))
        return
    efficient = min(non_dominated, key=lambda p: (p.total, p.worst, p.place.name))
    limit = solution.minimum_worst_seconds + 60 * extra
    if max_seconds is not None:
        limit = min(limit, max_seconds)
    st.caption(f"当前已完成比较的地点中，最长单程最少能压到 {minutes(solution.minimum_worst_seconds)} 分钟。"
               f"当前上限为 {minutes(limit)} 分钟，在此范围内让全员总耗时最短。调整滑块无需重新查询。")
    st.markdown("#### 推荐地点")
    st.write(best.place.label)
    if best.place.cost:
        st.caption(f"高德参考人均 ¥{best.place.cost}，不参与交通排名")
    if online:
        business = best.place.business
        details = [f"评分 {business.rating:g}" if business.rating is not None else "",
                   business.business_area,
                   f"营业时间 {business.opentime_today}" if business.opentime_today else "",
                   f"特色 {business.tag}" if business.tag else ""]
        if any(details) or best.place.photos:
            with st.expander("地点信息与照片"):
                for detail in details:
                    if detail:
                        st.write(detail)
                if best.place.photos:
                    st.image([p.url for p in best.place.photos],
                             caption=[p.title for p in best.place.photos], width=180)
    cols = st.columns(3)
    cols[0].metric("最长单程", f"{minutes(best.worst)} 分钟")
    cols[1].metric("全员合计", f"{minutes(best.total)} 分钟")
    cols[2].metric("相对总耗时最低方案多花", f"{minutes(best.total - efficient.total)} 分钟")
    if best != efficient:
        st.write(f"相比 {efficient.place.name}，最长单程缩短了 {minutes(efficient.worst - best.worst)} 分钟。")
    if online:
        st.caption("每人取高德返回的可用方案中耗时最短的一条。步行时间已包含在总用时内。")
        if best.place.navigation_location:
            st.caption("路线耗时计算至该地点的导航入口。")
    for i, (name, trip) in enumerate(zip(names, best.trips)):
        if i % 3 == 0:
            cols = st.columns(3)
        col = cols[i % 3]
        with col.container(border=True):
            st.caption(name)
            st.markdown(f"**{minutes(trip.seconds)} 分钟**")
            if online:
                fare = f"¥{trip.fare:g}" if trip.fare is not None else "票价未知"
                walk = f"步行 {trip.walk_m} 米" if trip.walk_m is not None else "步行距离未知"
                st.write(f"{fare} · {walk} · 换乘 {len(trip.legs) - 1} 次")
                for leg in trip.legs:
                    st.write(leg)

    st.markdown("#### 候选地点比较 · 单程分钟")
    front = set(non_dominated)
    records = []
    for p in sorted(plans, key=lambda p: (p.worst, p.total)):
        records.append({
            "地点": p.place.name, **{f"{i+1} · {n}": round(t.seconds/60, 1)
                                   for i, (n, t) in enumerate(zip(names, p.trips))},
            "最长": round(p.worst/60, 1), "合计": round(p.total/60, 1),
            "推荐": "✓" if p == best else "", "帕累托前沿": "✓" if p in front else "",
        })
    st.dataframe(records, hide_index=True, width="stretch")
    st.caption("帕累托前沿上的地点在最长用时与总用时之间形成不同的最优权衡。排名使用原始秒数。")
    if online:
        with st.expander("查看其他地点的路线及地址"):
            for p in plans:
                if p == best:
                    continue
                st.write(p.place.label)
                for n, trip in zip(names, p.trips):
                    st.caption(f"{n} · {minutes(trip.seconds)} 分钟 · " + " / ".join(trip.legs))


def clear_from(*keys):
    for key in keys:
        st.session_state.pop(key, None)


def advance_search(search, api, budget):
    before = api.calls
    bar = st.progress(0, text="正在逐页检索并比较候选地点…")

    def update(place, person):
        bar.progress(min(1.0, (api.calls - before) / budget),
                     text=f"{place.name} · 第 {person + 1} 位成员")

    try:
        search.advance(api, budget, update)
    except MapError as exc:
        st.error(f"搜索暂时中断：{exc}。已完成的结果可以继续使用。")
    finally:
        bar.empty()
        st.session_state.search_stamp = datetime.now(timezone(timedelta(hours=8)))


def query(key, js_key="", security_code=""):
    state = st.session_state
    city_input = st.text_input("所在城市", placeholder="例如：上海市、杭州市").strip()
    if st.button("确认城市", disabled=not city_input):
        clear_from("city", "points", "result", "pending", "search", "search_stamp")
        with st.spinner("正在查询城市…"):
            city = Amap(key).resolve_city(city_input)
        if city is None:
            st.warning("未找到对应城市，请填写城市的完整名称。")
            return
        state.city = (city_input, city)
    if state.get("city", (None,))[0] != city_input:
        return

    city, citycode = state.city[1]
    st.caption(f"当前规划城市 · {city}")
    api = Amap(key, city, citycode)
    n = st.number_input("聚会人数", 2, 20, 3)
    inputs = []
    for i in range(n):
        if i % 3 == 0:
            cols = st.columns(3)
        inputs.append(cols[i % 3].text_input(f"出发点 {i+1}").strip())
    left, right = st.columns([1, 2])
    category = left.selectbox("聚会场所类别", list(VENUE_CATEGORIES))
    types = VENUE_CATEGORIES[category]
    keyword = right.text_input("期望地点（关键词）", placeholder="火锅、KTV、桌游、电影院、公园…",
                               help="选择具体场所类别后，关键词可留空。").strip()
    max_minutes = st.number_input("最长可接受单程时间（分钟）", min_value=1, value=60, step=1)
    budget = st.number_input("每轮 API 请求预算（次）", min_value=1, value=60, step=10,
                             help="限制本轮地点检索和公交路径请求总次数，包含重试。继续搜索时使用新的同额预算。")
    use_range = False
    if js_key:
        use_range = st.checkbox("使用公交到达圈筛选候选区域", value=False,
                                help="适用于已确认具有高德公交到达圈权限的账号。查询失败时自动采用全市分页搜索。")
        if use_range:
            st.caption("先检索全员公交到达圈的共同区域，再进行精确路线查询。")
    if not use_range:
        st.caption("在整个城市分页搜索匹配地点，并按所填单程时间上限逐人筛选路线。")
    departure = None
    with st.expander("可选 · 指定共同出发时间"):
        if st.checkbox("按指定北京时间筛选车次"):
            now = datetime.now(timezone(timedelta(hours=8)))
            a, b = st.columns(2)
            day = a.date_input("日期", value=now.date(), min_value=now.date())
            departure = datetime.combine(day, b.time_input("出发时间", value=time(17, 30)))
            if use_range:
                st.caption("到达圈按高德接口默认规则生成，精确路线按指定出发时间核验。")
    st.caption("每页优先查询地理位置更均衡的地点。默认按查询时刻规划，深夜建议指定白天的出发时间。")
    run = st.button("推荐聚会地点", type="primary", disabled=not all(inputs) or not (keyword or types))
    if run and state.get("points", (None,))[0] != inputs:
        clear_from("points", "result", "pending", "search", "search_stamp")
        with st.spinner("正在匹配出发地点…"):
            matches = [api.lookup(label) for label in inputs]
        missing = [s for s, items in zip(inputs, matches) if not items]
        if missing:
            st.warning("请补充更具体的出发位置：" + "、".join(missing))
            return
        state.points = (inputs, matches)
    if state.get("points", (None,))[0] != inputs:
        return
    choices = []
    with st.expander("核对起点 · 同名地点可在这里修改，再点推荐"):
        for i, items in enumerate(state.points[1]):
            idx = st.selectbox(f"{i+1} · {inputs[i]}", range(len(items)),
                               format_func=lambda k, options=items: options[k].label)
            choices.append(items[idx])
    work = (choices, keyword, types, departure, max_minutes, use_range)
    if run:
        clear_from("result", "search", "search_stamp")
        state.pending = (work, uuid4().hex)
    start_round = False
    if state.get("pending", (None,))[0] == work:
        ranges = None
        range_failure = ""
        if use_range:
            request_id = state.pending[1]
            origins = list(dict.fromkeys(place.location for place in choices))
            response = request_ranges(origins, int(max_minutes), js_key, security_code, request_id)
            if not isinstance(response, dict) or response.get("request_id") != request_id:
                return
            if response.get("error"):
                range_failure = str(response["error"])
            else:
                try:
                    ranges = parse_ranges(response.get("ranges"), len(origins))
                except ValueError as exc:
                    range_failure = str(exc)
            if range_failure:
                st.warning(f"公交到达圈暂不可用（{range_failure}），继续使用全市分页搜索。")
        clear_from("pending")
        area = f"{max_minutes} 分钟公交到达圈共同区域" if ranges is not None else f"{city}全市"
        if range_failure:
            area += "（到达圈查询失败，已自动切换）"
        state.search = (work, SearchSession(choices, keyword, types, departure, max_minutes * 60, ranges), area)
        start_round = True
    if "search" not in state or state.search[0] != work or not isinstance(state.search[1], SearchSession):
        return
    _, search, search_area = state.search
    if start_round:
        advance_search(search, api, budget)
    if st.button("继续搜索候选地点", disabled=search.complete):
        advance_search(search, api, budget)
    matrix = search.matrix.result
    st.caption(f"搜索区域 · {search_area} · 已读取 {search.candidates.pages_read} 页 · "
               f"已发现 {len(search.candidates.seen)} 个候选地点 · 待处理 {len(search.matrix.pending)} 个")
    st.caption(f"北京时间 {state.search_stamp:%m-%d %H:%M} · 上一轮 API 请求 {search.last_round_calls} 次 · "
               f"累计 {search.calls} 次（其中路线 {search.route_calls} 次） · "
               f"完整可行 {len(matrix.plans)} · 剪枝 {len(matrix.pruned)} · 超时 {len(matrix.over_limit)} · "
               f"缺少路线 {len(matrix.rejected)}")
    if search.complete:
        st.success("高德接口的候选分页及待处理地点已查询完毕。")
    else:
        st.info("可以点击继续搜索扩大候选覆盖范围，已查询的路线及帕累托前沿会保留。")
    if matrix.rejected:
        st.warning("以下地点有成员缺少路线，未纳入排名。")
        for name, start, reason in matrix.rejected:
            st.write(f"{name} · 从{start}出发 · {reason}")
    if matrix.pruned:
        with st.expander("查看提前剪枝的地点"):
            for item in matrix.pruned:
                st.write(f"{item.place.name} · 已查询 {item.evaluated_members}/{n} 人 · "
                         f"最长至少 {minutes(item.lower_worst)} 分钟、合计至少 {minutes(item.lower_total)} 分钟 · "
                         f"已被 {item.witness.name} 支配")
    if matrix.over_limit:
        with st.expander("查看超出单程时间上限的地点"):
            for name, start, seconds in matrix.over_limit:
                st.write(f"{name} · 从{start}出发 {minutes(seconds)} 分钟 · 超过 {max_minutes} 分钟")
    if matrix.plans:
        show_results(matrix.plans, [p.name for p in choices], True, matrix.frontier, max_minutes * 60)
    else:
        st.warning("已处理的候选地点中暂未找到符合全部成员时间上限的方案。")


def main():
    key = get_key()
    js_key = get_amap_setting("js_key", "AMAP_JS_KEY")
    security_code = get_amap_setting("js_security_code", "AMAP_JS_SECURITY_CODE")
    st.title("在哪儿见")
    st.caption("同城多人聚会　/　地铁与公交　/　只比较去程")
    with st.sidebar:
        st.subheader("数据来源")
        if key:
            st.success("已读取高德 Key，发起查询后验证权限。")
        else:
            st.info("在 config/amap.local.toml 填写高德 Web 服务 Key，保存并刷新页面。")
        online = st.radio("模式", ["高德在线", "离线示例"], index=0 if key else 1) == "高德在线"
        st.caption("在线查询会把所填地点和坐标发送到高德。结果仅用于本次会话，刷新会清空。")
        st.link_button("高德开放平台", "https://console.amap.com/")
    if online:
        if not key:
            st.warning("当前没有配置 Key，请先配置或切到离线示例。")
            return
        try:
            query(key, js_key, security_code)
        except MapError as exc:
            st.error(str(exc))
    else:
        st.warning("演示数据 · 地点名称和分钟数均为虚构，仅用于验证计算逻辑。")
        show_results(demo(), ["成员 1", "成员 2", "成员 3"], False)


if __name__ == "__main__":
    main()
