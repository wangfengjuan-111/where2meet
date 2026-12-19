"""仅绑定本机。静态资源白名单，密钥、匹配结果及路线缓存都留在 Python 端。"""
import argparse
import json
import secrets
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from time import monotonic

from src.amap import MapError
from src.candidate_search import VENUE_CATEGORIES
from src.experiment import Dataset, experiment
from src.meeting import TZ, STARTS, integer, lookup, demo_search, describe, start
from src.route_matrix import QUERY_STRATEGIES
from src.settings import get_key

ROOT = Path(__file__).resolve().parent
ASSETS = {"/": ("web/index.html", "text/html"), "/app.js": ("web/app.js", "text/javascript"),
          "/city.svg": ("web/city.svg", "image/svg+xml"), "/app.css": ("web/app.css", "text/css"), "/report": ("output/pdf/meeting.pdf", "application/pdf"),
          "/benchmark.csv": ("output/budget.csv", "text/csv")}
sessions = {}
guard = Lock()


def dispatch(action, data):
    if action == "config":
        return dict(venue_filters=True, configured=bool(get_key()), starts=STARTS, strategies=QUERY_STRATEGIES,
                    categories=list(VENUE_CATEGORIES), date=datetime.now(TZ).date().isoformat())
    slack = integer(data.get("slack", 0), 0, 60)
    if action == "demo":
        return describe(demo_search(data), slack)
    if action == "experiment" and not data.get("session"):
        return experiment(slack=slack)
    now = monotonic()
    with guard:
        for token, item in list(sessions.items()):
            if now-item["stamp"] > 3600 and not item["lock"].locked():
                del sessions[token]
        if action == "lookup":
            token = secrets.token_urlsafe(24)
            sessions[token] = {"lock": Lock(), "stamp": now}
        else:
            token = data.get("session")
            if token not in sessions:
                raise ValueError("会话已过期，请重新核对起点。")
        state = sessions[token]
        state["stamp"] = now
    with state["lock"]:
        if action == "lookup":
            api, choices = lookup(get_key(), data)
            state.update(api=api, choices=choices, setup=api.calls)
            return dict(session=token, city=api.city, setup=api.calls,
                        options=[[p.label for p in batch] for batch in choices])
        if action == "experiment":
            dataset = Dataset.recorded(state["search"])
            if not dataset:
                raise ValueError("需要完整矩阵，请使用顺序枚举并完成搜索。")
            return experiment(dataset, slack, setup_calls=state["setup"])
        if action == "start":
            previous = state.get("search")
            state["search"] = start(state["choices"], data)
            # 条件变化后重建前沿。只复用相同地点查询的分页快照和同起终点、同时刻的路线。
            if previous:
                state["search"].matrix.routes.update(previous.matrix.routes)
                old, new = previous.candidates, state["search"].candidates
                if (old.keyword, old.types) == (new.keyword, new.types):
                    new.cached_batches = tuple(old.snapshots) + old.cached_batches[old.pages_read:]
        search = state["search"]
        issue = ""
        api = state["api"]
        limit = integer(data.get("budget", 40), 1, 500)
        if action in ("start", "continue"):
            # 会话总上限独立于前端分批显示的步长。零余额仍可对缓存重新求解。
            api.call_limit = limit
            try:
                step = integer(data.get("step", limit), 1, 500)
                search.advance(api, step, lambda *_: None, slack_minutes=slack)
            except MapError as error:
                issue = str(error)
            finally:
                api.call_limit = None
        elif action != "rank":
            raise ValueError("未知请求。")
        return dict(describe(search, slack), issue=issue, spent=api.calls,
                    setup=state["setup"], remaining=max(0, limit-api.calls))


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, mime="application/json"):
        if mime == "application/json":
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path not in ASSETS:
            return self.send_error(404)
        name, mime = ASSETS[self.path]
        if not (ROOT / name).is_file():
            return self.send_error(404)
        self.send(200, (ROOT / name).read_bytes(), mime)

    def do_POST(self):
        host = self.headers.get("Host")
        if (host not in {f"{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost")}
                or self.headers.get("Origin", "http://"+host) != "http://"+host
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        try:
            length = integer(int(self.headers.get("Content-Length", 0)), 1, 32768)
            form = json.loads(self.rfile.read(length))
            if not isinstance(form, dict) or not self.path.startswith("/api/"):
                raise ValueError("请求格式无效。")
            result = dispatch(self.path[5:], form)
        except (KeyError, TypeError, AttributeError, IndexError):
            return self.send(400, {"error": "输入不完整，请重新核对城市和出发点。"})
        except (ValueError, MapError) as exc:
            return self.send(400, {"error": str(exc)})
        self.send(200, result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在哪儿见 · 同城聚会选址")
    parser.add_argument("--port", type=int, default=8765)
    server = ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler)
    print(f"在哪儿见  http://127.0.0.1:{server.server_port}  ·  Ctrl+C 退出", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
