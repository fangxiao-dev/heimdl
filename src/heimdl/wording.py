"""变化记录 → 一句能直接显示的话：不带任务短名、JSON 和内部状态值。读时生成，老记录一样能用。"""
from __future__ import annotations

import json
import re

TASK_STATE = ("active", "planned", "paused", "done")
SESSION = ("running", "waiting", "done", "failed", "unreadable")
PR_READ = ("open", "draft", "merged", "closed")     # 读到了的状态
CI = {word: key for key, words in (       # 老记录里可能是上游的原词，一并认
    ("ciWord.passed", "passed success pass neutral"),
    ("ciWord.failed", "failed failure fail error timed_out action_required startup_failure"),
    ("ciWord.pending", "pending running in_progress queued expected waiting requested"),
    ("ciWord.incomplete", "incomplete cancelled canceled stale skipped"),
    ("ciWord.none", "none")) for word in words.split()}
LABEL = ("status", "next", "summary", "intro", "stage", "needed_for")
CHAT_ONLY = "已在聊天里答复"      # 记录里存的原样标记，显示时按语言换掉


NEVER_LINK = ("javascript", "file", "data", "vbscript")      # 配置里写了也不放行
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*")


def link_scheme(name) -> str:
    """配置里要额外放行的链接协议名；不合规就报错。"""
    if not isinstance(name, str) or not SCHEME.fullmatch(name) or name in NEVER_LINK:
        raise ValueError(f"链接协议写协议名（不带冒号），且不能是 {'、'.join(NEVER_LINK)}：{name!r}")
    return name


def clip(text: str, size: int = 100) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= size else text[:size] + "…"


def listed(raw: str) -> list:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def pr_name(url: str) -> str:
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return f"#{tail}" if tail.isdigit() else url


def answer_words(text: str, options: list, t) -> str:
    """记录里选项和附言是接在一起的：按这件事的选项把两者分开。"""
    picked = max((o for o in options if text == o or text.startswith(o + " ")), key=len, default="")
    note = text[len(picked):].strip() if picked else text
    parts = ([t("change.picked", option=clip(picked, 40))] if picked else []) + ([t("change.note", note=clip(note))] if note else [])
    return t("change.bar").join(parts)


def pr_say(db, row, t) -> str:
    """只说真的变化；第一次读到、读不到、读回原样返回空串（页面不显示）。"""
    def read(raw):
        state, _, ci = raw.lower().partition(" ")
        return (state, CI.get(ci, "")) if state in PR_READ else None

    now, before = read(row["new"]), read(row["old"])
    if now and not before and row["old"]:       # 上一条是读不到：往前找最后一次读到的
        earlier = db.execute("SELECT new FROM changes WHERE kind='pr' AND ref=? AND space_id=? AND task=? AND seq<?"
                             " ORDER BY seq DESC", (row["ref"], row["space_id"], row["task"], row["seq"]))
        before = next((found for found in (read(r[0]) for r in earlier) if found), None)
    if not now or not before or now == before:
        return ""
    return t("change.prCi" if now[1] else "change.pr", name=pr_name(row["ref"]), state=t("wpr." + now[0]), ci=t(now[1]) if now[1] else "")


