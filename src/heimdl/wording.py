"""变化记录 → 一句能直接显示的中文：不带任务短名、JSON 和英文状态值。读时生成，老记录一样能用。"""
from __future__ import annotations

import json

TASK_STATE = {"active": "进行中", "planned": "未开工", "paused": "已暂停", "done": "已收口"}
SESSION = {"running": "在跑", "waiting": "停下等人", "done": "已结束", "failed": "失败了", "unreadable": "读不到"}
PR = {"open": "打开", "draft": "草稿", "merged": "已合入", "closed": "已关闭", "unreadable": "读不到", "unread": "还没读"}
PR_READ = ("open", "draft", "merged", "closed")     # 读到了的状态
CI = {word: text for text, words in (       # 老记录里可能是上游的原词，一并认
    ("CI 通过", "passed success pass neutral"),
    ("CI 失败", "failed failure fail error timed_out action_required startup_failure"),
    ("CI 进行中", "pending running in_progress queued expected waiting requested"),
    ("CI 没跑成", "incomplete cancelled canceled stale skipped"),
    ("没有 CI", "none")) for word in words.split()}
LABEL = {"status": "现状", "next": "下一步", "summary": "整体进展", "intro": "简介", "stage": "进度"}
CHAT_ONLY = "已在聊天里答复"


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


def answer_words(text: str, options: list) -> str:
    """记录里选项和附言是接在一起的：按这件事的选项把两者分开。"""
    picked = max((o for o in options if text == o or text.startswith(o + " ")), key=len, default="")
    note = text[len(picked):].strip() if picked else text
    parts = ([f"选了「{clip(picked, 40)}」"] if picked else []) + ([f"附言：{clip(note)}"] if note else [])
    return "｜".join(parts)


def pr_say(db, row) -> str:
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
    return f"PR {pr_name(row['ref'])}：{PR[now[0]]}" + (f"，{now[1]}" if now[1] else "")


def say(db, row, owner: str) -> str:
    kind, field, ref, old, new, by = (row[k] for k in ("kind", "field", "ref", "old", "new", "by"))
    if kind == "confirm":
        return "确认过，没有改动"
    if kind == "task":
        if field == "created":
            return f"新建任务「{clip(new)}」"
        if field == "title":
            return f"标题改为「{clip(new)}」"
        if field in LABEL:
            return f"{LABEL[field]}：{clip(new)}" if new else f"清空了{LABEL[field]}"
        if field == "group":
            return f"分组：{clip(new)}" if new else "从分组里拿出来了"
        if field == "waiting_on":
            return f"在等：{clip(new)}" if new else "不用再等了"
        if field == "state":
            return f"标为{TASK_STATE.get(new, new)}"
        if field == "waits_for":
            titles = []
            for key in listed(new):
                found = db.execute("SELECT title FROM tasks WHERE space_id=? AND key=?", (row["space_id"], key)).fetchone()
                titles.append(f"「{found[0]}」" if found else "一个找不到的任务")
            return f"在等任务：{'、'.join(titles)}" if titles else "不用等别的任务了"
        if field == "related":
            titles = []
            for key in listed(new):
                found = db.execute("SELECT title FROM tasks WHERE space_id=? AND key=?", (row["space_id"], key)).fetchone()
                titles.append(f"「{found[0]}」" if found else "一个找不到的任务")
            return f"关联任务：{'、'.join(titles)}" if titles else "去掉了关联任务"
        if field == "sessions":
            names = listed(new)
            return f"绑定会话：{'、'.join(names)}" if names else "解除了会话绑定"
        if field == "prs":
            urls = listed(new)
            return f"绑定 PR：{'、'.join(map(pr_name, urls))}" if urls else "解除了 PR 绑定"
    if kind == "space":
        if field == "created":
            return f"新建了空间「{new}」"
        if field == "name":
            return f"空间改名为「{new}」"
        if field in LABEL:
            return f"{LABEL[field]}：{clip(new)}" if new else f"清空了{LABEL[field]}"
        return {"links": "改了资料链接", "project_dir": "改了项目目录"}.get(field, "改了空间信息")
    if kind == "decision":
        found = db.execute("SELECT question,options,withdrawn FROM decisions WHERE id=?", (ref[1:],)).fetchone()
        question, options, withdrawn = (found[0], listed(found[1]), found[2]) if found else ("", [], 0)
        about = f"「{clip(question, 30)}」" if question else ""
        if field == "asked":
            return f"提出要你定：{clip(new)}"
        if field in ("answered", "reanswered"):
            if new == CHAT_ONLY:
                return f"你说{about}已在聊天里答复"
            if by == owner:
                head = "你改了答复" if field == "reanswered" else "你答复了"
            else:
                head = "补记了你在聊天里的答复"
            return f"{head}{about}：{answer_words(new, options)}"
        if field == "words":
            return f"补记了你的原话{about}：{clip(new)}"
        if field == "seen":
            return f"agent 看到了你的答复{about}"
        if field == "processed":
            return (f"撤回了待定事项{about}：{clip(new)}" if withdrawn
                    else f"处理完了你的答复{about}，结果：{clip(new)}")
    if kind == "message":
        if field == "written":
            return f"你留言：{clip(new)}" if by == owner else f"回了留言：{clip(new)}"
        if field == "seen":
            return "agent 看到了你的留言"
        if field == "processed":
            return f"处理完了你的留言，结果：{clip(new)}"
    if kind == "claim":
        return f"会话 {ref} 开始负责空间「{new}」" if new else f"会话 {ref} 不再负责空间「{old}」"
    if kind == "session":
        state, _, question = new.partition("：")
        if question and state == "running":
            return f"会话 {ref} 在跑，同时在等：{clip(question)}"
        return f"会话 {ref} {SESSION.get(state, state)}" + (f"：{clip(question)}" if question else "")
    if kind == "pr":
        return pr_say(db, row)
    if kind == "settings":
        if field == "enabled":
            return "开启了会话摘要" if new == "1" else "关闭了会话摘要"
        seconds = int(new)
        return "会话摘要间隔改为" + (f" {seconds // 60} 分钟" if seconds % 60 == 0 else f" {seconds} 秒")
    return "有一处改动"
