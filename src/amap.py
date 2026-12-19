"""高德 Web 服务。仅向固定域名发送请求，不记录带 Key 的 URL。"""
import math
from time import monotonic, sleep

import requests

from .planner import Business, Journey, Photo, Place


class MapError(Exception):
    pass


class TemporaryError(MapError):
    pass


class RequestBudgetExceeded(RuntimeError):
    """本轮请求预算耗尽，可以续查。"""


def string(value):
    return value.strip() if isinstance(value, str) else ""


def obj(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def number(value, cast=float):
    if isinstance(value, bool):
        return None
    try:
        n = cast(value)
        if math.isfinite(n) and n >= 0:
            return n
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def coordinates(value):
    try:
        lng, lat = map(float, string(value).split(","))
    except ValueError:
        return ""
    if -180 <= lng <= 180 and -90 <= lat <= 90:
        return f"{lng:.6f},{lat:.6f}"
    return ""


def places(data):
    result = []
    for item in rows(data.get("pois")):
        name = string(item.get("name"))
        loc = coordinates(item.get("location"))
        if not name or not loc:
            continue
        address = string(item.get("adname")) + string(item.get("address"))
        info = obj(item.get("business"))
        business = Business(
            business_area=string(info.get("business_area")),
            opentime_today=string(info.get("opentime_today")),
            opentime_week=string(info.get("opentime_week")),
            tel=string(info.get("tel")), tag=string(info.get("tag")),
            rating=number(info.get("rating")), cost=number(info.get("cost")),
            parking_type=string(info.get("parking_type")), alias=string(info.get("alias")),
        )
        photos = tuple(
            Photo(string(photo.get("title")), string(photo.get("url")))
            for photo in rows(item.get("photos"))
            if string(photo.get("url")).startswith(("https://", "http://"))
        )
        entrance = coordinates(obj(item.get("navi")).get("entr_location"))
        result.append(Place(
            name, loc, address, string(item.get("id")),
            f"{business.cost:g}" if business.cost is not None else "",
            business=business, photos=photos, navigation_location=entrance,
        ))
    return result


def poi_options(keyword, types):
    options = {}
    if keyword:
        options["keywords"] = keyword
    if types:
        options["types"] = types
    elif keyword in ("火锅", "火锅店"):
        options["types"] = "050000"
    return options


def venue_places(items, keyword):
    if keyword in ("火锅", "火锅店"):
        # 优先匹配真实餐饮分类，只有缺少分类时才看名称。
        items = [item for item in items
                 if "火锅" in (string(item.get("type")).split("|")[0] or string(item.get("name")))]
    return places({"pois": items})


def has_leg(value):
    # 高德会在地铁段返回仅含 via_stops、alters、spaces 三个空数组的 railway。
    if isinstance(value, dict):
        return any(has_leg(v) for v in value.values())
    if isinstance(value, list):
        return any(has_leg(v) for v in value)
    return bool(value)


def fastest(data):
    """只接受可识别为市内公交/地铁的完整方案，不把打车或火车混入比较。"""
    options = []
    for route in rows(obj(data.get("route")).get("transits")):
        seconds = number(route.get("duration"), int)
        if not seconds:
            continue
        legs = []
        for segment in rows(route.get("segments")):
            if has_leg(segment.get("taxi")) or has_leg(segment.get("railway")):
                break
            lines = rows(obj(segment.get("bus")).get("buslines"))
            if not lines:
                continue
            line = lines[0]  # 同一段的多条可替代线路只显示第一条
            name = string(line.get("name"))
            if not name or any(s in name for s in ("出租车", "打车", "轮渡", "客轮")):
                break
            start = string(obj(line.get("departure_stop")).get("name"))
            end = string(obj(line.get("arrival_stop")).get("name"))
            legs.append(f"{start} → {end} · {name}" if start and end else name)
        else:
            if legs:
                options.append(Journey(seconds, tuple(legs),
                                       number(route.get("walking_distance"), int),
                                       number(route.get("cost"))))
    return min(options, key=lambda t: (t.seconds, len(t.legs)), default=None)


ERRORS = {
    "10001": "Key 无效，请核对高德 Web 服务 Key。",
    "10003": "调用量超限，请查看控制台配额。",
    "10004": "请求过快，请稍后重试。",
    "10005": "请求 IP 不在白名单中，请检查控制台配置。",
    "10007": "签名校验失败，请检查 Key 的签名配置。",
    "10009": "Key 平台不匹配，请使用 Web 服务类型。",
    "10012": "无此服务权限，请检查控制台。",
    "10021": "并发超限，请关闭重复运行的页面再试。",
    "10044": "账号权限不足，请检查实名认证和接口权限。",
    "10045": "账号调用频率超限，请稍后再试。",
}


class Amap:
    def __init__(self, key, city="", citycode=""):
        self._key = key
        self._http = requests.Session()
        self.city = city
        self.citycode = citycode
        self.last = 0
        self.calls = 0
        self.call_limit = None

    def get(self, path, **params):
        for attempt in range(2):
            if self.call_limit is not None and self.calls >= self.call_limit:
                raise RequestBudgetExceeded()
            sleep(max(0.0, self.last + 0.40 - monotonic()))
            self.last = monotonic()
            self.calls += 1
            try:
                response = self._http.get(
                    "https://restapi.amap.com/" + path, params=dict(params, key=self._key),
                    timeout=(4, 12), allow_redirects=False)
                response.raise_for_status()
                data = response.json()
            except (requests.RequestException, ValueError):
                if attempt == 0:
                    sleep(1)
                    continue
                raise TemporaryError("网络或响应异常，请检查网络与服务状态。") from None
            if not isinstance(data, dict):
                raise MapError("高德返回格式异常。")
            if str(data.get("status")) == "1":
                return data
            code = str(data.get("infocode", ""))
            if code in ("10004", "10021", "10045") and not attempt:
                sleep(1)
                continue
            safe_code = code if code.isdigit() and len(code) <= 6 else "未知"
            raise MapError(f"高德错误 {safe_code} · " +
                           ERRORS.get(code, "请检查参数、配额与接口权限。"))

    def resolve_city(self, keyword):
        """按城市名称查询城市编码，支持地级市和直辖市。"""
        data = self.get("v3/config/district", keywords=keyword,
                        subdistrict=0, extensions="base")
        matches = set()
        for item in rows(data.get("districts")):
            name = string(item.get("name"))
            citycode = string(item.get("citycode"))
            if name and citycode and item.get("level") in ("city", "province"):
                matches.add((name, citycode))
        if len(matches) > 1:
            raise MapError("匹配到多个城市，请填写完整城市名称。")
        return next(iter(matches), None)

    def lookup(self, keyword):
        return places(self.get("v5/place/text", keywords=keyword, region=self.city,
                               city_limit="true", page_size=6))

    def search_page(self, keyword, types="", page=1):
        """分页检索指定城市的场所，返回匹配地点和原始分页条数。"""
        data = self.get("v5/place/text", region=self.city, city_limit="true",
                        page_size=25, page_num=page, show_fields="business,photos,navi",
                        **poi_options(keyword, types))
        items = rows(data.get("pois"))
        return venue_places(items, keyword), len(items)

    def nearby(self, center, keyword, radius, types=""):
        data = self.get("v5/place/around", location=center.location,
                        region=self.city, city_limit="true", radius=radius,
                        sortrule="distance", show_fields="business,photos,navi",
                        page_size=25, **poi_options(keyword, types))
        return venue_places(rows(data.get("pois")), keyword)

    def polygon_search(self, polygon, keyword, types="", page=1):
        """查询矩形或多边形内的地点，返回本城市地点与原始分页条数。"""
        data = self.get("v5/place/polygon", polygon=polygon, page_size=25, page_num=page,
                        show_fields="business,photos,navi", **poi_options(keyword, types))
        items = rows(data.get("pois"))
        city_items = [item for item in items
                      if (self.citycode and string(item.get("citycode")) == self.citycode)
                      or (self.city and string(item.get("cityname")) == self.city)]
        return venue_places(city_items, keyword), len(items)

    def transit(self, start, end, departure):
        options = {}
        if departure:
            options = {"date": departure.strftime("%Y-%m-%d"), "time": departure.strftime("%H:%M")}
        data = self.get("v3/direction/transit/integrated", origin=start.location,
                        destination=end.route_location, city=self.citycode, strategy=0,
                        extensions="all", **options)
        return fastest(data)
