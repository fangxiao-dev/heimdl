"""用 gh 读任务绑定的 PR 与 CI 状态，报给核心。读失败就报 unreadable。"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把 PR 与 CI 状态报给任务板")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--gh", default="gh")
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
