"""命令行 tb：只转调任务板接口。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from client import DEFAULT_URL, BoardError, Unreachable, call, inbox


def out(value):
    sys.stdout.buffer.write(json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def wait(url: str, space: str | None, by: str, me: str, interval: float, give_up: int, hints: bool = False) -> dict:
    """没有新答复或留言（带 --hints 时还有线索和重看清单）就一直等；服务连续连不上就报错退出，不装作还在等。"""
    failures = 0
    while True:
        try:
            call(url, "/api/heartbeat", {"by": me or by, "space": space, "session": me})
            found = call(url, "/api/inbox", {"by": by, "space": space, "new_only": True, "session": me,
                                             "mine": True if space is None else None, "hints": hints or None,
                                             "review": hints or None})
            failures = 0
        except Unreachable:
            failures += 1
            if failures >= give_up:
                raise
        else:
            if found["decisions"] or found["messages"] or found.get("hints") or found.get("review"):
                return found
        time.sleep(min(interval, 10))       # 心跳 30 秒过期，间隔不能拉太长


class Parser(argparse.ArgumentParser):
    def error(self, message):
        hint = "；空间名带空格要加引号" if "unrecognized arguments" in message else ""
        usage = " ".join(self.format_usage().split()[1:])
        sys.stderr.buffer.write(f"参数不对（{message}）{hint}。用法：{usage}\n".encode("utf-8"))
        sys.exit(2)


def build() -> argparse.ArgumentParser:
    parser = Parser(prog="tb", description="任务板命令行")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--by", default=os.environ.get("TB_BY"), help="写入者名字（或设 TB_BY）")
    parser.add_argument("--me", default=os.environ.get("TB_SESSION"), help="你自己的会话登记名（或设 TB_SESSION）")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text, *positional):
        sub = commands.add_parser(name, help=help_text)
        for item in positional:
            sub.add_argument(item)
        return sub

    brief = command("brief", "现状速览")
    brief.add_argument("name", nargs="?", help="空间名；也可写 --space")
    brief.add_argument("--space")
    command("show", "空间卡片，或再给任务看详情", "space").add_argument("task", nargs="?")
    command("changes", "某个游标之后的变化").add_argument("--since", type=int, default=0)
    command("update", "用 JSON 建或改（参数或 - 从标准输入读）", "json")
    task = command("task", "建或改一个任务", "space", "key")
    for flag in ("title", "status", "next", "waiting-on", "state", "needed-for"):
        task.add_argument(f"--{flag}")
    task.add_argument("--group", help="组名；传空串拿出来")
    task.add_argument("--stage", help="短进度，任务行右侧一句话，最多 12 个字；传空串清掉")
    for flag in ("session", "pr", "related", "waits-for", "waits-for-pr"):
        task.add_argument(f"--{flag}", action="append", help="整体替换，可重复")
        task.add_argument(f"--add-{flag}", action="append", help="只加这一项")
        task.add_argument(f"--remove-{flag}", action="append", help="只减这一项")
    again = command("recheck", "看过了、仍要等：6 小时内不再列进清单")
    again.add_argument("space", nargs="?")
    again.add_argument("key", nargs="*", help="任务短名，可以多个")
    again.add_argument("--overdue", action="store_true", help="确认当前超时清单里的全部（可再给空间名收窄）")
    ask = command("ask", "提一件待定事项", "space", "question")
    for flag in ("task", "background", "suggestion", "session"):
        ask.add_argument(f"--{flag}")
    ask.add_argument("--option", action="append")
    command("inbox", "取没处理完的答复和留言；不给 --space 只取 --me 认领的空间。没带 --me（也没设 TB_SESSION）只看不标记").add_argument("--space")
    done = command("done", "标记已处理", "id", "result")
    done.add_argument("--withdraw", action="store_true")
    done.add_argument("--revised", type=int, help="他改过答复时，你处理的是哪一版")
    command("chat", "他在聊天里答过了：记原话", "id", "words").add_argument("--result")
    command("claim", "认领空间（可同时负责几个）", "space", "session")
    command("release", "放弃认领", "space", "session")
    waiting = command("wait", "等新的答复或留言，有了就打印并退出")
    waiting.add_argument("--space", help="不给就是自己负责的全部空间")
    waiting.add_argument("--hints", action="store_true", help="出现新的线索（机器读出来的“可能在等你”）或重看清单也退出")
    waiting.add_argument("--me", default=argparse.SUPPRESS, help="同全局的 --me，写在 wait 后面也认")
    waiting.add_argument("--interval", type=float, default=3)
    waiting.add_argument("--give-up", type=int, default=10, help="连续连不上多少次后退出")
    return parser


def run(a) -> dict:
    a.by = a.by or a.me or "tb"
    if a.command == "brief":
        return call(a.url, "/api/brief", query={"space": a.name or a.space})
    if a.command == "show":
        if a.task:
            return call(a.url, "/api/task", query={"space": a.space, "task": a.task})
        return call(a.url, "/api/space", query={"name": a.space})
    if a.command == "changes":
        return call(a.url, "/api/changes", query={"since": a.since})
    if a.command == "update":
        raw = sys.stdin.buffer.read().decode("utf-8-sig") if a.json == "-" else a.json
        try:
            body = json.loads(raw)
            body.setdefault("by", a.by)
        except (ValueError, AttributeError):
            raise BoardError("update 要一个 JSON 对象") from None
        return call(a.url, "/api/update", body)
    if a.command == "task":
        fields = {"key": a.key, "title": a.title, "status": a.status, "next": a.next, "waiting_on": a.waiting_on,
                  "state": a.state, "group": a.group, "stage": a.stage, "sessions": a.session, "prs": a.pr, "related": a.related,
                  "add_sessions": a.add_session, "remove_sessions": a.remove_session, "add_prs": a.add_pr,
                  "remove_prs": a.remove_pr, "add_related": a.add_related, "remove_related": a.remove_related,
                  "waits_for": a.waits_for, "add_waits_for": a.add_waits_for, "remove_waits_for": a.remove_waits_for,
                  "needed_for": a.needed_for, "waits_for_prs": a.waits_for_pr, "add_waits_for_prs": a.add_waits_for_pr,
                  "remove_waits_for_prs": a.remove_waits_for_pr}
        item = {k: v for k, v in fields.items() if v is not None}
        return call(a.url, "/api/update", {"by": a.by, "space": a.space, "tasks": [item]})
    if a.command == "recheck":
        return call(a.url, "/api/recheck", {"by": a.by, "space": a.space, "keys": a.key or None, "overdue": a.overdue})
    if a.command == "ask":
        return call(a.url, "/api/ask", {"by": a.by, "space": a.space, "question": a.question, "task": a.task,
                                        "background": a.background, "options": a.option,
                                        "suggestion": a.suggestion, "session": a.session})
    if a.command == "inbox":
        if a.me:
            return inbox(a.url, a.by, a.space, a.me)
        # 没报自己是谁：只看。核心对拍板人本人的取件不记“已看到”，借他的名字来读，什么也不写
        user = call(a.url, "/api/spaces")["user"]
        return {**call(a.url, "/api/inbox", {"by": user, "space": a.space}), "note": "只看，没有标记已看到。要接手带 --me 登记名。"}
    if a.command == "done":
        return call(a.url, "/api/done", {"by": a.by, "id": a.id, "result": a.result, "withdraw": a.withdraw,
                                         "revised": a.revised})
    if a.command == "chat":
        return call(a.url, "/api/answer", {"by": a.by, "id": a.id, "note": a.words, "via": "chat",
                                           "result": a.result, "session": a.me})
    if a.command in ("claim", "release"):
        return call(a.url, f"/api/{a.command}", {"by": a.by, "space": a.space, "session": a.session})
    if not a.me:
        raise BoardError("wait 要带 --me 登记名（或设 TB_SESSION）：心跳靠它认出是哪个会话在等")
    found = wait(a.url, a.space, a.by, a.me, a.interval, a.give_up, a.hints)
    if found["read_only"]:
        sys.stderr.buffer.write(f"只读：这些空间另有负责人 {found['read_only']}；是你就带 --me 或先 claim\n".encode("utf-8"))
    return found


def main(argv=None) -> int:
    args = build().parse_args(argv)
    try:
        out(run(args))
    except BoardError as exc:
        sys.stderr.buffer.write(f"{exc}\n".encode("utf-8"))
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
