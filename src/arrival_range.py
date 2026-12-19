"""公交到达圈组件与区域交集的逐点判定。"""
from math import ceil, floor, isfinite
from pathlib import Path

def request_ranges(origins, minutes, js_key, security_code, request_id):
    from streamlit.components.v1 import declare_component

    component = declare_component("arrival_ranges", path=Path(__file__).parent / "arrival_component")
    return component(origins=origins, minutes=minutes, js_key=js_key,
                     security_code=security_code, request_id=request_id,
                     key=f"arrival_{request_id}", default=None)


def parse_ranges(raw, count):
    """每位成员对应多个多边形，每个多边形含外环和可选内环。"""
    if not isinstance(raw, list) or len(raw) != count:
        raise ValueError("公交到达圈返回数量与有效起点数量不一致。")
    result = []
    for member in raw:
        if not isinstance(member, list):
            raise ValueError("公交到达圈格式异常。")
        polygons = []
        for polygon in member:
            if not isinstance(polygon, list) or not polygon:
                raise ValueError("公交到达圈多边形格式异常。")
            rings = []
            for ring in polygon:
                if not isinstance(ring, list) or len(ring) < 3:
                    raise ValueError("公交到达圈边界点不足。")
                points = []
                for point in ring:
                    if not isinstance(point, list) or len(point) != 2:
                        raise ValueError("公交到达圈坐标格式异常。")
                    lng, lat = point
                    if (not isinstance(lng, (int, float)) or not isinstance(lat, (int, float))
                            or not isfinite(lng) or not isfinite(lat)
                            or not (-180 <= lng <= 180 and -90 <= lat <= 90)):
                        raise ValueError("公交到达圈坐标无效。")
                    points.append((lng, lat))
                rings.append(tuple(points))
            polygons.append(tuple(rings))
        result.append(tuple(polygons))
    return tuple(result)


def common_bounds(ranges):
    """生成交集的外接矩形，供 POI 多边形搜索使用。"""
    if not ranges or any(not member for member in ranges):
        return None
    bounds = []
    for member in ranges:
        points = [point for polygon in member for point in polygon[0]]
        lngs, lats = zip(*points)
        bounds.append((min(lngs), min(lats), max(lngs), max(lats)))
    west = max(b[0] for b in bounds)
    south = max(b[1] for b in bounds)
    east = min(b[2] for b in bounds)
    north = min(b[3] for b in bounds)
    if west >= east or south >= north:
        return None
    # 向外取六位小数，避免在 API 坐标精度转换时缩小搜索范围。
    return (f"{floor(west * 1e6) / 1e6:.6f},{ceil(north * 1e6) / 1e6:.6f}"
            f"|{ceil(east * 1e6) / 1e6:.6f},{floor(south * 1e6) / 1e6:.6f}")


def _in_ring(point, ring):
    """射线法判断坐标是否在环内，包含外环边界。"""
    x, y = point
    inside = False
    for a, b in zip(ring, ring[1:] + ring[:1]):
        ax, ay = a
        bx, by = b
        cross = (x - ax) * (by - ay) - (y - ay) * (bx - ax)
        if (abs(cross) <= 1e-12 and min(ax, bx) <= x <= max(ax, bx)
                and min(ay, by) <= y <= max(ay, by)):
            return True
        if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
            inside = not inside
    return inside


def in_common_range(location, ranges):
    """导航坐标必须属于每位成员到达多边形的并集。"""
    try:
        lng, lat = map(float, location.split(","))
    except (AttributeError, ValueError):
        return False
    point = (lng, lat)
    return bool(ranges) and all(any(_in_ring(point, polygon[0]) and
                   not any(_in_ring(point, hole) for hole in polygon[1:])
                   for polygon in member) for member in ranges)
