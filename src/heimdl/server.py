"""任务板本机服务：把核心接口挂到 127.0.0.1。"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import texts
from core import Store

DEFAULT_PORT = 4720
DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "board.db"
WEB_DIR = Path(__file__).resolve().parent / "web"
# 不靠系统注册表猜类型：Windows 上 .js 常被猜成 text/plain
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml",
         ".png": "image/png", ".ico": "image/x-icon", ".webmanifest": "application/manifest+json"}
MAX_BODY = 1024 * 1024
GETS = {"/api/texts": "texts", "/api/spaces": "spaces", "/api/space": "space", "/api/task": "task", "/api/brief": "brief",
        "/api/changes": "changes", "/api/replies": "reply_links", "/api/prs": "prs", "/api/watched": "watched", "/api/digest": "digest_plan"}
POSTS = {"/api/update": "update", "/api/ask": "ask", "/api/answer": "answer", "/api/message": "message",
         "/api/inbox": "inbox", "/api/done": "done", "/api/claim": "claim", "/api/release": "release",
         "/api/heartbeat": "heartbeat", "/api/archive": "archive", "/api/unarchive": "unarchive",
         "/api/dismiss": "dismiss", "/api/restore": "restore", "/api/recheck": "recheck",
         "/api/facts/sessions": "report_sessions", "/api/facts/prs": "report_prs", "/api/facts/replies": "report_replies",
         "/api/scan": "scan_begin", "/api/facts/scan": "report_scan",
         "/api/facts/digest": "report_digest", "/api/settings": "settings"}


def static_file(web: Path, url_path: str) -> Path | None:
    """网页目录里的文件；越出目录的一律当没有。"""
    name = unquote(url_path).lstrip("/") or "index.html"
    # 反斜杠、盘符、UNC 在解析之前就拒掉，免得 resolve 去碰别处
    if any(c in name for c in "\\:\0") or ".." in name.split("/"):
        return None
    try:
        root = web.resolve()
        path = (root / name).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None
    except (OSError, ValueError):
        return None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 上开着地址复用会让第二个进程也绑得上同一端口
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        # 不走 HTTPServer 的版本：它会反查主机名，有些 Mac 上要卡 35 秒，期间端口还没开始监听
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_server(db_path, port: int = DEFAULT_PORT, allow_origin: str | None = None,
                web_dir: Path = WEB_DIR, user: str | None = None, lang: str | None = None, link_schemes=()) -> Server:
    store = Store(db_path, user=user, lang=lang, link_schemes=link_schemes)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body):
            self.send(status, TYPES[".json"], json.dumps(body, ensure_ascii=False).encode("utf-8"))

        def send(self, status, content_type, content):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)

        def run(self, name, kwargs):
            method = getattr(store, name)
            try:
                inspect.signature(method).bind(**kwargs)
            except TypeError as exc:
                return self.reply(400, {"error": f"参数不对：{exc}"})
            try:
                result = method(**kwargs)
                if isinstance(result, dict) and "wrote" in result:
                    self.remind(result)
                return self.reply(200, result)
            except LookupError as exc:
                return self.reply(404, {"error": str(exc.args[0])})
            except ValueError as exc:
                return self.reply(400, {"error": str(exc)})
            except Exception as exc:  # 让调用方看到失败，而不是断开连接
                print(f"{name} 失败：{exc!r}", file=sys.stderr, flush=True)
                return self.reply(500, {"error": str(exc) or store.t("server.internal")})

        def remind(self, result):
            """写完顺手列出这个空间哪里对不上。写已经提交，读不出来不能报成写失败。"""
            space = result["space"]
            try:
                result["mismatches"] = store.brief(space["name"] if isinstance(space, dict) else space)["mismatches"]
            except Exception as exc:
                print(f"写后检查失败：{exc!r}", file=sys.stderr, flush=True)
                result["mismatches_unavailable"] = True

        def allowed(self):
            """只认本机（和显式放行的反代）来源，挡住浏览器里别的网页冒充他拍板。"""
            port_now = self.server.server_address[1]
            origins = {f"http://127.0.0.1:{port_now}", f"http://localhost:{port_now}"}
            if allow_origin:
                origins.add(allow_origin.rstrip("/"))
            origin = self.headers.get("Origin")
            return (self.headers.get("Host", "") in {urlsplit(o).netloc for o in origins}
                    and (not origin or origin in origins))

        def do_GET(self):
            if not self.allowed():
                return self.reply(403, {"error": store.t("server.origin")})
            parts = urlsplit(self.path)
            if parts.path in GETS:
                return self.run(GETS[parts.path], dict(parse_qsl(parts.query)))
            path = None if parts.path.startswith("/api/") else static_file(Path(web_dir), parts.path)
            if not path:
                return self.reply(404, {"error": "未找到"})
            kind = TYPES.get(path.suffix.lower(), "application/octet-stream")
            return self.send(200, kind, path.read_bytes())

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            # 先把请求体读掉再拒绝：留着不读就关连接，Windows 上对方收到的是断线而不是错误信息
            raw = self.rfile.read(length) if 0 < length <= MAX_BODY else b""
            if not self.allowed() or self.headers.get_content_type() != "application/json":
                return self.reply(403, {"error": store.t("server.originWrite")})
            path = urlsplit(self.path).path
            if path not in POSTS:
                return self.reply(404, {"error": "未找到"})
            try:
                body = json.loads(raw.decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self.reply(400, {"error": "请求体要是不超过 1MB 的 JSON 对象"})
            return self.run(POSTS[path], body)

    server = Server(("127.0.0.1", port), Handler)
    server.store = store
    return server


def main():
    parser = argparse.ArgumentParser(description="任务板本机服务（只监听 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--allow-origin", help="经反向代理从手机访问时放行的来源 https://host[:port]")
    parser.add_argument("--lang", choices=texts.LANGS, help="页面上的语言，默认 en")
    parser.add_argument("--user", help="拍板人写答复和留言用的名字；不给就从库里认，新库用 user")
    parser.add_argument("--link-scheme", action="append", default=[], metavar="协议名",
                        help="会话链接除 http、https 外另放行的协议，可重复写；默认不放行")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    server = make_server(args.db, args.port, args.allow_origin, user=args.user, lang=args.lang, link_schemes=args.link_scheme)
    print(f"任务板：http://127.0.0.1:{server.server_address[1]}", flush=True)
    print(f"拍板人：{server.store.user}（{server.store.user_source}）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
