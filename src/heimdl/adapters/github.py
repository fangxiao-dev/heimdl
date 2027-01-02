"""用 gh 读任务绑定的 PR 与 CI 状态，报给核心。读失败就报 unreadable。

另读卡着的任务所等链接上的评论（只读）；读失败的链接什么都不报。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import texts  # noqa: E402
from client import DEFAULT_URL, BoardError, call  # noqa: E402
from texts import t  # noqa: E402

BAD = {"FAILURE", "ERROR", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}     # 真的失败
NOT_RUN = {"CANCELLED", "STALE"}
GOOD = {"SUCCESS", "NEUTRAL"}
OVER = BAD | NOT_RUN | GOOD | {"SKIPPED"}      # 有了结论的；其余都算还在检查
TICK = 5        # 秒：多久看一次有没有新绑还没读的

THREAD = re.compile(r"^https://([^/]+)/([^/]+)/([^/]+)/(pull|issues)/(\d+)(?=/|$)")
SAID = "id author { __typename login } url body"
# shortcut: 每处只取最新 100 条（审查 50 条、每条审查里 50 条行评）；两次读之间超过这个数会漏，到时再翻页
COMMENTS = """query($u: URI!) { resource(url: $u) {
  ... on Issue { comments(last: 100) { nodes { %(said)s createdAt } } }
  ... on PullRequest {
    comments(last: 100) { nodes { %(said)s createdAt } }
    reviews(last: 50) { nodes { %(said)s submittedAt comments(last: 50) { nodes { %(said)s createdAt } } } }
  } } }""" % {"said": SAID}


def ci_of(checks: list) -> str:
    # CheckRun 看 conclusion（没跑完时为空），StatusContext 看 state
    results = [c.get("conclusion") or c.get("state") or "PENDING" for c in checks]
    if not results:
        return "none"
    if any(r in BAD for r in results):
        return "failed"
    if any(r not in OVER for r in results):
        return "pending"
    # 被取消、过时，或整批都跳过：没跑成。个别跳过的条件任务不影响通过
    return "incomplete" if any(r in NOT_RUN for r in results) or not any(r in GOOD for r in results) else "passed"


def read(url: str, gh: str = "gh") -> dict:
    try:
        if not url.startswith("https://"):
            raise ValueError(t("adapter.notHttps"))
        done = subprocess.run([gh, "pr", "view", url, "--json",
                               "state,isDraft,title,statusCheckRollup,mergeable,reviewDecision"],
                              capture_output=True, encoding="utf-8", timeout=30)
        if done.returncode:
            raise ValueError(done.stderr.strip() or t("adapter.ghExit", code=done.returncode))
        data = json.loads(done.stdout)
        state = "draft" if data.get("isDraft") and data["state"] == "OPEN" else data["state"].lower()
        return {"url": url, "state": state, "ci": ci_of(data.get("statusCheckRollup") or []),
                "title": data.get("title") or "",
                # mergeable 为 UNKNOWN 是 GitHub 还没算完，不当冲突
                "review": (data.get("reviewDecision") or "").lower(), "mergeable": (data.get("mergeable") or "").lower()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        return {"url": url, "state": "unreadable", "error": t("adapter.cannotRead", why=exc)[:300]}


def seconds(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def read_comments(url: str, host: str, gh: str = "gh") -> list | None:
    """一条 PR 或 issue 上的评论：会话区、带正文的审查、审查里的行评。读不到返回 None。"""
    try:
        done = subprocess.run([gh, "api", "graphql", "--hostname", host, "-f", f"query={COMMENTS}", "-f", f"u={url}"],
                              capture_output=True, encoding="utf-8", timeout=60)     # 评论多的 PR 要十几秒
        if done.returncode:
            raise ValueError(done.stderr.strip() or t("adapter.ghExit", code=done.returncode))
        node = json.loads(done.stdout)["data"]["resource"]
        if not node:
            raise ValueError("没有这个链接，或无权读")
        said = [(one, one["createdAt"]) for one in node["comments"]["nodes"]]
        for review in (node.get("reviews") or {}).get("nodes", []):
            submitted = review["submittedAt"]
            if not submitted:       # 还没提交的草稿
                continue
            said.append((review, submitted))
            # 草稿里先写的行评，到提交那刻才算说出来
            said += [(one, max(one["createdAt"], submitted)) for one in review["comments"]["nodes"]]
        out = []
        for one, stamp in said:
            if (one.get("body") or "").strip():
                author = one.get("author") or {}
                out.append({"id": one["id"], "author": author.get("login") or "ghost", "bot": author.get("__typename") == "Bot",
                            "at": seconds(stamp), "text": one["body"], "link": one.get("url") or url})
        return out
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"读不到评论 {url}：{str(exc)[:200]}", file=sys.stderr, flush=True)
        return None


def who(login: str) -> str:
    return login.lower().removesuffix("[bot]")


def collect(links: list, gh: str = "gh", ignore: list = ()) -> list:
    """每个链接对应的评论，同一条 PR/issue 一轮只读一次；不是这两种的链接和读不到的都略过。"""
    skip, cache, out = {who(x) for x in ignore}, {}, []
    for link in links:
        found = THREAD.match(link)
        if not found:
            continue
        url = found[0]
        if url not in cache:
            cache[url] = read_comments(url, found[1], gh)
        if cache[url] is not None:
            out.append({"url": link, "comments": [c for c in cache[url] if who(c["author"]) not in skip]})
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把 PR 与 CI 状态报给任务板")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--gh", default="gh")
    parser.add_argument("--ignore-author", action="append", default=[], metavar="账号", help="这个账号的评论不报，可重复写")
    parser.add_argument("--watch", type=float, default=0, metavar="秒", help="每隔多少秒再读一次（核心 30 分钟视为过期）")
    parser.add_argument("--lang", choices=texts.LANGS, help="报到页面上的话用什么语言，默认 en")
    args = parser.parse_args(argv)
    texts.DEFAULT_LANG = args.lang or texts.DEFAULT_LANG
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    next_round = 0.0
    while True:
        try:
            listed = call(args.url, "/api/prs")
            urls, full = listed.get("unread", []), time.time() >= next_round
            if full:        # 整轮刷新；两轮之间只读新绑的
                urls = sorted({*listed["prs"], *urls})
            if urls or not args.watch:
                stored = call(args.url, "/api/facts/prs", {"by": "github", "prs": [read(u, args.gh) for u in urls]})
            if full:        # 状态报完再读评论：刚合入的卡已经不算卡着
                found = collect(call(args.url, "/api/replies")["links"], args.gh, args.ignore_author)
                if found:
                    call(args.url, "/api/facts/replies", {"by": "github", "links": found})
            if not args.watch:
                print(json.dumps(stored["prs"], ensure_ascii=False, indent=1))
                return 0
            if full:
                next_round = time.time() + args.watch
        except BoardError as exc:
            print(f"上报失败：{exc}", file=sys.stderr, flush=True)
            if not args.watch:
                return 2
        time.sleep(min(args.watch, TICK))


if __name__ == "__main__":
    sys.exit(main())
