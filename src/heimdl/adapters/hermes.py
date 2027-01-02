"""把 Hermes 里 proxy 的聊天报给核心：它在聊天里问了拍板人、板上却没有未答的事，就算在等人。

问句由宿主的一个回复后钩子写进文件（{"name": 登记名, "question": 问句或空串, "at": 时间}），
这里只读文件，不读聊天记录。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import texts  # noqa: E402
from client import DEFAULT_URL, BoardError, call  # noqa: E402
from texts import t  # noqa: E402


_names: dict[Path, str] = {}       # 读不到时沿用上次从这个文件读到的名字


def fact(url: str, path: Path, covered: set | None = None) -> dict | None:
    """没有文件就没有可报的。这份问句写下后，板上有过这个会话提的未答事项，就不算漏挂。

    covered 记着盖住过的 (name, at)：同一份问句盖住过一次就一直算盖住。
    """
    covered = set() if covered is None else covered
    try:
        note = json.loads(path.read_text(encoding="utf-8"))
        name, question, at = note["name"], note["question"], note["at"]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"name": _names.get(path, "proxy"), "state": "unreadable", "error": t("adapter.cannotRead", why=exc)[:300]}
    _names[path] = name
    if question and ((name, at) in covered or on_board(url, name, at)):
        covered.add((name, at))
        question = ""
    # 聊天每轮说完就是停下；留着问句的，核心算在等人
    return {"name": name, "state": "done", "question": question, "updated_at": at}


def on_board(url: str, name: str, at: float) -> bool:
    """现在还开着，或 at 之后才答复、撤回的，都算。处理完的事项只有 /api/task 给。"""
    def covers(items):
        return any(d["session"] == name and (d["answered_at"] or d["done_at"] or float("inf")) > at for d in items)

    for s in call(url, "/api/spaces")["spaces"]:
        if not (s["pending_count"] or (s["changed_at"] or 0) > at):
            continue
        space = call(url, "/api/space", query={"name": s["name"]})
        if covers(decisions(space)) or any(
                task["changed_at"] > at
                and covers(call(url, "/api/task", query={"space": s["name"], "task": task["key"]})["decisions"])
                for task in space["tasks"]):
            return True
    return False


def decisions(space: dict) -> list:
    return space["decisions"] + [d for task in space["tasks"] for d in task["decisions"]]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把主控聊天里没挂上板的问题报给任务板")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--watch", type=float, default=0, metavar="秒")
    parser.add_argument("--chat", default="", metavar="链接", help="打开这个 proxy 聊天的链接；协议要在配置里放行，页面才给按钮")
    parser.add_argument("--lang", choices=texts.LANGS, help="报到页面上的话用什么语言，默认 en")
    args = parser.parse_args(argv)
    texts.DEFAULT_LANG = args.lang or texts.DEFAULT_LANG
    sys.stderr.reconfigure(encoding="utf-8")
    covered = set()
    while True:
        try:
            found = fact(args.url, args.file, covered)
            if found:
                found["link"] = args.chat       # 问句文件读不到时也带着：链接来自配置，不靠那个文件
                call(args.url, "/api/facts/sessions", {"by": "hermes", "sessions": [found]})
        except BoardError as exc:
            print(f"上报失败：{exc}", file=sys.stderr, flush=True)
            if not args.watch:
                return 2
        if not args.watch:
            return 0
        time.sleep(args.watch)


if __name__ == "__main__":
    sys.exit(main())
