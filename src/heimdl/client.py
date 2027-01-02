"""入口和适配层共用的转调：发请求、把失败说清楚。"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlencode

DEFAULT_URL = os.environ.get("TB_URL", "http://127.0.0.1:4720")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 本机请求不走系统代理


class BoardError(Exception):
    pass


class Unreachable(BoardError):
    pass


def inbox(url: str, by: str, space: str | None, session: str | None) -> dict:
    """agent 取件。不给 space 只取 session 认领的空间，免得把别人的标成“已看到”。"""
    if space:
        return call(url, "/api/inbox", {"by": by, "space": space, "session": session, "review": True})
    if session:
        try:
            return call(url, "/api/inbox", {"by": by, "session": session, "mine": True, "review": True})
        except BoardError as exc:
            if "还没认领任何空间" not in str(exc):     # 核心 _own_spaces 的原话
                raise
    return {"decisions": [], "messages": [], "read_only": {},
            "note": "没有认领任何空间，什么也没取。先认领，或写明 space。"}


def call(url: str, path: str, body: dict | None = None, query: dict | None = None) -> dict:
    """body 为 None 时是读；值为 None 的参数不发。"""
    target = url.rstrip("/") + path
    if query:
        target += "?" + urlencode({k: v for k, v in query.items() if v is not None})
    data = None
    if body is not None:
        data = json.dumps({k: v for k, v in body.items() if v is not None}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(target, data=data, headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            with exc:
                message = json.loads(exc.read().decode("utf-8"))["error"]
        except (ValueError, KeyError, TypeError, OSError):
            message = f"HTTP {exc.code}"
        raise BoardError(message) from None
    except (urllib.error.URLError, OSError) as exc:
        raise Unreachable(f"任务板服务没启动或连不上（{url}）：{getattr(exc, 'reason', exc)}。"
                          "先运行 src/heimdl/server.py；没有返回值就不能当作已经记下。") from None
    except ValueError:
        raise BoardError(f"{url} 返回的不是任务板的数据，检查地址和端口") from None
