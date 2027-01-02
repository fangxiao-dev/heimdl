"""Claude Code 适配层：只读 ~/.claude/jobs/<短id>/state.json，翻译成统一状态送进核心。

桌面版会话是可选来源（--desktop），读法在 claude_desktop.py；两处同名要一起排，所以从这里一起报。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import texts  # noqa: E402
from adapters import claude_desktop, digest  # noqa: E402
from client import DEFAULT_URL, BoardError, call  # noqa: E402
from texts import t  # noqa: E402

TAIL = 4 * 1024 * 1024
_MESSAGES: dict = {}    # 记录路径 → ((修改时间, 大小), 消息)
_REPLIED: dict = {}     # (记录路径, detail 开头) → (updatedAt, 是否已回)
WRAPPED = re.compile(r"<(?:cross-session-message|agent-message)\b[^>]*>(.*)", re.S)    # 别的会话插话的外壳
PEER = re.compile(r"\s*(?:Another Claude session sent a message:\s*)?<(cross-session|agent)-message\b")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
NOTICES = ("<task-notification", "<side-sessions-event", "<local-command", "<command-name>", "[Request interrupted")


def messages(transcript: str) -> list[dict]:
    """会话记录里最近的对话消息：只要双方的文字，不要工具输出、子代理和系统注入。读不到为空。"""
    if not transcript:
        return []
    path = Path(transcript)
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if _MESSAGES.get(transcript, (None,))[0] == stamp:
            return _MESSAGES[transcript][1]
        with path.open("rb") as stream:
            stream.seek(max(0, stat.st_size - TAIL))
            lines = stream.read().decode("utf-8", errors="replace").split("\n")
    except OSError:
        return []
    found = []
    for line in lines[1:] if stat.st_size > TAIL else lines:
        try:
            entry = json.loads(line)
            role = entry["type"]
            if role not in ("user", "assistant") or any(
                    entry.get(k) for k in ("isSidechain", "isMeta", "isCompactSummary")):
                continue
            if role == "user" and (entry.get("origin") or {}).get("kind") not in (None, "human"):
                continue
            content = entry["message"]["content"]
            texts = [content] if isinstance(content, str) else [
                b.get("text") or "" for b in content if b.get("type") == "text"]
            text = "\n".join(t for t in texts if t.strip()
                             and not (role == "user" and t.startswith(("<", "[Request interrupted"))))
            if text:
                found.append({"id": entry.get("uuid") or entry["timestamp"], "role": role, "text": text,
                              "time": entry.get("timestamp") or ""})
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    _MESSAGES[transcript] = (stamp, found[-digest.HISTORY:])
    return found[-digest.HISTORY:]


def is_reply(said: str, meta) -> bool:
    """这条用户消息算不算有人回了话。系统通知、工具结果、子代理回报都不算。"""
    wrapper = PEER.match(said)
    if wrapper:                             # 别的会话回的话在记录里标着 meta，但算回复
        return wrapper[1] == "cross-session"
    body = REMINDER.sub("", said).strip()
    return not meta and bool(body) and not body.startswith(NOTICES)


def scan_replied(head: str, transcript: str) -> bool:
    """整份记录从头看一遍（长会话里那句话离末尾很远）。打不开抛 OSError。"""
    asked = answered = False
    with open(transcript, "rb") as lines:
        for line in lines:
            # 先按字节筛掉工具结果和无关条目，几十 MB 的记录才读得快
            if b'"tool_result"' in line or not (b'"user"' in line or b"queued_command" in line
                                                or (b'"assistant"' in line and b'"text"' in line)):
                continue
            try:
                entry = json.loads(line.decode("utf-8", errors="replace"))
                if entry.get("isSidechain"):
                    continue
                kind, meta = entry["type"], entry.get("isMeta") or entry.get("isCompactSummary")
                if kind in ("user", "assistant"):
                    content = entry["message"]["content"]
                elif entry["attachment"]["type"] == "queued_command":     # 它正忙时发来的
                    content = entry["attachment"]["prompt"]
                else:
                    continue
                said = content if isinstance(content, str) else " ".join(
                    b.get("text") or "" for b in content if b.get("type") == "text")
                inner = WRAPPED.search(said)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if kind == "assistant":
                if not meta and head in "".join(said.split()):
                    asked, answered = True, False       # 问了（或又问了一遍），此前的回复不算
                continue
            if any("".join(t.split()).startswith(head) for t in (said, inner[1] if inner else "")):
                return True                             # detail 就是别人发给它的原话
            if asked and is_reply(said, meta):
                answered = True
    return answered


def replied(detail: str, transcript: str, stamp: str | None) -> bool:
    """detail 这句是否已经不用等了：它是别人发来的原话，或它问完之后有人回过话。比较只取开头 60 个非空白字。

    结果按（记录、开头、updatedAt）缓存：状态文件没改过就不重读记录。
    """
    head = "".join(detail.split())[:60]
    if len(head) < 4 or not transcript:
        return False
    cached = _REPLIED.get((transcript, head))
    if cached and stamp and cached[0] == stamp:
        return cached[1]
    try:
        result = scan_replied(head, transcript)
    except OSError:
        return False
    _REPLIED[(transcript, head)] = (stamp, result)
    return result


def transcript_of(data: dict, job: Path) -> str:
    """会话记录的路径。会话换了工作目录，记录跟着搬家，状态文件里的旧路径就空了：按会话 ID 找。"""
    path, ident = data.get("linkScanPath") or "", data.get("sessionId")
    if path and ident and not Path(path).exists():
        found = sorted((job.parent.parent / "projects").glob(f"*/{ident}.jsonl"), key=lambda p: p.stat().st_mtime)
        path = str(found[-1]) if found else path
    return path


def alive(job: Path) -> bool:
    """守护进程的名单里还有没有这个 job 的进程。结束了的 job 可能留着过时的在办计数；名单读不出按没有。"""
    try:
        roster = json.loads((job.parent.parent / "daemon" / "roster.json").read_text(encoding="utf-8"))
        return job.name in roster["workers"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def translate(name: str, job: Path) -> dict:
    """读一个 job 目录。任何读不出、认不得的情况都报 unreadable，不带旧值。"""
    try:
        data = json.loads((job / "state.json").read_text(encoding="utf-8"))
        state, tempo = data["state"], data.get("tempo")
        transcript = transcript_of(data, job)
        if state == "blocked":
            # 有人回话后它已接着干，状态却还没刷新：detail 里是别人的原话，或它那句答过的问句
            stale = (tempo == "active" and not data.get("needs")
                     and replied(data.get("detail") or "", transcript, data.get("updatedAt")))
            unified = "running" if stale else "waiting"
        elif state in ("working", "starting", "running") or (state == "done" and tempo == "active"):
            # starting / running 是刚被续上时的写法
            unified = "running"     # done 但 tempo 为 active：刚被唤醒
        elif state in ("done", "stopped"):
            unified = "done"
        elif state == "failed":
            unified = "failed"
        else:
            raise ValueError(t("adapter.badState", state=state))
        question = ""
        if unified == "waiting":
            question = data.get("needs") or data.get("detail") or ""
        elif state == "working":    # 正式字段 needs：状态仍是在跑，同时带问句
            question = data.get("needs") or ""
        stamp = data.get("updatedAt")
        flight = data.get("inFlight") or {}
        children = int(flight.get("tasks") or 0) + int(flight.get("queued") or 0)
        if state == "done" and children and alive(job):
            unified = "running"     # 自己说做完了，子代理或后台命令还在跑
        return {
            "name": name, "state": unified, "question": question,
            "_transcript": transcript,      # 只给摘要读，不上报
            "detail": data.get("detail") or "",
            "ref": data.get("sessionId") or job.name,
            "cwd": data.get("cwd") or "",
            "updated_at": datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() if stamp else None,
            "children": children,
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"name": name, "state": "unreadable", "error": t("adapter.cannotReadJob", what=job.name, why=f"{type(exc).__name__}: {exc}")[:300]}


def discover(jobs: Path, mapped: dict, hours: float, watched: dict, desktop=None) -> list[dict]:
    """映射之外的会话按自己的名字上报：近期还活着的；核心要盯着的（绑了任务，或刚才还活着要报结束）。"""
    cutoff = time.time() - hours * 3600
    bound, alive_before = set(watched.get("bound", ())), set(watched.get("alive", ()))
    candidates = []
    for job in jobs.iterdir() if jobs.is_dir() else ():
        path = job / "state.json"
        try:
            if job.name in mapped.values():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            name = data.get("name") or job.name
            stamp = data.get("updatedAt")
            stamp = (datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() if stamp
                     else path.stat().st_mtime)
        except (OSError, ValueError, TypeError, AttributeError):
            continue    # 没登记又读不出的，无从认领
        candidates.append((stamp, job.name, name, lambda label, job=job: translate(label, job)))
    found, taken = [], set(mapped)
    if desktop:
        held = set()        # 后台会话占着的盯着的名字：在跑、在问，或近期动过。不能按标题让给停着的桌面会话
        for stamp, short, name, make in candidates:
            if name in bound | alive_before:
                fact = translate(name, jobs / short)
                if stamp >= cutoff or fact["state"] in ("running", "waiting") or fact.get("question"):
                    held.add(name)
        more, shared = desktop.candidates(mapped, bound | alive_before, held)
        candidates += more
        for name in (shared & (bound | alive_before)) - taken:    # 说不清是哪一个：明说读不到，不留旧值
            found.append({**desktop.unreadable(name, "adapter.sameName"), "discovered": True})
        taken |= shared
    for stamp, short, name, make in sorted(candidates, key=lambda c: c[:3], reverse=True):    # 同名时最新的拿本名
        recent = stamp >= cutoff
        if name in taken:
            name = f"{name}@{short}"
        if not (recent or name in bound):
            continue
        fact = make(name)
        alive = fact["state"] in ("running", "waiting")
        if not (name in bound or (recent and (alive or name in alive_before))):
            continue
        taken.add(name)
        found.append({**fact, "discovered": True})
    return found


def collect(jobs: Path, mapped: dict, hours: float = 0, watched: dict | None = None,
            desktop: claude_desktop.Desktop | None = None) -> list[dict]:
    if desktop:
        desktop.refresh()
    facts = [desktop.fact(name, short) if desktop and claude_desktop.reader.ID.fullmatch(short) else translate(name, jobs / short)
             for name, short in mapped.items()]
    if hours > 0 and (jobs.is_dir() or desktop):
        facts += discover(jobs, mapped, hours, watched or {}, desktop)
    return facts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把 Claude Code 会话状态报给任务板")
    parser.add_argument("--map", action="append", default=[], metavar="登记名=短id")
    parser.add_argument("--config", type=Path, help='JSON 文件 {"登记名": "短id"}，每轮重读')
    parser.add_argument("--jobs-dir", type=Path, default=Path.home() / ".claude" / "jobs")
    parser.add_argument("--desktop", action="store_true", help="也读桌面版会话；--map 里可写 登记名=local_…")
    parser.add_argument("--discover", type=float, default=24, metavar="小时",
                        help="另报映射外这么久内还活着的会话；0 关掉")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--watch", type=float, default=0, metavar="秒", help="每隔多少秒再报一次（核心 300 秒视为过期）")
    parser.add_argument("--digest-model", default=digest.MODEL)
    parser.add_argument("--digest-endpoint", default=digest.ENDPOINT)
    parser.add_argument("--lang", choices=texts.LANGS, help="报到页面上的话用什么语言，默认 en")
    args = parser.parse_args(argv)
    texts.DEFAULT_LANG = args.lang or texts.DEFAULT_LANG
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    if any("=" not in item for item in args.map):
        parser.error("--map 要写成 登记名=短id")
    worker = None       # 摘要另开线程：调模型慢，不能拖住状态上报
    desktop = claude_desktop.Desktop(args.jobs_dir.parent, talk=messages) if args.desktop else None
    while True:
        try:
            mapped = json.loads(args.config.read_text(encoding="utf-8")) if args.config else {}
            mapped.update(item.split("=", 1) for item in args.map)
            watched = call(args.url, "/api/watched") if args.discover else {}
            facts = collect(args.jobs_dir, mapped, args.discover, watched, desktop)
            sources = [{"name": f["name"], "state": f["state"], "updated_at": f.get("updated_at"),
                        "source": f.pop("_transcript", "")} for f in facts]
            stored = call(args.url, "/api/facts/sessions", {"by": "claude_code", "sessions": facts})["sessions"]
            if not (worker and worker.is_alive()):
                worker = threading.Thread(target=digest.run_round, daemon=True,
                                          args=(args.url, sources, messages, args.digest_model, args.digest_endpoint))
                worker.start()
            if not args.watch:
                worker.join()
                print(json.dumps(stored, ensure_ascii=False, indent=1))
                return 0
        except (BoardError, OSError, ValueError) as exc:
            print(f"上报失败：{exc}", file=sys.stderr, flush=True)
            if not args.watch:
                return 2
        time.sleep(args.watch)


if __name__ == "__main__":
    sys.exit(main())