def say(db, row, owner: str, t) -> str:
    kind, field, ref, old, new, by = (row[k] for k in ("kind", "field", "ref", "old", "new", "by"))
    if kind == "confirm":
        return t("change.confirmed")
    if kind == "task":
        if field == "created":
            return t("change.taskCreated", title=clip(new))
        if field == "title":
            return t("change.title", title=clip(new))
        if field in LABEL:
            return t("change.set", label=t("label." + field), value=clip(new)) if new else t("change.cleared", label=t("label." + field))
        if field == "group":
            return t("change.group", value=clip(new)) if new else t("change.ungrouped")
        if field == "waiting_on":
            return t("change.waitingOn", value=clip(new)) if new else t("change.notWaiting")
        if field == "state":
            return t("change.state", state=t("state." + new) if new in TASK_STATE else new)
        if field == "waits_for":
            titles = []
            for key in listed(new):
                found = db.execute("SELECT title FROM tasks WHERE space_id=? AND key=?", (row["space_id"], key)).fetchone()
                titles.append(t("change.quoted", title=found[0]) if found else t("change.lostTask"))
            return t("change.waitsFor", titles=t("change.list").join(titles)) if titles else t("change.noWaitsFor")
        if field == "waits_for_prs":
            urls = listed(new)
            return t("change.waitsForPrs", names=t("change.list").join(map(pr_name, urls))) if urls else t("change.noWaitsForPrs")
        if field == "related":
            titles = []
            for key in listed(new):
                found = db.execute("SELECT title FROM tasks WHERE space_id=? AND key=?", (row["space_id"], key)).fetchone()
                titles.append(t("change.quoted", title=found[0]) if found else t("change.lostTask"))
            return t("change.related", titles=t("change.list").join(titles)) if titles else t("change.noRelated")
        if field == "sessions":
            names = listed(new)
            return t("change.sessions", names=t("change.list").join(names)) if names else t("change.noSessions")
        if field == "prs":
            urls = listed(new)
            return t("change.prs", names=t("change.list").join(map(pr_name, urls))) if urls else t("change.noPrs")
    if kind == "space":
        if field == "created":
            return t("change.spaceCreated", name=new)
        if field == "name":
            return t("change.spaceRenamed", name=new)
        if field in LABEL:
            return t("change.set", label=t("label." + field), value=clip(new)) if new else t("change.cleared", label=t("label." + field))
        return t({"links": "change.links", "project_dir": "change.projectDir"}.get(field, "change.spaceInfo"))
    if kind == "decision":
        found = db.execute("SELECT question,options,withdrawn FROM decisions WHERE id=?", (ref[1:],)).fetchone()
        question, options, withdrawn = (found[0], listed(found[1]), found[2]) if found else ("", [], 0)
        about = t("change.quoted", title=clip(question, 30)) if question else ""
        gap = " " if about and t.keywords.get("_lang") == "en" else ""      # 英文里事项名前要有个空格
        about = gap + about
        if field == "asked":
            return t("change.asked", question=clip(new))
        if field in ("answered", "reanswered"):
            if new == CHAT_ONLY:
                return t("change.youSaidInChat", about=about.lstrip() + " " if gap else about)
            if by == owner:
                head = "change.youChanged" if field == "reanswered" else "change.youAnswered"
            else:
                head = "change.recorded"
            return t(head, about=about, words=answer_words(new, options, t))
        if field == "words":
            return t("change.words", about=about, words=clip(new))
        if field == "seen":
            return t("change.seen", about=about)
        if field == "processed":
            return t("change.withdrawn" if withdrawn else "change.processed", about=about, result=clip(new))
    if kind == "message":
        if field == "written":
            return t("change.youWrote" if by == owner else "change.reply", text=clip(new))
        if field == "seen":
            return t("change.messageSeen")
        if field == "processed":
            return t("change.messageDone", result=clip(new))
    if kind == "claim":
        return t("change.claimed", name=ref, space=new) if new else t("change.released", name=ref, space=old)
    if kind == "session":
        state, _, question = new.partition("：")
        if question and state == "running":
            return t("change.sessionWaiting", name=ref, question=clip(question))
        return t("change.sessionAsking" if question else "change.session", name=ref, state=t("wses." + state) if state in SESSION else state, question=clip(question))
    if kind == "pr":
        return pr_say(db, row, t)
    if kind == "scan":
        return t("change.scanOn" if new == "1" else "change.scanOff")
    if kind == "settings":
        if field == "enabled":
            return t("change.digestOn" if new == "1" else "change.digestOff")
        seconds = int(new)
        return t("change.digestMinutes", n=seconds // 60) if seconds % 60 == 0 else t("change.digestSeconds", n=seconds)
    return t("change.other")
