"""任务板核心：数据、规则、排序、“对不上”、变化记录。不认识任何宿主。"""
from __future__ import annotations

import functools

import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import texts
from wording import PR_READ, clip, link_scheme, say, pr_name

DEFAULT_USER = "user"           # 拍板的人；他写的答复和留言才需要 agent 取。名字可配，见 Store
INTRO_MAX = 100
STAGE_MAX = 12                  # 任务行右侧的短进度，一句话就能看完
UNSEEN_AFTER = 60               # 超过这么久没被看到，页面要明说
NOT_RECEIVED_AFTER = 600        # 答复后会话仍没动
FOLD_AFTER = 24 * 3600          # 收口后折叠
QUIET_AFTER = 2 * 3600          # 没动静 / 卡片落后于会话进展
ESCALATE_AFTER = 15 * 60        # 问句这么久没人处理，才需要他去叫人
SAME_TURN = 10 * 60             # 他答完没多久就读到的问话，多半是答之前写的
IDLE_AFTER = 4 * 3600           # 没绑会话的进行中卡这么久没写，提醒 agent
SESSION_TTL = 300               # 会话事实的有效期，过期即读不到
PR_TTL = 1800
WAITER_TTL = 30
LIVE_WINDOW = 24 * 3600         # 读取过期超过这么久的会话不再进“未归类”
DIGEST_INTERVAL = (300, 60, 3600)     # 默认、最短、最长
SESSION_STATES = ("running", "waiting", "done", "failed", "unreadable")
# status_text 页面不用，只给 agent 看，不随 --lang 变
STATUS_TEXT = {"open": "等他定", "saved": "已保存", "seen": "agent 已看到",
               "processed": "已处理", "withdrawn": "已撤回", "note": "留言"}
TASK_STATES = ("active", "planned", "paused", "done")
VAGUE_WAIT = re.compile(r"前一[个件]|上一[个件]|前面|前置")
PR_NUMBER = re.compile(r"/(\d+)/?$")
LINK = re.compile(r"https://[^\s，。、；）)」”]+")
MERGE_WAIT = re.compile(r"合入|合并|合了|合完|\bmerg(e|ed|ing)\b", re.I)      # 单一个“合”会认到“合同”
ANNOTATION = re.compile(r"[（(]\s*#(\d+)\s*[）)]")
CARD_ORDER = {"running": 0, "stalled": 0, "waiting": 1, "planned": 2, "paused": 3, "done": 4}    # display_state；stalled 和 running 同档：会话停了、起了，行不挪位置
# 短进度开头几个字就说清了在等还是做完了；别的宿主可能写英文
# shortcut: 只认开头，“改好，等检查”认不出；认漏得多了再改成让写的人选
WAIT_STAGE = re.compile(r"^(在?等(?![级价同])|待(?!办)|(wait(ing)?|awaiting|blocked|pending)(?![a-z]))", re.I)
PERSON = re.compile(r"owner|对方|等人", re.I)      # 短进度里“在等一个人”的说法；拍板人另由 _his_turn 认
BARE_WAIT = re.compile(r"^(在?等待?|待|wait(ing)?|awaiting|blocked|pending)中?[。.…]*$", re.I)
DONE_STAGE = re.compile(r"^(已(合入|结票|收口|完成(?!一半|度|部分)|做完|上线)|(done|merged|completed|finished|shipped|released)(?![a-z]))",
                        re.I)
DOING_STAGE = re.compile(r"^(在(?!线|途)|(in progress|working|doing)(?![a-z]))", re.I)
TASK_TEXT = ("title", "status", "next", "waiting_on", "state", "group", "stage", "needed_for")
CONTENT_FIELDS = ("title", "status", "next", "stage", "waiting_on", "waits_for", "waits_for_prs", "needed_for")     # 写了就盖掉任务内容的字段
TASK_LISTS = ("related", "sessions", "prs", "waits_for", "waits_for_prs")
LIST_OPS = tuple(f"{op}_{name}" for name in TASK_LISTS for op in ("add", "remove"))
WAITING_GONE = 24 * 3600        # 没挂任务的会话：同一句话等这么久，页面上自动清掉
DONE_SHOWN = 86400              # 处理完的空间留言在页面上再摆这么久，让他看到结果
STOPPED_GONE = 3600             # 读不到等停着的，这么久没变化就清掉；在跑的和空间负责人不清
REPLY_MAX = 4000                # 一条回复最多存多少字
SCAN_EVERY = 2 * 3600           # 两次模型扫描最少隔这么久
SCAN_LIMIT = 48_000             # 一次请求里的资料最多这么多字
SCAN_LEADS = 5                  # 一次最多收几条线索
SCAN_LINE = 120                 # 线索那一句最多多少字
SCAN_GIVE_UP = 3                # 同一批连续这么多次没答上就跳过，免得永远卡在它上面
ANSWERED_AFTER = 3600           # waiting_on 里的链接有人回了话，过这么久这句还没改就提醒
REPLY_BATCH = 20                # 一次最多给几条回复，其余下次给：机器人多的 PR 会有上百条
OVERDUE_AFTER = 6 * 3600        # 卡着这么久（或上次确认过去这么久）就列出来重看，也是超时清单的投递间隔
PAUSED_EVERY = 24 * 3600        # 搁置的每天过一遍
SUMMARY_BEHIND = 2 * 3600       # 现状那句比任务改动早这么多，写任务的返回里提醒一句
SPACE_FIELDS = ("intro", "summary", "project_dir", "links")
# “有更新”(seq) 只认他会关心的变化；他自己的操作、机器事实、心跳、摘要都不算。参数是拍板人的名字。
NOTABLE = ("by<>? AND ((kind='task' AND field IN ('created','status','next','waiting_on','waits_for','waits_for_prs','state','stage'))"
           " OR (kind='space' AND field IN ('created','summary'))"
           " OR (kind='decision' AND field IN ('asked','processed'))"
           " OR (kind='message' AND field IN ('written','processed')))")

SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, intro TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '', project_dir TEXT NOT NULL DEFAULT '', links TEXT NOT NULL DEFAULT '[]',
  updated_at REAL NOT NULL, updated_by TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (space_id INTEGER NOT NULL, key TEXT NOT NULL, title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT '', next TEXT NOT NULL DEFAULT '', waiting_on TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'active', related TEXT NOT NULL DEFAULT '[]', sessions TEXT NOT NULL DEFAULT '[]',
  prs TEXT NOT NULL DEFAULT '[]', closed_at REAL, updated_at REAL NOT NULL, updated_by TEXT NOT NULL,
  "group" TEXT NOT NULL DEFAULT '', stage TEXT NOT NULL DEFAULT '', waits_for TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY (space_id, key));
CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, space_id INTEGER NOT NULL, task TEXT NOT NULL,
  question TEXT NOT NULL, background TEXT NOT NULL, options TEXT NOT NULL, suggestion TEXT NOT NULL,
  session TEXT NOT NULL, created_at REAL NOT NULL, created_by TEXT NOT NULL,
  choice TEXT, note TEXT, via TEXT, answered_at REAL, answered_by TEXT, asked TEXT,
  seen_at REAL, seen_by TEXT, done_at REAL, done_by TEXT, result TEXT, withdrawn INTEGER NOT NULL DEFAULT 0,
  asking TEXT NOT NULL DEFAULT '', revised INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, space_id INTEGER NOT NULL, task TEXT NOT NULL,
  text TEXT NOT NULL, by TEXT NOT NULL, at REAL NOT NULL,
  seen_at REAL, seen_by TEXT, done_at REAL, done_by TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS sessions (name TEXT PRIMARY KEY, ref TEXT NOT NULL, state TEXT NOT NULL,
  question TEXT NOT NULL, detail TEXT NOT NULL, cwd TEXT NOT NULL, link TEXT NOT NULL,
  children INTEGER NOT NULL, error TEXT NOT NULL, updated_at REAL, read_at REAL NOT NULL, reporter TEXT NOT NULL,
  progress_at REAL, readable TEXT, answered_question TEXT, answered_at REAL, answered_state TEXT,
  discovered INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS asks (session TEXT PRIMARY KEY, question TEXT NOT NULL, since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS prs (url TEXT PRIMARY KEY, state TEXT NOT NULL, ci TEXT NOT NULL,
  title TEXT NOT NULL, error TEXT NOT NULL, read_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS told (space_id INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, mark TEXT NOT NULL,
  at REAL NOT NULL, PRIMARY KEY (space_id, kind, key, mark));      -- 清单投递过什么
CREATE TABLE IF NOT EXISTS replies (url TEXT NOT NULL, id TEXT NOT NULL, author TEXT NOT NULL, bot INTEGER NOT NULL,
  at REAL NOT NULL, text TEXT NOT NULL, link TEXT NOT NULL, PRIMARY KEY (url, id));      -- 链接上读到过的评论
CREATE TABLE IF NOT EXISTS reply_watch (space_id INTEGER NOT NULL, key TEXT NOT NULL, url TEXT NOT NULL, since REAL NOT NULL,
  PRIMARY KEY (space_id, key, url));      -- 这张卡从什么时候起算这条链接上的回复
CREATE TABLE IF NOT EXISTS leads (id INTEGER PRIMARY KEY, space_id INTEGER NOT NULL, key TEXT NOT NULL, line TEXT NOT NULL,
  records TEXT NOT NULL, basis TEXT NOT NULL, at REAL NOT NULL, UNIQUE (space_id, key, records));      -- 扫描给的线索
CREATE TABLE IF NOT EXISTS scan_usage (day TEXT PRIMARY KEY, calls INTEGER NOT NULL, in_tokens INTEGER NOT NULL,
  out_tokens INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS user_archive (kind TEXT NOT NULL, space_id INTEGER NOT NULL, key TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (kind, space_id, key));      -- 人收起来的空间和任务；只由页面写，不改主控的内容
CREATE TABLE IF NOT EXISTS user_dismissed (session TEXT PRIMARY KEY, mark TEXT NOT NULL, at REAL NOT NULL,
  gone INTEGER NOT NULL);      -- 人删掉的未归类会话记录；gone=0 是撤销过删除，不再自动清
CREATE TABLE IF NOT EXISTS pr_last (url TEXT PRIMARY KEY, state TEXT NOT NULL, ci TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pr_extra (url TEXT PRIMARY KEY, review TEXT NOT NULL, mergeable TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS owners (space_id INTEGER PRIMARY KEY, session TEXT NOT NULL, by TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS waiters (space_id INTEGER NOT NULL, by TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (space_id, by));
CREATE TABLE IF NOT EXISTS session_beats (space_id INTEGER NOT NULL, session TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (space_id, session));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS digests (session TEXT PRIMARY KEY, mark TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '', hint TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', at REAL,
  attempted_at REAL NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS digest_usage (day TEXT PRIMARY KEY, calls INTEGER NOT NULL, in_tokens INTEGER NOT NULL,
  out_tokens INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS hint_seen (session TEXT NOT NULL, mark TEXT NOT NULL, taker TEXT NOT NULL,
  PRIMARY KEY (session, mark, taker));
CREATE TABLE IF NOT EXISTS summary_times (space_id INTEGER PRIMARY KEY, at REAL NOT NULL);     -- 现状那句最后写或确认的时间
CREATE TABLE IF NOT EXISTS changes (seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, by TEXT NOT NULL,
  space_id INTEGER, task TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, field TEXT NOT NULL,
  old TEXT NOT NULL, new TEXT NOT NULL);
"""


def text_of(value, name: str, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"{name} 必须是{'非空' if required else ''}字符串")
    return value


def list_of(value, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{name} 必须是非空字符串组成的数组")
    return value


def is_waiting(state: str, question: str) -> bool:
    """只要有问句就算在等人，不管是不是还在跑。"""
    return state == "waiting" or bool(question)


def open_waits(card) -> list[str]:
    """还没收口的前置任务名。"""
    return [w["title"] for w in card["waits"] if not w["done"]]


def unmet(card) -> list[str]:
    """还没合入的等待链接。"""
    return [p["url"] for p in card["pr_waits"] if not p["met"]]


def waiting_stage(stage: str) -> str:
    """短进度写着在等时返回原文，否则空。"""
    return stage if WAIT_STAGE.match(stage) else ""


def batch(replies: list) -> list:
    """最早的若干条；还有剩的就在最后一条上写 more。"""
    replies = sorted(replies, key=lambda e: e["_at"])
    if len(replies) > REPLY_BATCH:
        replies[REPLY_BATCH - 1]["more"] = len(replies) - REPLY_BATCH
    return replies[:REPLY_BATCH]


def links_in(waits: list, words: str) -> set[str]:
    """等的 PR 链接和文字里写的完整链接。链接到第一个非 ASCII 字符为止，去掉锚点、参数和句末标点。"""
    found = (re.match(r"https://[!-~]+", url) for url in waits + LINK.findall(words))
    return {m[0].split("#")[0].split("?")[0].rstrip("/.,;:!\"'>]") for m in found if m}


def session_mark(fact) -> str:
    return json.dumps([fact["state"], fact["question"]], ensure_ascii=False)


def unarchived(space: dict, ident: int, archived: set) -> dict:
    """页面上看的空间：收起来的任务不出现，只挂在它们上面的会话提醒也不算。"""
    cards = [c for c in space["cards"] if ("task", ident, c["key"]) not in archived]
    shown = {c["key"] for c in cards}
    said = [{**m, "tasks": [x for x in m["tasks"] if x["key"] in shown]} for m in space["session_mismatches"]
            if not m["tasks"] or any(x["key"] in shown for x in m["tasks"])]
    return {**space, "cards": cards, "session_mismatches": said}


def reply_links(card) -> set[str]:
    return links_in(card["waits_for_prs"], card["waiting_on"])


def conditions(card) -> str:
    """卡等的条件（不分先后）：换了条件，解开时要重新说一次。"""
    return json.dumps(sorted(card["waits_for"]) + sorted(card["waits_for_prs"]), ensure_ascii=False)


def ordered(lists: dict) -> dict:
    """清单收尾：超时的跨空间一起排（没写理由的在前，再按等得久），去掉空清单。"""
    lists["overdue"].sort(key=lambda e: (bool(e.get("needed_for")), e.get("_since", 0)))
    for entry in lists["overdue"] + lists.get("replies", []) + lists.get("leads", []) + lists.get("answered", []):
        for private in ("_since", "_at", "_mark"):
            entry.pop(private, None)
    return {kind: entries for kind, entries in lists.items() if entries}


def wait_target(card, t) -> tuple[str, str]:
    """收起行上的（分组名, 链接）：在等哪件任务、哪个 PR、谁。短进度比 waiting_on 短而准，先看它；认不出归“其他”。

    分组名是 PR 号时带上那条链接，好在不同仓库同号时分开；别的情况链接为空。
    """
    titles = open_waits(card)
    if titles:
        return t("core.waitTasks" if len(titles) > 1 else "core.waitTask", title=titles[0], n=len(titles), more=len(titles) - 1), ""
    texts = (card["stage"] if WAIT_STAGE.match(card["stage"]) else "", card["waiting_on"])
    if unmet(card):
        return pr_name(unmet(card)[0]), unmet(card)[0]
    number = re.search(r"#\d+", " ".join(texts))
    if number:
        return number[0], next((u for u in card["pr_refs"] + card["named"] if pr_name(u) == number[0]), "")
    for text in texts:
        for word, name in (("owner", ""), ("上游", "core.upstream"), ("正式版", "core.upstream"), ("检查", "core.checks"), ("CI", "core.checks")):
            if word in text:
                return t(name) if name else word, ""
    return t("core.otherWait"), ""


def user_of(db) -> str:
    """没配置名字时从库里认：页面上作答最多的那个。以前的版本把名字写死，旧库靠这个认出旧答复。"""
    row = db.execute("SELECT answered_by FROM decisions WHERE via='page' AND answered_by<>''"
                     " GROUP BY answered_by ORDER BY COUNT(*) DESC LIMIT 1").fetchone()
    return row[0] if row else ""


def migrate(db) -> None:
    """老库原地升级，只加不删。user_version 记做到了哪一步，每步只做一次。"""
    db.execute("BEGIN IMMEDIATE")
    if db.execute("PRAGMA user_version").fetchone()[0] < 1:
        # 1：负责人从“一个会话一条”改成“一个空间一条”。旧表 claims 原样留着。
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='claims'").fetchone():
            db.execute("INSERT OR REPLACE INTO owners SELECT space_id,session,by,at FROM claims ORDER BY at,rowid")
        db.execute("PRAGMA user_version=1")
    if db.execute("PRAGMA user_version").fetchone()[0] < 2:
        # 2：任务可以归组。
        if "group" not in [row[1] for row in db.execute("PRAGMA table_info(tasks)")]:
            db.execute("""ALTER TABLE tasks ADD COLUMN "group" TEXT NOT NULL DEFAULT ''""")
        db.execute("PRAGMA user_version=2")
    if db.execute("PRAGMA user_version").fetchone()[0] < 3:
        # 3：任务行右侧的短进度。
        if "stage" not in [row[1] for row in db.execute("PRAGMA table_info(tasks)")]:
            db.execute("ALTER TABLE tasks ADD COLUMN stage TEXT NOT NULL DEFAULT ''")
        db.execute("PRAGMA user_version=3")
    if db.execute("PRAGMA user_version").fetchone()[0] < 4:
        # 4：等哪些任务。
        if "waits_for" not in [row[1] for row in db.execute("PRAGMA table_info(tasks)")]:
            db.execute("ALTER TABLE tasks ADD COLUMN waits_for TEXT NOT NULL DEFAULT '[]'")
        db.execute("PRAGMA user_version=4")
    if db.execute("PRAGMA user_version").fetchone()[0] < 5:
        # 5：等哪些 PR、为什么离不开它。只加两列，旧版照常能开。
        have = [row[1] for row in db.execute("PRAGMA table_info(tasks)")]
        for column, kind in (("waits_for_prs", "TEXT NOT NULL DEFAULT '[]'"), ("needed_for", "TEXT NOT NULL DEFAULT ''")):
            if column not in have:
                db.execute(f"ALTER TABLE tasks ADD COLUMN {column} {kind}")
        db.execute("PRAGMA user_version=5")
    if db.execute("PRAGMA user_version").fetchone()[0] < 6:
        # 6：什么时候开始等、什么时候确认过仍要等。升级前就有的等待记 0（不知道多久了），第一次清单就列出来。
        have = [row[1] for row in db.execute("PRAGMA table_info(tasks)")]
        for column in ("wait_since", "checked_at"):
            if column not in have:
                db.execute(f"ALTER TABLE tasks ADD COLUMN {column} REAL NOT NULL DEFAULT 0")
        db.execute("PRAGMA user_version=6")
    db.execute("COMMIT")


def norm_dir(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").lower()


class Store:
    def __init__(self, path, now=time.time, user=None, lang=None, link_schemes=()):
        """user 是拍板人写答复和留言用的名字；不给就从库里认，认不出用 "user"。

        link_schemes：会话链接除 http、https 外另放行的协议，默认一个没有。
        """
        self.link_schemes = tuple(link_scheme(s) for s in link_schemes)
        self.path, self.now = Path(path), now
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            migrate(db)
            named, found = (user or "").strip(), user_of(db)
        finally:
            db.close()
        self.lang = lang or texts.DEFAULT_LANG
        self.t = functools.partial(texts.t, _lang=self.lang)
        self.user = named or found or DEFAULT_USER
        self.user_source = "配置" if named else "从库里认出" if found else "默认"
        # 文字里点到他：球在他手里。默认名是个普通英文词，不拿它匹配
        name = "" if self.user == DEFAULT_USER else re.escape(self.user)
        # “owner”是别处仓库的主人，不算。现状和标题里多是“你定了……”这类过去的事，只认请求的说法
        self.his_turn = re.compile("|".join(filter(None, (name, "你", "您", "拍板"))), re.I)
        self.his_asked = re.compile(rf"(等|请|问|要|需)\s*({'|'.join(filter(None, ('你', '您', name)))})", re.I)

    @contextmanager
    def _db(self, write: bool = True):
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def _log(self, db, by, space_id, task, kind, ref, field, old="", new=""):
        db.execute("INSERT INTO changes(at,by,space_id,task,kind,ref,field,old,new) VALUES(?,?,?,?,?,?,?,?,?)",
                   (self.now(), by, space_id, task or "", kind, ref, field,
                    "" if old is None else str(old), "" if new is None else str(new)))

    def _space(self, db, name):
        row = db.execute("SELECT * FROM spaces WHERE name=?", (name,)).fetchone()
        if not row:
            names = "、".join(r["name"] for r in db.execute("SELECT name FROM spaces ORDER BY name"))
            raise LookupError(f"没有空间“{name}”；现有：{names or '一个也没有'}。新建用 update 并带简介 intro")
        return row

    def _task(self, db, space_id, key):
        row = db.execute("SELECT * FROM tasks WHERE space_id=? AND key=?", (space_id, key)).fetchone()
        if not row:
            raise LookupError(f"这个空间里没有任务“{key}”")
        return row

    # ---- 写 ----

    def update(self, by, space, intro=None, summary=None, project_dir=None, links=None,
               new_name=None, tasks=None, messages=None):
        """建或改空间、任务。只改传进来的字段；整个请求要么全成要么全不成。"""
        by = text_of(by, "by", True)
        space = text_of(space, "space", True).strip()
        given = {k: v for k, v in (("intro", intro), ("summary", summary), ("project_dir", project_dir),
                                    ("links", links)) if v is not None}
        if "intro" in given and not 0 < len(text_of(intro, "intro", True).strip()) <= INTRO_MAX:
            raise ValueError(f"简介必填且不超过 {INTRO_MAX} 字")
        for name in ("summary", "project_dir"):
            if name in given:
                text_of(given[name], name)
        if "links" in given:
            given["links"] = json.dumps(list_of(links, "links"), ensure_ascii=False)
        if tasks is not None and (not isinstance(tasks, list) or any(not isinstance(t, dict) for t in tasks)):
            raise ValueError("tasks 必须是对象数组")
        if messages is not None and (not isinstance(messages, list) or any(not isinstance(m, dict) for m in messages)):
            raise ValueError("messages 必须是对象数组")
        now = self.now()
        with self._db() as db:
            mark = self._cursor(db)
            row = db.execute("SELECT * FROM spaces WHERE name=?", (space,)).fetchone()
            if not row:
                if "intro" not in given:
                    raise ValueError(f"没有空间“{space}”；新建空间必须带简介 intro（{INTRO_MAX} 字以内）")
                space_id = db.execute("INSERT INTO spaces(name,intro,updated_at,updated_by) VALUES(?,?,?,?)",
                                      (space, intro, now, by)).lastrowid
                self._log(db, by, space_id, "", "space", space, "created", "", space)
                row = db.execute("SELECT * FROM spaces WHERE id=?", (space_id,)).fetchone()
            space_id = row["id"]
            if new_name is not None:
                given["name"] = text_of(new_name, "new_name", True).strip()
                if db.execute("SELECT 1 FROM spaces WHERE name=? AND id<>?", (given["name"], space_id)).fetchone():
                    raise ValueError("这个空间名已经有了")
            for field, value in given.items():
                if row[field] != value:
                    db.execute(f"UPDATE spaces SET {field}=? WHERE id=?", (value, space_id))
                    self._log(db, by, space_id, "", "space", space, field, row[field], value)
            if given:
                db.execute("UPDATE spaces SET updated_at=?,updated_by=? WHERE id=?", (now, by, space_id))
            if summary is not None:      # 文字一样也算确认过；不进变化记录，所以不亮“有更新”
                db.execute("INSERT OR REPLACE INTO summary_times VALUES(?,?)", (space_id, now))
            written = [self._write_task(db, by, space_id, item) for item in tasks or []]
            self._check_waits(db, space_id, [key for key, item in zip(written, tasks or [])
                                             if "waits_for" in item or "add_waits_for" in item])
            noted = [self._add_message(db, by, space_id, m.get("task"), m.get("text")) for m in messages or []]
            stored = db.execute("SELECT * FROM spaces WHERE id=?", (space_id,)).fetchone()
            said = self._summary_at(db, stored)
            result = {"space": {**self._space_fields(stored), "summary_at": said},
                      "tasks": [self._task_fields(self._task(db, space_id, key)) for key in written],
                      "messages": [self._message(db, ident) for ident in noted],
                      "wrote": self._wrote(db, mark)}
            if written and summary is None and said is not None:
                changed = db.execute("SELECT MAX(at) FROM changes WHERE space_id=? AND kind='task'", (space_id,)).fetchone()[0]
                if changed is not None and changed - said >= SUMMARY_BEHIND:
                    result["reminder"] = self.t("core.summaryBehind", n=int((now - said) // 3600))
            return result

    def _write_task(self, db, by, space_id, item):
        unknown = set(item) - {"key", "recheck", *TASK_TEXT, *TASK_LISTS, *LIST_OPS}
        if unknown:
            raise ValueError(f"任务里有不认识的字段：{', '.join(sorted(unknown))}")
        key = text_of(item.get("key"), "key", True).strip()
        recheck = item.get("recheck", False)
        if not isinstance(recheck, bool):
            raise ValueError("recheck 要是 true 或 false")
        if recheck and not set(item) - {"key", "recheck"}:      # 只是确认仍要等：不算改内容
            self._recheck(db, space_id, key)
            return key
        fields = {k: text_of(item[k], k, k in ("title", "state")) for k in TASK_TEXT if k in item}
        if "group" in fields:
            fields["group"] = fields["group"].strip()
        if "stage" in fields:
            fields["stage"] = fields["stage"].strip()
            if len(fields["stage"]) > STAGE_MAX:
                raise ValueError(f"stage（短进度）最多 {STAGE_MAX} 个字，现在 {len(fields['stage'])} 个字")
        if "state" in fields and fields["state"] not in TASK_STATES:
            raise ValueError(f"state 只能是 {'/'.join(TASK_STATES)}")
        for name in TASK_LISTS:
            if name in item:
                fields[name] = json.dumps(list_of(item[name], name), ensure_ascii=False)
        now = self.now()
        old = db.execute("SELECT * FROM tasks WHERE space_id=? AND key=?", (space_id, key)).fetchone()
        created = not old
        if created:
            if "title" not in fields:
                raise ValueError(f"没有任务“{key}”；新建要带 title（先看现状速览，免得重复建卡）")
            db.execute("INSERT INTO tasks(space_id,key,title,updated_at,updated_by) VALUES(?,?,?,?,?)",
                       (space_id, key, fields["title"], now, by))
            self._log(db, by, space_id, key, "task", key, "created", "", fields["title"])
            old = self._task(db, space_id, key)
        for name in TASK_LISTS:       # 在写事务里基于当前值加减，两个人同时各加一项都不丢
            add = list_of(item.get(f"add_{name}"), f"add_{name}")
            remove = list_of(item.get(f"remove_{name}"), f"remove_{name}")
            if add or remove:
                values = json.loads(fields.get(name, old[name]))
                values += [v for v in dict.fromkeys(add) if v not in values]
                fields[name] = json.dumps([v for v in values if v not in remove], ensure_ascii=False)
        for name in ("waits_for", "waits_for_prs"):
            if name in fields:
                fields[name] = json.dumps(list(dict.fromkeys(json.loads(fields[name]))), ensure_ascii=False)
        for url in json.loads(fields.get("waits_for_prs", "[]")):
            if not LINK.fullmatch(url):       # 写个“#12”进来永远等不到，当场说
                raise ValueError(f"waits_for_prs 要填 PR 的完整链接（https://…，适配层只读 https），不认识“{url}”")
        for name in ("prs", "waits_for_prs"):     # 新绑、新等的链接若只剩过期的旧读数，扔掉它，让上报方马上重读
            for url in set(json.loads(fields.get(name, "[]"))) - set(json.loads(old[name])):
                db.execute("DELETE FROM prs WHERE url=? AND read_at<?", (url, now - PR_TTL))
        if (any(n in fields and sorted(json.loads(fields[n])) != sorted(json.loads(old[n])) for n in ("waits_for", "waits_for_prs"))
                or ("waiting_on" in fields and fields["waiting_on"] != old["waiting_on"])
                or ("stage" in fields and waiting_stage(fields["stage"]) != waiting_stage(old["stage"]))):
            db.execute("UPDATE tasks SET wait_since=? WHERE space_id=? AND key=?", (now, space_id, key))      # 等的换了，重新计时
        if recheck:
            db.execute("UPDATE tasks SET checked_at=? WHERE space_id=? AND key=?", (now, space_id, key))
        changed = False
        # 已收口的 key 又被拿来写内容，多半是撞名：没同时写 state 就拒绝。补链接、改分组这类整理照旧
        if old["state"] == "done" and "state" not in fields and any(
                k in fields and fields[k] != old[k] for k in CONTENT_FIELDS):
            raise ValueError(f"这个 key（{key}）是已收口的任务，要重新打开就写 state=active，否则换个 key")
        for field, value in fields.items():
            if old[field] == value:
                continue
            changed = True
            db.execute(f'UPDATE tasks SET "{field}"=? WHERE space_id=? AND key=?', (value, space_id, key))
            self._log(db, by, space_id, key, "task", key, field, old[field], value)
            if field == "state":
                db.execute("UPDATE tasks SET closed_at=? WHERE space_id=? AND key=?",
                           (now if value == "done" else None, space_id, key))
        if not changed and not created:
            if recheck:       # 值都没变：只是确认，页面和变化记录不动
                return key
            self._log(db, by, space_id, key, "confirm", key, "unchanged")
        db.execute("UPDATE tasks SET updated_at=?,updated_by=? WHERE space_id=? AND key=?", (now, by, space_id, key))
        self._watch_replies(db, space_id, key, old, now)
        return key

    def _watch_replies(self, db, space_id, key, old, now):
        """链接什么时候加到卡上，就从什么时候起算它的回复；拿掉或收口就忘掉；改措辞不动。"""
        new = db.execute("SELECT * FROM tasks WHERE space_id=? AND key=?", (space_id, key)).fetchone()
        was, has = (set() if row["state"] == "done" else links_in(json.loads(row["waits_for_prs"]), row["waiting_on"])
                    for row in (old, new))
        for url in was - has:
            db.execute("DELETE FROM reply_watch WHERE space_id=? AND key=? AND url=?", (space_id, key, url))
        for url in has - was:
            db.execute("INSERT OR REPLACE INTO reply_watch VALUES(?,?,?,?)", (space_id, key, url, int(now)))
        for url in has & was:       # 记起点之前就在卡上的链接：保住改动前的开始时间
            if old["wait_since"]:
                db.execute("INSERT OR IGNORE INTO reply_watch VALUES(?,?,?,?)", (space_id, key, url, int(old["wait_since"])))

    def _recheck(self, db, space_id, key):
        if self._task(db, space_id, key)["state"] == "done":
            raise ValueError(f"{key} 已经收口了，不用确认")
        db.execute("UPDATE tasks SET checked_at=? WHERE space_id=? AND key=?", (self.now(), space_id, key))

    def recheck(self, by, space=None, keys=None, overdue=False):
        """看过了、仍要等：6 小时内不再列出来。不改内容，不进变化记录，页面不动。

        overdue=True 时确认当前超时清单里的全部（给了 space 就只管那一个）。
        """
        text_of(by, "by", True)
        if not isinstance(overdue, bool):
            raise ValueError("overdue 要是 true 或 false")
        if overdue and keys:
            raise ValueError("keys 和 overdue 只能给一个：overdue 是确认超时清单里的全部")
        with self._db() as db:
            if overdue:
                spaces = self._board(db)[0]
                only = self._space(db, space)["id"] if space else None
                found = [(ident, entry["key"]) for ident, value in spaces.items() if only is None or ident == only
                         for entry in self._review(db, ident, value)["overdue"]]
            else:
                if not space or not keys:
                    raise ValueError("要给 space 和 keys，或者 overdue=true")
                ident = self._space(db, space)["id"]
                found = [(ident, key) for key in list_of(keys, "keys")]
            done = []
            for ident, key in found:
                self._recheck(db, ident, key)
                row = db.execute("SELECT s.name AS space,t.key,t.title FROM tasks t JOIN spaces s ON s.id=t.space_id"
                                 " WHERE t.space_id=? AND t.key=?", (ident, key)).fetchone()
                done.append(dict(row))
            return {"rechecked": done}

    # ---- 外部回复 ----

    def _watching(self, db):
        """还在等的任务各自在等、或在 waiting_on 里写了完整链接的：{链接: [(空间, 任务)]}。

        只看没收口、没搁置、没解开。会话在问话、有题要拍板都照读：对方的回话可能正是解开的关键。
        """
        found = {}
        for ident, space in self._board(db)[0].items():
            for card in space["cards"]:
                if card["state"] not in ("done", "paused") and not card["cleared"]:
                    for url in reply_links(card):
                        found.setdefault(url, []).append((ident, card["key"]))
        return found

    def reply_links(self):
        with self._db(False) as db:
            return {"links": sorted(self._watching(db))}

    def report_replies(self, by, links):
        """读成功的链接和它上面的评论；读失败的不用报，什么都不会变。"""
        text_of(by, "by", True)
        if not isinstance(links, list) or any(not isinstance(x, dict) or not isinstance(x.get("comments"), list) for x in links):
            raise ValueError("links 要是 [{url, comments: [...]}]")
        with self._db() as db:
            watching, now, added = self._watching(db), self.now(), 0
            for item in links:
                url = text_of(item.get("url"), "url", True)
                # 没在卡着、但起点还在的也收：两轮之间先评论再合入，最后几句不能丢
                if url not in watching and not db.execute("SELECT 1 FROM reply_watch WHERE url=?", (url,)).fetchone():
                    continue
                for one in item["comments"]:
                    if not isinstance(one, dict) or not isinstance(one.get("at"), (int, float)):
                        raise ValueError("comments 里每条要有 id、author、at（秒）、text、link")
                    words = text_of(one.get("text"), "text")
                    added += db.execute("INSERT OR IGNORE INTO replies VALUES(?,?,?,?,?,?,?)", (
                        url, text_of(one.get("id"), "id", True), text_of(one.get("author"), "author", True), bool(one.get("bot")),
                        one["at"], words if len(words) <= REPLY_MAX else words[:REPLY_MAX] + "…",
                        text_of(one.get("link"), "link"))).rowcount
                for ident, key in watching.get(url, []):
                    # 写任务时记过起点的不动。没记过的是升级前就在等的：用记下的开始时间，连那也没有就从这次读算起
                    since = db.execute("SELECT wait_since FROM tasks WHERE space_id=? AND key=?", (ident, key)).fetchone()[0]
                    db.execute("INSERT OR IGNORE INTO reply_watch VALUES(?,?,?,?)", (ident, key, url, int(since or now)))
            return {"added": added}

    # ---- 重看清单 ----

    def _blocked(self, card) -> bool:
        """卡着、而且该派活的一方重看：没收口、没搁置、没解开，在等某样东西，且不是在等拍板人。"""
        if card["state"] in ("done", "paused") or card["cleared"]:
            return False
        if any(d["status"] == "open" for d in card["decisions"]) or self._his_turn(card) or any(f["waiting"] for f in card["facts"]):
            return False      # 在等拍板人，或会话停下来问着话（那个另有提醒）
        return bool(open_waits(card) or unmet(card) or card["waiting_on"].strip() or WAIT_STAGE.match(card["stage"]))

    def _review(self, db, space_id, space):
        """一个空间当前的四张清单（不动任何记录）。cleared 和 dead 只列还没告诉过负责人的。"""
        now, name = self.now(), space["name"]
        told = {(r["kind"], r["key"], r["mark"]) for r in db.execute("SELECT kind,key,mark FROM told WHERE space_id=?", (space_id,))}
        out = {"leads": [], "answered": [], "replies": [], "overdue": [], "paused": [], "cleared": [], "dead": []}
        for card in space["cards"]:
            if card["state"] == "done":
                continue
            base = {"space": name, "key": card["key"], "title": card["title"]}
            if self._blocked(card):
                for row in db.execute("SELECT * FROM leads WHERE space_id=? AND key=? ORDER BY id", (space_id, card["key"])):
                    if ("lead", card["key"], str(row["id"])) not in told:
                        out["leads"].append({**base, "lead": row["line"], "based_on": json.loads(row["basis"]), "_mark": str(row["id"])})
            answered = self._answered(db, space_id, card, now)
            if answered:
                out["answered"].append({**base, "waiting_on": clip(card["waiting_on"], 120), "author": answered["author"],
                                        "at": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(answered["at"])),
                                        "link": answered["link"], "_mark": f"{answered['link']} {answered['id']}"})
            listed_here = set()
            for url in sorted(reply_links(card)) if card["state"] != "paused" else ():
                for row in db.execute("SELECT r.* FROM replies r JOIN reply_watch w ON w.url=r.url AND r.at>=w.since"
                                      " WHERE w.space_id=? AND w.key=? AND w.url=?", (space_id, card["key"], url)):
                    seen = f"{row['link']} {row['id']}"
                    if ("reply", card["key"], seen) not in told and seen not in listed_here:
                        listed_here.add(seen)
                        out["replies"].append({**base, "author": row["author"], **({"bot": True} if row["bot"] else {}),
                                               "at": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(row["at"])),
                                               "link": row["link"], "outside_text": row["text"], "_at": row["at"], "_mark": seen})
            mark = conditions(card)
            if card["state"] == "paused":
                out["paused"].append({**base, "cleared": card["cleared"]})
            if card["cleared"] and ("cleared", card["key"], mark) not in told:
                out["cleared"].append({**base, "state": card["state"]})
            for link in card["pr_waits"]:
                if link["state"] == "closed" and ("dead", card["key"], link["url"]) not in told:
                    out["dead"].append({**base, "link": link["url"]})
            since = max(card["wait_since"], card["checked_at"])
            if self._blocked(card) and (not since or now - since >= OVERDUE_AFTER):
                waiting = [f"「{title}」" for title in open_waits(card)] + [pr_name(u) for u in unmet(card)]
                words = card["waiting_on"].strip() or waiting_stage(card["stage"])
                out["overdue"].append({**base, "waiting": "、".join(waiting + ([clip(words, 60)] if words else [])),
                                       **({"needed_for": card["needed_for"]} if card["needed_for"] else {}),
                                       **({"hours": int((now - since) / 3600)} if since else {}), "_since": since})
        return out

    def _answered(self, db, space_id, card, now):
        """waiting_on 里的链接上有人（非机器人）回了话，过了一阵这句还没改、也没确认过：返回最新那条回复。"""
        urls = links_in([], card["waiting_on"])
        if card["state"] == "paused" or not urls:
            return None
        written = db.execute("SELECT MAX(at) FROM changes WHERE space_id=? AND task=? AND kind='task' AND field='waiting_on'",
                             (space_id, card["key"])).fetchone()[0]
        return db.execute(
            f"SELECT r.* FROM replies r JOIN reply_watch w ON w.url=r.url AND r.at>=w.since WHERE w.space_id=? AND w.key=?"
            f" AND w.url IN ({','.join('?' * len(urls))}) AND r.bot=0 AND r.at>? AND r.at<=? ORDER BY r.at DESC LIMIT 1",
            (space_id, card["key"], *urls, max(written or 0, card["checked_at"]), now - ANSWERED_AFTER)).fetchone()

    def _deliver(self, db, spaces, scope, session):
        """投递给负责空间的会话（没人认领时是任何 agent）：解开和关掉的立刻给一次，超时的最多 6 小时一批，搁置的一天一批。"""
        now, out = self.now(), {"leads": [], "answered": [], "replies": [], "overdue": [], "paused": [], "cleared": [], "dead": []}

        def told(space_id, kind, key="", mark=""):
            db.execute("INSERT OR REPLACE INTO told VALUES(?,?,?,?,?)", (space_id, kind, key, mark, now))

        for ident, space in spaces.items():
            if scope is not None and ident not in scope:
                continue
            owner = self._owner(db, ident)
            if owner and session != owner:
                continue
            cards = {c["key"]: c for c in space["cards"]}
            # 不再解开、链接不再是关着的：忘掉告诉过，下次再到时重新说
            # shortcut: 两次取件之间又开又合看不出来；要紧的话改成记状态变化的时刻
            for row in db.execute("SELECT kind,key,mark FROM told WHERE space_id=? AND kind IN ('cleared','dead')", (ident,)).fetchall():
                card = cards.get(row["key"])
                still = card and (card["cleared"] if row["kind"] == "cleared" else
                                  any(p["url"] == row["mark"] and p["state"] == "closed" for p in card["pr_waits"]))
                if not still:
                    db.execute("DELETE FROM told WHERE space_id=? AND kind=? AND key=? AND mark=?", (ident, row["kind"], row["key"], row["mark"]))
            lists = self._review(db, ident, space)
            out["replies"] += [{**entry, "_space": ident} for entry in lists["replies"]]
            for entry in lists["leads"]:
                told(ident, "lead", entry["key"], entry["_mark"])
                out["leads"].append(entry)
            for entry in lists["answered"]:      # 新回复马上提；一直没改的话和超时清单一样隔一阵再提
                last = db.execute("SELECT at FROM told WHERE space_id=? AND kind='answered' AND key=? AND mark=?",
                                  (ident, entry["key"], entry["_mark"])).fetchone()
                if not last or now - last["at"] >= OVERDUE_AFTER:
                    told(ident, "answered", entry["key"], entry["_mark"])
                    out["answered"].append(entry)
            for entry in lists["cleared"]:
                told(ident, "cleared", entry["key"], conditions(cards[entry["key"]]))
                out["cleared"].append(entry)
            for entry in lists["dead"]:
                told(ident, "dead", entry["key"], entry["link"])
                out["dead"].append(entry)
            for kind, every in (("overdue", OVERDUE_AFTER), ("paused", PAUSED_EVERY)):
                last = db.execute("SELECT at FROM told WHERE space_id=? AND kind=? AND key=''", (ident, kind)).fetchone()
                if lists[kind] and (not last or now - last["at"] >= every):
                    told(ident, kind)
                    out[kind] += lists[kind]
        out["replies"] = batch(out["replies"])
        for entry in out["replies"]:       # 只记这次真给出去的
            told(entry.pop("_space"), "reply", entry["key"], entry["_mark"])
        return ordered(out)

    def _check_waits(self, db, space_id, keys):
        """整批写完再查：只能等本空间别的任务，不许成环。同一请求里先用后建是合法的。"""
        if not keys:
            return
        graph = {r["key"]: json.loads(r["waits_for"])
                 for r in db.execute("SELECT key,waits_for FROM tasks WHERE space_id=?", (space_id,))}
        for key in keys:
            for ref in graph[key]:
                if ref == key:
                    raise ValueError(f"{key} 不能等自己")
                if ref not in graph:
                    raise ValueError(f"这个空间里没有任务“{ref}”：waits_for 只填本空间的任务 key；"
                                     "别的空间或外部的事写在 waiting_on")
            stack, seen = [[key, ref] for ref in graph[key]], set()
            while stack:
                path = stack.pop()
                if path[-1] == key:
                    raise ValueError(f"互相等上了（{' → '.join(path)}）：去掉其中一条")
                if path[-1] not in seen:
                    seen.add(path[-1])
                    stack += [path + [ref] for ref in graph.get(path[-1], [])]

    def ask(self, by, space, question, task=None, background=None, options=None, suggestion=None, session=None):
        by, question = text_of(by, "by", True), text_of(question, "question", True)
        task = text_of(task, "task")
        options = json.dumps(list_of(options, "options"), ensure_ascii=False)
        with self._db() as db:
            mark = self._cursor(db)
            space_id = self._space(db, space)["id"]
            if task:
                self._task(db, space_id, task)
            session = text_of(session, "session").strip()
            asking = self._last_read(db, session)[1]    # 这件事只盖住会话此刻这一句
            ident = db.execute(
                "INSERT INTO decisions(space_id,task,question,background,options,suggestion,session,created_at,created_by,"
                "asking) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (space_id, task, question, text_of(background, "background"), options,
                 text_of(suggestion, "suggestion"), session, self.now(), by, asking)).lastrowid
            self._log(db, by, space_id, task, "decision", f"d{ident}", "asked", "", question)
            db.execute("DELETE FROM user_archive WHERE space_id=? AND (kind='space' OR key=?)", (space_id, task))      # 待定不能藏着
            return {**self._decision(db, ident), "wrote": self._wrote(db, mark)}

    def answer(self, by, id, choice=None, note=None, via="page", result=None, session=None):
        """记下原话。via=chat 表示“已在聊天里答复”：agent 来记时要带原话，带 result 即一并关掉。

        没处理完可以再交：换了选项就以这次为准；没换选项，note 是补的一句，接在原话后面。
        旧原话进变化记录，状态回到“已保存”让 agent 重新收到。
        """
        by = text_of(by, "by", True)
        choice, note, result = text_of(choice, "choice"), text_of(note, "note"), text_of(result, "result")
        if via not in ("page", "chat"):
            raise ValueError("via 只能是 page 或 chat")
        if not (choice.strip() or note.strip()) and not (via == "chat" and by == self.user):
            raise ValueError(self.t("err.needWords"))
        number = self._number(id, "d")
        session = text_of(session, "session").strip()
        now = self.now()
        with self._db() as db:
            mark = self._cursor(db)
            row = db.execute("SELECT * FROM decisions WHERE id=?", (number,)).fetchone()
            if not row:
                raise LookupError(self.t("err.noDecision", id=id))
            if row["done_at"] is not None:
                raise ValueError(self.t("err.withdrawn" if row["withdrawn"] else "err.handled", id=id, result=row["result"]))
            again = row["answered_at"] is not None
            old = (row["choice"] or "", row["note"] or "")
            if again and not (choice.strip() and choice != old[0]):
                choice = old[0]
                if not note.strip() or note == old[1] or old[1].endswith("\n" + note):
                    note = old[1]
                elif old[1]:
                    note = f"{old[1]}\n{note}"
            if not again or (choice, note) != old:       # 连点两下不算新答复，不重新叫人
                asked = json.loads(row["asked"] or "{}")
                state, question = self._last_read(db, row["session"])
                # 会话已经换了问句，这次答复就盖不住它
                if is_waiting(state, question) and question == row["asking"]:
                    asked[row["session"]] = question
                    db.execute("UPDATE sessions SET answered_question=?,answered_at=?,answered_state=? WHERE name=?",
                               (question, now, state, row["session"]))
                # agent 补上按钮答复的原话，是补记不是改口
                revised = row["revised"] + int(again and (any(old) or by == self.user))
                who = by if by == self.user or not again else row["answered_by"]
                db.execute("UPDATE decisions SET choice=?,note=?,via=?,answered_at=?,answered_by=?,asked=?,revised=?,"
                           "seen_at=NULL,seen_by=NULL WHERE id=?",
                           (choice, note, via, now, who, json.dumps(asked, ensure_ascii=False), revised, number))
                self._log(db, by, row["space_id"], row["task"], "decision", id, "reanswered" if again else "answered",
                          " ".join(part for part in old if part),
                          " ".join(part for part in (choice, note) if part) or "已在聊天里答复")
                if via == "chat" and by != self.user:
                    self._see(db, by, session, "decisions", row)
            if via == "chat" and by != self.user and result:
                self._close(db, by, "decisions", number, result)
            return {**self._decision(db, number), "wrote": self._wrote(db, mark)}

    def message(self, by, space, text, task=None):
        with self._db() as db:
            try:
                space_id = self._space(db, space)["id"]
            except LookupError:     # 只有页面走这个接口，空间被改名时他看到的是页面用语
                raise LookupError(self.t("ui.noSuchSpace")) from None
            ident = self._add_message(db, text_of(by, "by", True), space_id, task, text)
            return self._message(db, ident)

    def _add_message(self, db, by, space_id, task, text):
        task, text = text_of(task, "task"), text_of(text, "text", True)
        if task:
            self._task(db, space_id, task)
        ident = db.execute("INSERT INTO messages(space_id,task,text,by,at) VALUES(?,?,?,?,?)",
                           (space_id, task, text, by, self.now())).lastrowid
        self._log(db, by, space_id, task, "message", f"m{ident}", "written", "", text)
        return ident

    def _owned(self, db, session) -> list[int]:
        return [r["space_id"] for r in db.execute("SELECT space_id FROM owners WHERE session=? ORDER BY space_id",
                                                  (session,))]

    def _own_spaces(self, db, session) -> list[int]:
        """“我负责的全部”：没给登记名或一个也没认领，说清楚，免得空等。"""
        if not session:
            raise ValueError("要给 space，或给 session 表示自己负责的全部空间")
        found = self._owned(db, session)
        if not found:
            raise ValueError(f"“{session}”还没认领任何空间；先认领，或指定 space")
        return found

    def _owner(self, db, space_id) -> str:
        """空间负责人：最近一个认领它的会话。没人认领为空。

        它自己的等待命令心跳还新鲜就算在岗（一轮结束、后台留着等，是常态）；
        否则会话已结束或失败的为空，没有会话事实的仍算在。
        """
        name = self._claimer(db, space_id)
        if name and db.execute("SELECT 1 FROM session_beats WHERE space_id=? AND session=? AND at>=?",
                               (space_id, name, self.now() - WAITER_TTL)).fetchone():
            return name
        # 看最后一次读得到的状态：结束的会话不再上报，事实过期不等于它又活了
        return "" if name and self._last_read(db, name)[0] in ("done", "failed") else name

    def _claimer(self, db, space_id) -> str:
        row = db.execute("SELECT session FROM owners WHERE space_id=?", (space_id,)).fetchone()
        return row["session"] if row else ""

    def _reach(self, db, space_id, anyone) -> str:
        """现在留言送不送得到。waiting 有人在等；away 负责人在、没在等；gone 认领的会话结束了；none 没人认领。"""
        name = self._claimer(db, space_id)
        if not name:
            return "waiting" if anyone else "none"
        if db.execute("SELECT 1 FROM session_beats WHERE space_id=? AND session=? AND at>=?",
                      (space_id, name, self.now() - WAITER_TTL)).fetchone():
            return "waiting"
        return "away" if self._owner(db, space_id) else "gone"

    def _see(self, db, by, session, table, row) -> bool:
        """只有负责人（没人认领时是任何 agent）取走才记“已看到”。返回这次算不算数。"""
        owner = self._owner(db, row["space_id"])
        if by == self.user or (owner and session != owner):
            return False
        changed = db.execute(f"UPDATE {table} SET seen_at=?,seen_by=? WHERE id=? AND seen_at IS NULL",
                             (self.now(), session or by, row["id"])).rowcount
        if changed:
            self._log(db, by, row["space_id"], row["task"], table[:-1], f"{table[0]}{row['id']}", "seen")
        return True

    def inbox(self, by, space=None, new_only=False, session=None, mine=False, hints=False, review=False):
        """还没处理完的答复和留言。new_only 只给没人看过的。read_only 列出这次只读不记的空间和它的负责人。

        mine 且不给 space：只看 session 负责的空间。hints：另给这些空间里还没给过这个取件方的线索。
        review：另投递重看清单（见 _deliver）。
        """
        by = text_of(by, "by", True)
        session = text_of(session, "session").strip()
        with self._db() as db:
            scope = [self._space(db, space)["id"]] if space else self._own_spaces(db, session) if mine else None
            where = "done_at IS NULL" + (" AND seen_at IS NULL" if new_only else "")
            picked, others = {}, set()
            for table, extra, args in (("decisions", "answered_at IS NOT NULL", ()), ("messages", "by=?", (self.user,))):
                rows = [r for r in db.execute(f"SELECT * FROM {table} WHERE {extra} AND {where} ORDER BY id", args)
                        if scope is None or r["space_id"] in scope]
                for row in rows:
                    if not self._see(db, by, session, table, row) and by != self.user:
                        others.add(row["space_id"])
                view = self._decision if table == "decisions" else self._message
                picked[table] = [view(db, row["id"]) for row in rows]
            picked["read_only"] = {db.execute("SELECT name FROM spaces WHERE id=?", (i,)).fetchone()[0]:
                                   self._owner(db, i) for i in others}
            if hints:
                picked["hints"] = []
                for hint in self._hints(db, *self._board(db), scope):
                    # 同一件事（线索文字没变）挂着期间，每个取件方只给一次
                    key = (hint["session"], hint["hint"], session or by)
                    if not db.execute("SELECT 1 FROM hint_seen WHERE session=? AND mark=? AND taker=?", key).fetchone():
                        db.execute("INSERT INTO hint_seen VALUES(?,?,?)", key)
                        picked["hints"].append(hint)
            if review and by != self.user:
                picked["review"] = self._deliver(db, self._board(db)[0], scope, session)
            return picked

    def done(self, by, id, result, withdraw=False, revised=None):
        by, result = text_of(by, "by", True), text_of(result, "result", True)
        kind = str(id)[:1]
        if kind not in ("d", "m"):
            raise ValueError("id 形如 d3（待定事项）或 m2（留言）")
        table, number = ("decisions" if kind == "d" else "messages"), self._number(id, kind)
        with self._db() as db:
            mark = self._cursor(db)
            row = db.execute(f"SELECT * FROM {table} WHERE id=?", (number,)).fetchone()
            if not row:
                raise LookupError(f"没有 {id}")
            if row["done_at"] is not None:
                raise ValueError(f"{id} 已经处理过了：{row['result']}")
            if kind == "d" and row["revised"] and int(revised or 0) != row["revised"]:
                words = " ".join(part for part in (row["choice"], row["note"]) if part)
                raise ValueError(f"{id} 他改过答复，现在是“{words}”；按这一版处理，并带上 revised={row['revised']}")
            if kind == "m" and row["by"] != self.user:
                raise ValueError("只有他写的留言需要标记处理")
            if kind == "d" and withdraw:
                if row["answered_at"] is not None:
                    raise ValueError(f"{id} 他已经答复了，不能撤回")
                db.execute("UPDATE decisions SET withdrawn=1 WHERE id=?", (number,))
            elif kind == "d" and row["answered_at"] is None:
                raise ValueError(f"{id} 他还没答复；聊天里答过就记原话，问题作废就撤回")
            self._close(db, by, table, number, result)
            view = self._decision if kind == "d" else self._message
            return {**view(db, number), "wrote": self._wrote(db, mark)}

    def _close(self, db, by, table, number, result):
        now = self.now()
        db.execute(f"UPDATE {table} SET done_at=?,done_by=?,result=?,seen_at=COALESCE(seen_at,?),"
                   "seen_by=COALESCE(seen_by,?) WHERE id=?", (now, by, result, now, by, number))
        row = db.execute(f"SELECT space_id,task FROM {table} WHERE id=?", (number,)).fetchone()
        self._log(db, by, row["space_id"], row["task"], table[:-1], f"{table[0]}{number}", "processed", "", result)

    def claim(self, by, session, space):
        """接手一个空间。一个会话可以负责多个；一个空间只有最近认领的那一个。"""
        by, session = text_of(by, "by", True), text_of(session, "session", True).strip()
        with self._db() as db:
            mark = self._cursor(db)
            try:
                space_id = self._space(db, space)["id"]
            except LookupError as exc:
                if db.execute("SELECT 1 FROM spaces WHERE name=?", (session,)).fetchone():
                    raise LookupError(f"没有空间“{space}”。“{session}”才是空间名，两个参数写反了：先空间，后登记名") from None
                raise exc
            db.execute("INSERT OR REPLACE INTO owners VALUES(?,?,?,?)", (space_id, session, by, self.now()))
            self._log(db, by, space_id, "", "claim", session, "space", "", space)
            stored = db.execute("SELECT o.session,s.name AS space,o.by,o.at FROM owners o JOIN spaces s"
                                " ON s.id=o.space_id WHERE o.space_id=?", (space_id,)).fetchone()
            return {**dict(stored), "wrote": self._wrote(db, mark)}

    def release(self, by, session, space):
        """放弃认领。只有现在的负责人放得掉。"""
        by, session = text_of(by, "by", True), text_of(session, "session", True).strip()
        with self._db() as db:
            mark = self._cursor(db)
            space_id = self._space(db, space)["id"]
            current = self._claimer(db, space_id)
            if current != session:
                who = f"现在是 {current}" if current else "现在没人认领"
                raise ValueError(f"“{session}”不是空间“{space}”的负责人（{who}）")
            db.execute("DELETE FROM owners WHERE space_id=?", (space_id,))
            self._log(db, by, space_id, "", "claim", session, "space", space, "")
            return {"session": session, "space": space, "released": True, "wrote": self._wrote(db, mark)}

    def heartbeat(self, by, space=None, session=None):
        """by 是显示“谁在等”；session 才用来认负责人，写入者名字碰巧相同不算。

        不给 space：session 负责的每个空间都记一次。
        """
        by = text_of(by, "by", True)
        session = text_of(session, "session").strip()
        with self._db() as db:
            for space_id in [self._space(db, space)["id"]] if space else self._own_spaces(db, session):
                db.execute("INSERT OR REPLACE INTO waiters VALUES(?,?,?)", (space_id, by, self.now()))
                if session:
                    db.execute("INSERT OR REPLACE INTO session_beats VALUES(?,?,?)", (space_id, session, self.now()))
            return {"ok": True}

    def report_sessions(self, by, sessions):
        """适配层报事实。整行覆盖：读不到就是读不到，旧的问句和现状不留下。"""
        by = text_of(by, "by", True)
        if not isinstance(sessions, list) or any(not isinstance(s, dict) for s in sessions):
            raise ValueError("sessions 必须是对象数组")
        now = self.now()
        with self._db() as db:
            stored = []
            for item in sessions:
                name = text_of(item.get("name"), "name", True)
                state = item.get("state")
                if state not in SESSION_STATES:
                    raise ValueError(f"state 只能是 {'/'.join(SESSION_STATES)}")
                readable = state != "unreadable"
                value = {k: text_of(item.get(k), k) for k in ("ref", "question", "detail", "cwd", "link", "error")}
                if not readable:
                    value["detail"] = value["question"] = ""
                waiting = is_waiting(state, value["question"])
                discovered = int(bool(item.get("discovered")))
                updated = item.get("updated_at") if readable else None
                children = int(item.get("children") or 0) if readable else 0
                old = db.execute("SELECT * FROM sessions WHERE name=?", (name,)).fetchone()
                new_ref = bool(old and value["ref"] and old["ref"] and old["ref"] != value["ref"])
                keep = dict(old) if old else {}
                if new_ref:     # 同名换了一个会话，旧摘要说的不是它
                    db.execute("DELETE FROM digests WHERE session=?", (name,))
                if not value["ref"]:
                    value["ref"] = keep.get("ref", "")     # 绑定关系，不是现状
                if not value["cwd"]:
                    value["cwd"] = keep.get("cwd", "")
                progress, last = keep.get("progress_at"), keep.get("readable")
                answered, answered_at, answered_state = (
                    keep.get("answered_question"), keep.get("answered_at"), keep.get("answered_state"))
                if readable:
                    current = json.dumps([state, value["question"], value["detail"]], ensure_ascii=False)
                    if current != last:
                        progress, last = updated or now, current
                    # 停下来等过人的，问句没了就是走过去了；边干边等的，摘要里一时没提不算。
                    moved_on = value["question"] != answered if waiting else answered_state == "waiting"
                    if answered is not None and (moved_on or new_ref):
                        answered = answered_at = answered_state = None
                    elif answered is not None and state == "waiting":
                        answered_state = state
                if readable:        # 问句第一次读到的时间。换了问句重新记；一次读不到不算换
                    last_ask = db.execute("SELECT question FROM asks WHERE session=?", (name,)).fetchone()
                    if not waiting:
                        db.execute("DELETE FROM asks WHERE session=?", (name,))
                    elif not last_ask or new_ref or last_ask["question"] != value["question"]:
                        db.execute("INSERT OR REPLACE INTO asks VALUES(?,?,?)", (name, value["question"], now))
                if value["question"]:
                    # 提事项时还没读到问句的，认领读到的第一句；asking 一旦非空就不再换
                    for item_ in db.execute("SELECT id,answered_at FROM decisions WHERE session=? AND asking=''"
                                            " AND withdrawn=0", (name,)).fetchall():
                        db.execute("UPDATE decisions SET asking=? WHERE id=?", (value["question"], item_["id"]))
                        # 他答复时这句话已经写下了，只是还没读到：同样算答过
                        if item_["answered_at"] is not None and updated and updated <= item_["answered_at"]:
                            answered, answered_at, answered_state = value["question"], item_["answered_at"], state
                            db.execute("UPDATE decisions SET asked=? WHERE id=?",
                                       (json.dumps({name: value["question"]}, ensure_ascii=False), item_["id"]))
                db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (name, value["ref"], state, value["question"], value["detail"], value["cwd"],
                            value["link"], children, value["error"], updated, now, by, progress, last,
                            answered, answered_at, answered_state, discovered))
                first_sight_ended = not old and discovered and state in ("done", "failed") and not waiting
                if not first_sight_ended and (not old or old["state"] != state or old["question"] != value["question"]):
                    space_id, task = self._home_of(db, name, value["cwd"])
                    self._log(db, by, space_id, task, "session", name, "state", keep.get("state", ""),
                              state + (f"：{value['question']}" if value["question"] else ""))
                stored.append(self._fact(db, name))
            return {"sessions": stored}

    def report_prs(self, by, prs):
        by = text_of(by, "by", True)
        if not isinstance(prs, list) or any(not isinstance(p, dict) for p in prs):
            raise ValueError("prs 必须是对象数组")
        with self._db() as db:
            stored = []
            for item in prs:
                url = text_of(item.get("url"), "url", True)
                value = [text_of(item.get(k), k) for k in ("state", "ci", "title", "error")]
                old = db.execute("SELECT * FROM prs WHERE url=?", (url,)).fetchone()
                db.execute("INSERT OR REPLACE INTO prs VALUES(?,?,?,?,?,?)", (url, *value, self.now()))
                db.execute("INSERT OR REPLACE INTO pr_extra VALUES(?,?,?)",     # 另放一张表：旧代码写 prs 照常
                           (url, text_of(item.get("review"), "review"), text_of(item.get("mergeable"), "mergeable")))
                if value[0] in PR_READ:     # 只和上次读到的比；第一次读到、读不到、读回原样都不算变化
                    last = db.execute("SELECT state,ci FROM pr_last WHERE url=?", (url,)).fetchone()
                    if not last and old and old["state"] in PR_READ:    # 升级前存下的读数
                        last = old
                    if last and (last["state"], last["ci"]) != (value[0], value[1]):
                        for task in db.execute("SELECT * FROM tasks").fetchall():
                            if url in json.loads(task["prs"]) or url in json.loads(task["waits_for_prs"]):
                                self._log(db, by, task["space_id"], task["key"], "pr", url, "state",
                                          f"{last['state']} {last['ci']}", f"{value[0]} {value[1]}")
                    db.execute("INSERT OR REPLACE INTO pr_last VALUES(?,?,?)", (url, value[0], value[1]))
                stored.append(self._pr(db, url))
            return {"prs": stored}

    # ---- 旁路摘要：只是线索，不参与任何判断和排序 ----

    def settings(self, by, digest_enabled=None, digest_interval=None, scan_enabled=None):
        by = text_of(by, "by", True)
        if scan_enabled is not None and not isinstance(scan_enabled, bool):
            raise ValueError("scan_enabled 要是 true 或 false")
        _, low, high = DIGEST_INTERVAL
        if digest_enabled is not None and not isinstance(digest_enabled, bool):
            raise ValueError("digest_enabled 要是 true 或 false")
        if digest_interval is not None and (type(digest_interval) is not int or not low <= digest_interval <= high):
            raise ValueError(f"digest_interval 要是 {low} 到 {high} 之间的整数（秒）")
        with self._db() as db:
            before = self._digest_status(db)
            for field, value in (("enabled", digest_enabled), ("interval", digest_interval)):
                if value is not None and value != before[field]:
                    self._set(db, f"digest_{field}", int(value))
                    self._log(db, by, None, "", "settings", "digest", field, int(before[field]), int(value))
            if scan_enabled is not None and scan_enabled != self._scan_on(db):      # 和摘要的开关互不相干
                self._set(db, "scan_enabled", int(scan_enabled))
                self._log(db, by, None, "", "scan", "scan", "enabled", int(not scan_enabled), int(scan_enabled))      # 单独一类：旧版不会认成摘要开关
                if scan_enabled:        # 从打开这一刻的变化看起，关着那段不补发；在途的那次作废
                    self._scan_skip(db)
                    self._set(db, "scan_sent", "")
            return {"digest": self._digest_status(db), "scan": self._scan_status(db)}

    def digest_plan(self):
        """给摘要方：开关、间隔，和每个会话上次做到哪。"""
        with self._db(False) as db:
            status = self._digest_status(db)
            return {"enabled": status["enabled"], "interval": status["interval"], "now": self.now(),
                    "sessions": {r["session"]: {k: r[k] for k in ("mark", "hint", "attempted_at", "failed")}
                                 for r in db.execute("SELECT * FROM digests")}}

    def report_digest(self, by, available, results=None):
        """摘要方上报。results 每项是一次调用的结果（成功或带 error），或 clear_hint（他回过话了，不算调用）。"""
        text_of(by, "by", True)
        if results is not None and (not isinstance(results, list) or any(not isinstance(r, dict) for r in results)):
            raise ValueError("results 必须是对象数组")
        now = self.now()
        with self._db() as db:
            self._set(db, "digest_available", int(bool(available)))
            self._set(db, "digest_reported_at", now)
            for item in results or []:
                name = text_of(item.get("session"), "session", True)
                if item.get("clear_hint"):
                    db.execute("UPDATE digests SET hint='',kind='' WHERE session=?", (name,))
                    db.execute("DELETE FROM hint_seen WHERE session=?", (name,))
                    continue
                usage = item.get("usage") or {}
                db.execute("INSERT INTO digest_usage VALUES(?,1,?,?) ON CONFLICT(day) DO UPDATE SET calls=calls+1,"
                           "in_tokens=in_tokens+excluded.in_tokens,out_tokens=out_tokens+excluded.out_tokens",
                           (self._today(), int(usage.get("in") or 0), int(usage.get("out") or 0)))
                error = text_of(item.get("error"), "error")
                self._set(db, "digest_error", error)
                db.execute("INSERT OR IGNORE INTO digests(session) VALUES(?)", (name,))
                if error:       # 上一次成功的内容和它看到哪条不动
                    db.execute("UPDATE digests SET attempted_at=?,failed=1 WHERE session=?", (now, name))
                else:
                    value = [text_of(item.get(k), k) for k in ("mark", "summary", "hint", "kind")]
                    if db.execute("SELECT hint FROM digests WHERE session=?", (name,)).fetchone()[0] != value[2]:
                        db.execute("DELETE FROM hint_seen WHERE session=?", (name,))    # 换了一件事或了结了：重新叫
                    db.execute("UPDATE digests SET mark=?,summary=?,hint=?,kind=?,at=?,attempted_at=?,failed=0"
                               " WHERE session=?", (*value, now, now, name))
            return {"digest": self._digest_status(db)}

    # ---- 人在页面上收拾看板：归档、放回、删掉没主的会话记录 ----
    # 单独存，主控写的内容一个字不动。agent 的工具不提供这些；服务端分不清页面和本机别的程序（见 ADR 0010）。

    def _archived(self, db) -> set[tuple]:
        return {(r["kind"], r["space_id"], r["key"]) for r in db.execute("SELECT kind,space_id,key FROM user_archive")}

    def _archived_list(self, db) -> list[dict]:
        return [dict(r) for r in db.execute(
            "SELECT a.kind, s.name AS space, a.key, COALESCE(t.title, s.name) AS title, a.at FROM user_archive a"
            " JOIN spaces s ON s.id=a.space_id LEFT JOIN tasks t ON a.kind='task' AND t.space_id=a.space_id AND t.key=a.key"
            " ORDER BY a.at DESC, a.rowid DESC")]

    def _archive_key(self, db, space, task) -> tuple[str, int, str]:
        space_id = self._space(db, space)["id"]
        key = text_of(task, "task").strip()
        if key:
            self._task(db, space_id, key)
        return ("task" if key else "space"), space_id, key

    def archive(self, by, space, task=None):
        """收起一件任务或一个空间。有要拍板人定的事不给收：收了就看不见了。"""
        text_of(by, "by", True)
        with self._db() as db:
            kind, space_id, key = self._archive_key(db, space, task)
            waiting = db.execute("SELECT COUNT(*) FROM decisions WHERE space_id=? AND withdrawn=0 AND answered_at IS NULL"
                                 " AND done_at IS NULL AND (?='' OR task=?)", (space_id, key, key)).fetchone()[0]
            if waiting:
                raise ValueError(self.t("core.cantArchive", n=waiting))
            db.execute("INSERT OR REPLACE INTO user_archive VALUES(?,?,?,?)", (kind, space_id, key, self.now()))
            return {"archived": self._archived_list(db)}

    def unarchive(self, by, space, task=None):
        text_of(by, "by", True)
        with self._db() as db:
            db.execute("DELETE FROM user_archive WHERE kind=? AND space_id=? AND key=?", self._archive_key(db, space, task))
            return {"archived": self._archived_list(db)}

    def _since(self, db, name, fact) -> float:
        """这个会话的状态或问句最后一次变化是什么时候。"""
        at = db.execute("SELECT MAX(at) FROM changes WHERE kind='session' AND ref=?", (name,)).fetchone()[0]
        return at or fact["progress_at"] or fact["read_at"] or self.now()

    def _hidden(self, db, name, fact) -> bool:
        """没挂任务、不管空间的会话，页面上还要不要它：人删了，或停得、等得太久了。状态或问句一变就重新出现。"""
        row = db.execute("SELECT mark,gone FROM user_dismissed WHERE session=?", (name,)).fetchone()
        if row and row["mark"] == session_mark(fact):
            return bool(row["gone"])
        if fact["state"] == "running":
            return False
        return self.now() - self._since(db, name, fact) >= (WAITING_GONE if fact["waiting"] else STOPPED_GONE)

    def _orphan(self, db, name) -> bool:
        """没主的会话：没挂在没收口的任务上，也不负责任何空间。"""
        return not self._owned(db, name) and not any(
            name in json.loads(r["sessions"]) for r in db.execute("SELECT sessions FROM tasks WHERE state<>'done'"))

    def dismiss(self, by, session):
        """删掉看板上这条没主的会话记录；会话本身不动。"""
        text_of(by, "by", True)
        name = text_of(session, "session", True).strip()
        with self._db() as db:
            if not self._orphan(db, name):
                raise ValueError(self.t("core.notOrphan"))
            fact = self._fact(db, name)
            if fact["state"] == "running":
                raise ValueError(self.t("core.stillRunning"))
            db.execute("INSERT OR REPLACE INTO user_dismissed VALUES(?,?,?,1)", (name, session_mark(fact), self.now()))
            return {"hidden": self._hidden(db, name, fact)}

    def restore(self, by, session):
        """撤销删除：留下它，直到它变过才重新按时限算。"""
        text_of(by, "by", True)
        name = text_of(session, "session", True).strip()
        with self._db() as db:
            db.execute("UPDATE user_dismissed SET gone=0 WHERE session=?", (name,))
            return {"hidden": self._hidden(db, name, self._fact(db, name))}

    # ---- 模型扫描：只出线索，不改任何任务 ----

    def _get(self, db, key, default=""):
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def _scan_on(self, db) -> bool:
        return self._get(db, "scan_enabled", "0") == "1"        # 默认关：配了、有密钥也要人在设置面板里打开

    def _scan_status(self, db):
        """没有扫描器在报到（没配置）返回 None：页面上就没有这个开关。"""
        if self.now() - float(self._get(db, "scan_reported_at", "0")) > SESSION_TTL:
            return None
        usage = db.execute("SELECT calls,in_tokens,out_tokens FROM scan_usage WHERE day=?", (self._today(),)).fetchone() or (0, 0, 0)
        return {"available": self._get(db, "scan_available") == "1", "enabled": self._scan_on(db),
                "calls_today": usage[0], "in_tokens_today": usage[1], "out_tokens_today": usage[2],
                "error": self._get(db, "scan_error")}

    def _scan_skip(self, db):
        """现有的记录都算看过了。"""
        self._set(db, "scan_change", db.execute("SELECT COALESCE(MAX(seq),0) FROM changes").fetchone()[0])
        self._set(db, "scan_reply", db.execute("SELECT COALESCE(MAX(rowid),0) FROM replies").fetchone()[0])
        self._set(db, "scan_gaps", "")

    def _scan_records(self, db):
        """还没发过的记录，两路各按自己的编号排好：任务内容、待定事项、留言、PR 状态；回复。"""
        names = {r["id"]: r["name"] for r in db.execute("SELECT id,name FROM spaces")}
        gaps = json.loads(self._get(db, "scan_gaps") or "[]")
        off = lambda at: any(start < at < end for start, end in gaps)        # 扫描器不在（没配、没密钥）时写下的
        content = ("created", "prs", *CONTENT_FIELDS)     # 改分组、换绑会话这类整理不算
        changes = [(r["at"], "c", r["seq"], {"n": f"c{r['seq']}", "space": names.get(r["space_id"], ""), "task": r["task"],
                                             "what": f"{r['kind']}.{r['field']}", "value": r["new"]})
                   for r in db.execute("SELECT * FROM changes WHERE seq>? AND (kind IN ('task','pr') OR"
                                       " (kind IN ('decision','message') AND field<>'seen')) ORDER BY seq",
                                       (int(self._get(db, "scan_change", "0")),))
                   if (r["kind"] != "task" or r["field"] in content) and not off(r["at"])]
        replies = {}
        for r in db.execute("SELECT r.rowid AS n,r.*,w.space_id,w.key FROM replies r JOIN reply_watch w ON w.url=r.url AND r.at>=w.since"
                            " WHERE r.rowid>? ORDER BY r.rowid", (int(self._get(db, "scan_reply", "0")),)):
            if off(r["at"]):
                continue
            one = replies.setdefault(r["n"], (r["at"], "r", r["n"], {"n": f"r{r['n']}", "tasks": [], "author": r["author"],
                                                                     "link": r["link"], "text": r["text"]}))
            one[3]["tasks"].append(f"{names.get(r['space_id'], '')}/{r['key']}")
        return changes, list(replies.values())

    def _scan_request(self, db, blocked, changes, replies):
        """在总长度以内拼一次请求：卡着的任务最多占一半（放不下时留等得久的）；记录从老到新整条放，放不下的下次；单条就超长的才截。"""
        def size(value) -> int:     # 发出去时 "<" 会转义成 6 个字符
            text = json.dumps(value, ensure_ascii=False)
            return len(text) + 5 * text.count("<") + 2
        tasks, titles, ids, now, used = [], {}, {}, self.now(), 200       # 200 留给两个资料区的外壳
        for number, (ident, space, card) in enumerate(sorted(blocked, key=lambda x: x[2]["wait_since"]), 1):
            since = card["wait_since"]
            waits = [f"「{title}」" for title in open_waits(card)] + unmet(card) + [card["waiting_on"].strip() or waiting_stage(card["stage"])]
            entry = {"id": f"t{number}", "space": space, "key": card["key"], "title": clip(card["title"], 100),
                     "waits": clip("、".join(w for w in waits if w), 200),
                     **({"needed_for": clip(card["needed_for"], 100)} if card["needed_for"] else {}),
                     **({"days": int((now - since) / 86400)} if since else {})}
            named = {url: clip(title, 150) for url in unmet(card) if url not in titles and (title := self._pr(db, url).get("title"))}
            cost = size(entry) + (size(named) if named else 0)
            if tasks and used + cost > SCAN_LIMIT // 2:
                break
            used += cost
            tasks.append(entry)
            titles.update(named)
            ids[f"t{number}"] = [ident, card["key"]]
        records, sent, upto = [], {}, {}
        while changes or replies:
            stream = changes if not replies or (changes and changes[0][0] <= replies[0][0]) else replies
            _, kind, number, record = stream[0]
            if used + size(record) > SCAN_LIMIT:
                if records:
                    break
                field = "value" if kind == "c" else "text"
                words = record[field]
                while words and used + size(record) > SCAN_LIMIT:
                    words = words[:max(0, len(words) - (used + size(record) - SCAN_LIMIT) - 1)]
                    record = {**record, field: words + "…"}
            stream.pop(0)
            used += size(record)
            records.append(record)
            upto[kind] = number
            sent[record["n"]] = ({"n": record["n"], "task": record["task"], "what": record["what"], "value": clip(record["value"], 100)}
                                 if kind == "c" else {"n": record["n"], "author": record["author"], "link": record["link"]})
        return {"tasks": tasks, "pr_titles": titles, "records": records}, {"tasks": ids, "records": sent, "upto": upto}

    def scan_begin(self, by, available):
        """扫描器来问现在要不要调模型。要调就在这里先记下时间再给资料：调用失败、重启都不会多调。"""
        text_of(by, "by", True)
        if not isinstance(available, bool):
            raise ValueError("available 要是 true 或 false")
        now = self.now()
        with self._db() as db:
            self._set(db, "scan_available", int(available))
            self._set(db, "scan_reported_at", now)
            if not self._get(db, "scan_change"):        # 第一次见到扫描器：从现在看起
                self._scan_skip(db)
            if available:
                alive = float(self._get(db, "scan_alive_at", "0"))
                if alive and now - alive > SESSION_TTL:     # 断过一段（没配、没密钥、没在跑）：那段里写的不补发
                    gaps = json.loads(self._get(db, "scan_gaps") or "[]")
                    self._set(db, "scan_gaps", json.dumps((gaps + [[alive, now]])[-20:]))
                self._set(db, "scan_alive_at", now)
            nothing = {"request": None}
            if not (available and self._scan_on(db)):
                return nothing
            blocked = [(ident, space["name"], card) for ident, space in self._board(db)[0].items()
                       for card in space["cards"] if self._blocked(card)]
            if not blocked:
                self._scan_skip(db)     # 没有卡住的：这些变化解不开任何东西，不攒着
                return nothing
            if now - float(self._get(db, "scan_attempted_at", "0")) < SCAN_EVERY:
                return nothing
            changes, replies = self._scan_records(db)
            if not (changes or replies):
                return nothing
            request, sent = self._scan_request(db, blocked, changes, replies)
            request["batch"] = sent["batch"] = int(self._get(db, "scan_batch", "0")) + 1      # 回报要带上，迟到的认得出
            self._set(db, "scan_batch", sent["batch"])
            self._set(db, "scan_attempted_at", now)
            self._set(db, "scan_sent", json.dumps(sent, ensure_ascii=False))
            return {"request": request}

    def report_scan(self, by, batch=None, leads=None, usage=None, error="", answered=True):
        """一次调用的结果。answered：模型答了（答得能不能用另说），发过去的记录就算看过了。只收当前这一批的。"""
        text_of(by, "by", True)
        error = text_of(error, "error")
        with self._db() as db:
            sent = json.loads(self._get(db, "scan_sent") or "null")
            if not sent or batch != sent["batch"]:        # 没要过、已经交过了，或是早先那批迟到的
                return {"added": 0}
            self._set(db, "scan_sent", "")
            usage = usage if isinstance(usage, dict) else {}
            db.execute("INSERT INTO scan_usage VALUES(?,1,?,?) ON CONFLICT(day) DO UPDATE SET calls=calls+1,"
                       "in_tokens=in_tokens+excluded.in_tokens,out_tokens=out_tokens+excluded.out_tokens",
                       (self._today(), int(usage.get("in") or 0), int(usage.get("out") or 0)))
            self._set(db, "scan_alive_at", self.now())
            failures = 0 if answered else int(self._get(db, "scan_failures", "0")) + 1
            if failures >= SCAN_GIVE_UP:
                failures, answered = 0, True
                error = self.t("core.scanSkipped", n=SCAN_GIVE_UP, error=error)
            self._set(db, "scan_failures", failures)
            self._set(db, "scan_error", error)
            if answered:
                for kind, key in (("c", "scan_change"), ("r", "scan_reply")):
                    if kind in sent["upto"]:
                        self._set(db, key, max(sent["upto"][kind], int(self._get(db, key, "0"))))
            cards = {(ident, c["key"]): c for ident, s in self._board(db)[0].items() for c in s["cards"]}
            added = 0
            for lead in (leads if isinstance(leads, list) else [])[:SCAN_LEADS]:
                if not isinstance(lead, dict):
                    continue
                task, line, records = lead.get("task"), lead.get("line"), lead.get("records")
                if not (isinstance(task, str) and task in sent["tasks"] and isinstance(line, str) and line.strip()
                        and isinstance(records, list) and records
                        and all(isinstance(n, str) and n in sent["records"] for n in records)):
                    continue
                ident, key = sent["tasks"][task]
                card = cards.get((ident, key))
                if not card or not self._blocked(card):
                    continue
                numbers = sorted(set(records))
                added += db.execute("INSERT OR IGNORE INTO leads(space_id,key,line,records,basis,at) VALUES(?,?,?,?,?,?)", (
                    ident, key, clip(line, SCAN_LINE), json.dumps(numbers),
                    json.dumps([sent["records"][n] for n in numbers], ensure_ascii=False), self.now())).rowcount
            return {"added": added}

    def _set(self, db, key, value):
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.now()))

    def _digest_status(self, db):
        stored = {r["key"]: r["value"] for r in db.execute("SELECT key,value FROM settings")}
        usage = db.execute("SELECT calls,in_tokens,out_tokens FROM digest_usage WHERE day=?",
                           (self._today(),)).fetchone() or (0, 0, 0)
        fresh = self.now() - float(stored.get("digest_reported_at", 0)) <= SESSION_TTL
        return {"available": fresh and stored.get("digest_available") == "1",
                "enabled": stored.get("digest_enabled", "0") == "1",      # 默认关：打开后会话内容会离开本机
                "interval": int(stored.get("digest_interval", DIGEST_INTERVAL[0])),
                "calls_today": usage[0], "in_tokens_today": usage[1], "out_tokens_today": usage[2],
                "error": stored.get("digest_error", "")}

    def _digest(self, db, name):
        row = db.execute("SELECT summary,hint,kind,at FROM digests WHERE session=? AND at IS NOT NULL",
                         (name,)).fetchone()
        return dict(row) if row else None

    def _hints(self, db, spaces, homeless, scope=None):
        """看得见的会话里非空的线索。scope 是空间 id 列表；None 表示全部，含不属于任何空间的。"""
        groups = [(space["name"], [f for c in space["cards"] if c["state"] != "done" for f in c["facts"]]
                   + space["unassigned"]) for ident, space in spaces.items() if scope is None or ident in scope]
        if scope is None:
            groups.append(("", homeless))
        found = {}
        for space, facts in groups:
            for fact in facts:
                digest = fact["digest"]
                if digest and digest["hint"] and fact["name"] not in found:
                    found[fact["name"]] = {"space": space, "session": fact["name"],
                                           **{k: digest[k] for k in ("hint", "kind", "summary", "at")}}
        return list(found.values())

    # ---- 视图 ----

    def _number(self, ident, prefix):
        text = str(ident)
        if not (text.startswith(prefix) and text[1:].isdigit()):
            raise ValueError(f"id 形如 {prefix}1")
        return int(text[1:])

    def _summary_at(self, db, row) -> float | None:
        """现状那句最后一次写或确认的时间；没写现状为 None。记这张表之前的，从变化记录里找。"""
        if not row["summary"]:
            return None
        found = db.execute("SELECT MAX(at) FROM (SELECT at FROM summary_times WHERE space_id=? UNION ALL"
                           " SELECT at FROM changes WHERE space_id=? AND kind='space' AND field='summary')",
                           (row["id"], row["id"])).fetchone()[0]
        return row["updated_at"] if found is None else found

    def _space_fields(self, row):
        value = dict(row)
        value["links"] = json.loads(value["links"])
        value.pop("id")
        return value

    def _task_fields(self, row):
        value = dict(row)
        value.pop("space_id")
        for name in TASK_LISTS:
            value[name] = json.loads(value[name])
        return value

    def _item_status(self, row, saved_at):
        """已保存 → agent 已看到 → 已处理；一分钟没人看到就标出来。"""
        status = ("processed" if row["done_at"] is not None else
                  "seen" if row["seen_at"] is not None else "saved")
        overdue = status == "saved" and self.now() - saved_at > UNSEEN_AFTER
        return status, overdue

    def _finish(self, db, value, status, overdue):
        value["status"], value["status_text"], value["unseen_overdue"] = status, STATUS_TEXT[status], overdue
        if status == "seen":
            value["status_text"] += f"（{value['seen_by']}）"
        value["space"] = db.execute("SELECT name FROM spaces WHERE id=?", (value.pop("space_id"),)).fetchone()["name"]
        if overdue:
            value["copy_text"] = self.t("core.copy", space=value["space"], id=value["id"])
        return value

    def _decision(self, db, number):
        value = dict(db.execute("SELECT * FROM decisions WHERE id=?", (number,)).fetchone())
        value["id"] = f"d{number}"
        value["options"] = json.loads(value["options"])
        value["asked"] = json.loads(value["asked"] or "{}")
        if value.pop("withdrawn"):
            status, overdue = "withdrawn", False
        elif value["answered_at"] is None:
            status, overdue = "open", False
        else:
            status, overdue = self._item_status(value, value["answered_at"])
        return self._finish(db, value, status, overdue)

    def _message(self, db, number):
        value = dict(db.execute("SELECT * FROM messages WHERE id=?", (number,)).fetchone())
        value["id"] = f"m{number}"
        status, overdue = self._item_status(value, value["at"]) if value["by"] == self.user else ("note", False)
        return self._finish(db, value, status, overdue)

    def _fact(self, db, name):
        row = db.execute("SELECT * FROM sessions WHERE name=?", (name,)).fetchone()
        if not row:
            return {"name": name, "state": "unreadable", "question": "", "detail": "", "error": self.t("core.neverReported"),
                    "read_at": None, "updated_at": None, "children": 0, "cwd": "", "link": "", "ref": "",
                    "reply": "", "live": False, "progress_at": None, "waiting": False, "digest": None}
        value = {k: row[k] for k in ("name", "ref", "state", "question", "detail", "cwd", "link", "children",
                                     "error", "updated_at", "read_at", "progress_at")}
        last_state, last_question = self._last_read(db, name)
        age = self.now() - row["read_at"]
        if age > SESSION_TTL:
            value.update(state="unreadable", question="", detail="", children=0, error=self.t("core.stale"),
                         updated_at=None)
        value["link"] = self._linkable(value["link"])
        value["waiting"] = is_waiting(value["state"], value["question"])
        # live：值得在“未归类”里露出来。在跑、在等、读不到但上次还活着的算；
        # 自动发现的过期即撤（不再上报就是结束或太旧了），登记过的过期一天后撤。
        value["live"] = (value["waiting"] or value["state"] == "running"
                         or (value["state"] == "unreadable"
                             and (last_state in ("", "running") or is_waiting(last_state, last_question))))
        if age > (SESSION_TTL if row["discovered"] else LIVE_WINDOW):
            value["live"] = False
        value["digest"] = None if value["state"] == "unreadable" else self._digest(db, name)
        value["reply"] = ""
        if value["waiting"] and row["answered_question"] == value["question"]:
            stuck = (self.now() - row["answered_at"] > NOT_RECEIVED_AFTER
                     and (row["updated_at"] or 0) <= row["answered_at"])
            value["reply"] = self.t("core.replyLost" if stuck else "core.replyWaiting")
        return value

    def _linkable(self, link: str) -> str:
        """页面上能点的会话链接：http、https 和配置放行的协议；别的一律不给出去。"""
        try:
            scheme = urlsplit(link).scheme
        except ValueError:
            return ""
        return link if scheme in ("http", "https", *self.link_schemes) else ""

    def _pr(self, db, url):
        row = db.execute("SELECT * FROM prs WHERE url=?", (url,)).fetchone()
        if not row:
            return {"url": url, "state": "unread", "ci": "", "title": "", "error": self.t("core.notRead"), "read_at": None,
                    "review": "", "conflict": False}
        value = dict(row)
        extra = db.execute("SELECT review,mergeable FROM pr_extra WHERE url=?", (url,)).fetchone()
        value["review"], value["conflict"] = (extra["review"], extra["mergeable"] == "conflicting") if extra else ("", False)
        if self.now() - value["read_at"] > PR_TTL:
            value.update(state="unreadable", ci="", error=self.t("core.stale"), review="", conflict=False)
        return value

    def _last_read(self, db, name) -> tuple[str, str]:
        """会话最后一次读得到时的（状态, 问句）。"""
        row = db.execute("SELECT readable FROM sessions WHERE name=?", (name,)).fetchone()
        return tuple(json.loads(row["readable"])[:2]) if row and row["readable"] else ("", "")

    def _attended(self, db, space_id, name) -> bool:
        """这个空间有没有别的会话在管：认领着，等待命令的心跳还新鲜，或两小时内露过面。"""
        claimer = self._claimer(db, space_id) if space_id else ""
        if not claimer or claimer == name:
            return False
        if db.execute("SELECT 1 FROM session_beats WHERE space_id=? AND session=? AND at>=?",
                      (space_id, claimer, self.now() - WAITER_TTL)).fetchone():
            return True
        row = db.execute("SELECT updated_at FROM sessions WHERE name=?", (claimer,)).fetchone()
        return bool(row and row["updated_at"] and self.now() - row["updated_at"] < QUIET_AFTER)

    def _asks(self, db, fact, space_id=None, titles=()):
        """这个会话在等人这件事上有没有对不上。loud：要不要摆到他眼前，否则只是派活那一方的事。

        答复没送到、负责人在聊天里问了他（一轮说完还留着问句）马上算；别的问句有主控在管就只是主控的事，
        没人管、挂满时限才算。话里写清谁在问、要不要他做事；认得出任务就用任务名，不用会话名。
        """
        name, question = fact["name"], fact["question"]
        who = (self.t("mm.whoMany" if len(titles) > 1 else "mm.who", title=titles[0], n=len(titles), more=len(titles) - 1)
               if titles else self.t("session.prefix", name=name))
        if fact["reply"] == self.t("core.replyLost"):
            return [{"kind": "maybe_lost", "session": name, "loud": True,
                     "text": self.t("mm.lost", who=who, question=question)}]
        if not fact["waiting"] or fact["reply"] or db.execute(
                "SELECT 1 FROM decisions WHERE session=? AND asking=? AND answered_at IS NULL AND done_at IS NULL",
                (name, question)).fetchone():
            return []
        # 负责人在聊天里问他、同一件事自己也挂上了板：事项的 session 常填提问题的那个会话，对不上问句
        if fact["state"] == "done" and db.execute(
                "SELECT 1 FROM owners o JOIN decisions d ON d.space_id=o.space_id AND d.created_by=o.by AND d.withdrawn=0"
                " WHERE o.session=? AND COALESCE(d.done_at,9e18)"
                ">=COALESCE((SELECT since FROM asks WHERE session=o.session),9e18)"
                " AND COALESCE(d.answered_at,9e18)>=COALESCE((SELECT since FROM asks WHERE session=o.session),9e18)-?",
                (name, SAME_TURN)).fetchone():
            return []
        since = db.execute("SELECT since FROM asks WHERE session=?", (name,)).fetchone()
        if fact["state"] == "done" and self._owned(db, name):
            loud, text = True, self.t("mm.askedYou", question=question)
        elif self._attended(db, space_id, name):
            loud, text = False, self.t("mm.waitController", who=who, question=question)
        elif since and self.now() - since["since"] >= ESCALATE_AFTER:
            loud, text = True, self.t("mm.noController", who=who, question=question)
        else:
            loud, text = False, self.t("mm.waitReply", who=who, question=question)
        return [{"kind": "waiting_unasked", "session": name, "loud": loud, "text": text}]

    def _home_of(self, db, name, cwd):
        """一个会话属于哪个空间和任务：先看任务绑定，再看认领，最后按项目目录（唯一匹配才算）。"""
        for task in db.execute("SELECT * FROM tasks WHERE state<>'done' ORDER BY updated_at DESC"):
            if name in json.loads(task["sessions"]):
                return task["space_id"], task["key"]
        owned = self._owned(db, name)
        if len(owned) == 1:     # 管几摊事的会话，从认领上看不出这一个归哪摊
            return owned[0], ""
        where = norm_dir(cwd or "")
        found = [(len(norm_dir(s["project_dir"])), s["id"]) for s in db.execute("SELECT * FROM spaces")
                 if s["project_dir"] and (where == norm_dir(s["project_dir"])
                                          or where.startswith(norm_dir(s["project_dir"]) + "/"))]
        best = [ident for size, ident in found if size == max(found)[0]]
        return (best[0] if len(best) == 1 else None), ""

    def _board(self, db):
        """一次算出所有卡片和“对不上”，各个读接口从这里切。"""
        now = self.now()
        spaces = {row["id"]: {**self._space_fields(row), "summary_at": self._summary_at(db, row),
                              "cards": [], "loose": [], "unassigned": [], "owner_asks": []}
                  for row in db.execute("SELECT * FROM spaces")}
        decisions = [self._decision(db, row["id"]) | {"space_id": row["space_id"]}
                     for row in db.execute("SELECT id,space_id FROM decisions WHERE done_at IS NULL ORDER BY id")]
        messages = [self._message(db, row["id"]) | {"space_id": row["space_id"]} for row in db.execute(
            "SELECT id,space_id FROM messages WHERE done_at IS NULL AND by=? ORDER BY id", (self.user,))]
        done = [self._message(db, row["id"]) | {"space_id": row["space_id"]} for row in db.execute(
            "SELECT id,space_id FROM messages WHERE task='' AND done_at>=? AND by=? ORDER BY id", (self.now() - DONE_SHOWN, self.user))]
        facts = {row["name"]: self._fact(db, row["name"]) for row in db.execute("SELECT name FROM sessions")}
        attached = set()
        tasks = db.execute("SELECT * FROM tasks ORDER BY rowid").fetchall()   # 建的先后：同级任务的固定次序
        card_at = self._card_times(db, tasks)
        for row in tasks:
            card = self._task_fields(row)
            mine = [d for d in decisions if d["space_id"] == row["space_id"] and d["task"] == row["key"]]
            card["decisions"] = mine
            card["messages"] = [m for m in messages if m["space_id"] == row["space_id"] and m["task"] == row["key"]]
            card["facts"] = [facts.get(name) or self._fact(db, name) for name in card["sessions"]]
            card["pr_facts"] = [self._pr(db, url) for url in card["prs"]]
            card["pending"] = any(d["status"] == "open" for d in mine)
            card["folded"] = (row["state"] == "done" and not card["pending"]
                              and now - row["closed_at"] > FOLD_AFTER)
            last = db.execute("SELECT MAX(at) FROM changes WHERE space_id=? AND task=? AND kind<>'confirm'",
                              (row["space_id"], row["key"])).fetchone()[0]
            card["changed_at"] = max([last or 0, *(f["progress_at"] or 0 for f in card["facts"])])
            card["seq"] = db.execute(f"SELECT COALESCE(MAX(seq),0) FROM changes WHERE space_id=? AND task=? AND {NOTABLE}",
                                     (row["space_id"], row["key"], self.user)).fetchone()[0]
            card["mismatches"] = []
            if row["state"] != "done":
                attached.update(card["sessions"])
                card["mismatches"] = self._mismatches(row, card, card_at)
            spaces[row["space_id"]]["cards"].append(card)
        for space in spaces.values():
            self._link_waits(db, space["cards"])
            for card in space["cards"]:
                card["display_state"] = self._display_state(card)
                # 图标用的：进行中里只有绑着的会话确实在跑才算在跑；没绑、读不到的是说不清（open）
                card["activity"] = ("open" if card["display_state"] == "running"
                                    and not any(f["state"] == "running" for f in card["facts"]) else card["display_state"])
                for item in card["mismatches"]:
                    if item["kind"] == "ended" and card["display_state"] == "stalled":
                        item["text"] = self.t("mm.stalled", text=item["text"])
                    if item["kind"] == "ended" and self._awaits_someone(card):
                        item["calm"] = True      # 会话停了本来就该停：页面不标红，给负责人的提醒照旧
        for space_id, space in spaces.items():
            space["loose"] = [d for d in decisions if d["space_id"] == space_id and not d["task"]]
            space["loose_messages"] = [m for m in messages if m["space_id"] == space_id and not m["task"]]
            space["done_messages"] = [m for m in done if m["space_id"] == space_id]      # 单放：别处都把 loose_messages 当没处理的
        homeless = []
        for name, fact in facts.items():
            if name in attached or not fact["live"]:
                continue
            owned = self._owned(db, name)
            if owned and fact["state"] == "done":       # 负责人一轮说完、还留着问句：标在它负责的每个空间顶部
                for ident in owned:
                    spaces[ident]["owner_asks"] += [{**m, "tasks": []} for m in self._asks(db, fact, ident)]
                continue
            if not owned and self._hidden(db, name, fact):
                continue
            space_id = self._home_of(db, name, fact["cwd"])[0]
            found = []
            if fact["state"] == "running" or fact["waiting"]:
                found.append({"kind": "unattached", "session": name, "loud": False, "text": self.t("mm.unattached", name=name)})
            entry = {**fact, "mismatches": found + self._asks(db, fact, space_id), "since": self._since(db, name, fact),
                     "deletable": not owned and fact["state"] != "running"}
            (spaces[space_id]["unassigned"] if space_id in spaces else homeless).append(entry)
        for item in decisions + messages:
            item.pop("space_id")        # 只在分组时用
        unfinished = Counter(name for row in tasks if row["state"] != "done" for name in set(json.loads(row["sessions"])))
        for space in spaces.values():
            space["stale"] = self._merge_stale(space["cards"], unfinished)
        doing = {}      # 会话名 → 它正在做的卡：页面上跟在会话代号后面
        cards = [c for space in spaces.values() for c in space["cards"]]
        for card in cards:
            if card["display_state"] == "running":
                for name in card["sessions"]:
                    doing.setdefault(name, []).append(card["title"])
        for fact in (f for card in cards for f in card["facts"]):
            if fact["name"] in doing and fact["state"] in ("running", "waiting"):
                fact["doing"] = doing[fact["name"]]
        for space_id, space in spaces.items():
            space["cards"].sort(key=self._card_rank)
            space["pending_count"] = sum(d["status"] == "open" for c in space["cards"] for d in c["decisions"]) + \
                sum(d["status"] == "open" for d in space["loose"])
            waiting = db.execute("SELECT by FROM waiters WHERE space_id=? AND at>=?",
                                 (space_id, now - WAITER_TTL)).fetchall()
            # 会话级的对不上归空间：一个会话绑几张卡也只说一次
            bound = {}
            for card in space["cards"]:
                if card["state"] != "done":
                    for fact in card["facts"]:
                        bound.setdefault(fact["name"], (fact, []))[1].append({"key": card["key"], "title": card["title"]})
            space["session_mismatches"] = [{**m, "tasks": tasks} for fact, tasks in bound.values()
                                           for m in self._asks(db, fact, space_id, [t["title"] for t in tasks])]
            space["session_mismatches"] += space.pop("stale")
            space["session_mismatches"] += space.pop("owner_asks")
            space["session_mismatches"] += [{**m, "tasks": []} for e in space["unassigned"] for m in e["mismatches"]]
            space["owner"] = self._owner(db, space_id)
            # 聊天不因为会话这一轮停了就没了：按认领的会话给链接，不看它在不在岗
            space["owner_link"] = facts.get(self._claimer(db, space_id), {}).get("link", "")
            space["waiters"] = [row["by"] for row in waiting]
            space["agent_waiting"] = bool(waiting)
            space["reach"] = self._reach(db, space_id, bool(waiting))
            space["changed_at"] = db.execute("SELECT MAX(at) FROM changes WHERE space_id=? AND kind<>'confirm'",
                                             (space_id,)).fetchone()[0]
            space["seq"] = db.execute(f"SELECT COALESCE(MAX(seq),0) FROM changes WHERE space_id=? AND {NOTABLE}",
                                      (space_id, self.user)).fetchone()[0]
        return spaces, homeless

    def _tucked(self, space):
        """页面可以收成一行的在等任务：{任务: 在等谁}。有他要处理的、没处理完的都不收；拿不准就不收。

        另给一项，不从 groups 里拿掉：还开着的旧页面照常显示全部行。
        """
        loud = {t["key"] for m in space["session_mismatches"] if m["loud"] for t in m["tasks"]}
        found = {c["key"]: wait_target(c, self.t) for c in space["cards"]
                if c["display_state"] == "waiting" and c["key"] not in loud
                and not c["decisions"] and not c["messages"] and not any(m["loud"] for m in c["mismatches"])
                and not any(f["waiting"] or f["reply"] == "可能没收到" for f in c["facts"])
                and not self._his_turn(c)
                and not ((c["ready"] and not unmet(c)) or c["cleared"] or c["passed"] or c["unknown"])   # 有结果了，或认不准
                and not (BARE_WAIT.match(c["stage"]) and not c["waiting_on"].strip() and not c["waits"] and not c["pr_waits"])}
        links = {}
        for label, url in found.values():
            if url:
                links.setdefault(label, set()).add(url)
        # 两个仓库同一个号：带上仓库名分开（链接去掉末尾的 pull/号）；站点不同再带上站点
        def full(label, url):
            if not url or len(links.get(label, ())) < 2:
                return label
            host = urlsplit(url).netloc + "/" if len({urlsplit(u).netloc for u in links[label]}) > 1 else ""
            return host + "/".join(urlsplit(url).path.strip("/").split("/")[:-2]) + label
        return {key: full(label, url) for key, (label, url) in found.items()}

    def _awaits_someone(self, card) -> bool:
        """有没答的待定事项，或写明了在等人（拍板人、仓库主人、对方）。"""
        return bool(card["pending"] or self._his_turn(card)
                    or (WAIT_STAGE.match(card["stage"]) and PERSON.search(card["stage"])))

    def _his_turn(self, card) -> bool:
        return bool(self.his_turn.search(" ".join((card["stage"], card["waiting_on"], card["next"])))
                    or self.his_asked.search(f"{card['status']} {card['title']}"))

    def _pr_state(self, db, url) -> str:
        """文字里点名的 PR：有结果了 done、还开着 open、说不准 unknown。合了是终局；关了能重开，过期就不算数。"""
        row = db.execute("SELECT state,read_at FROM prs WHERE url=?", (url,)).fetchone()
        if row and row["state"] == "merged":
            return "done"
        fresh = row and self.now() - row["read_at"] <= PR_TTL
        if not fresh:
            return "unknown"
        return "done" if row["state"] == "closed" else "open" if row["state"] in ("open", "draft") else "unknown"

    def _pr_met(self, db, url) -> bool:
        """这条链接等到了没有：只有读到过“已合入”才算。pr_last 只记读成功的那次，之后读不到不倒退；合了是终局。"""
        return bool(db.execute("SELECT 1 FROM pr_last WHERE url=? AND state='merged' UNION SELECT 1 FROM prs WHERE url=? AND state='merged'",
                               (url, url)).fetchone())

    def _pr_wait(self, db, url) -> dict:
        met = self._pr_met(db, url)
        return {"url": url, "met": met, "state": "merged" if met else self._pr(db, url)["state"]}

    def _link_waits(self, db, cards):
        """每张没收口的卡在等哪些任务。填了 waits_for 就用它；没填、又写着在等的，从文字里认。

        waits：[{key,title,done}]。ready：填的前置全收口了。passed：文字里等的哪一项已经有结果。
        unknown：认不出在等哪件。pr_refs：文字里点名的 PR 链接。blocks：被几件没收口的任务直接等着。
        pr_waits：waits_for_prs 每一条 {url,met,state}。cleared：填了条件、全到了、waiting_on 也空了。
        stuck：还挡着它、但 PR 已经合完只差收口的前置任务名。
        """
        by_key, numbers, names = {}, {}, {}
        for card in cards:
            card.update(waits=[], ready=False, passed=[], unknown=[], pr_refs=[], blocks=0, pr_waits=[], cleared=False, stuck=[], named=[])
            by_key[card["key"]] = card
            names.setdefault(card["title"], set()).add(card["key"])
            names.setdefault(card["key"], set()).add(card["key"])
            for url in card["prs"]:
                found = PR_NUMBER.search(url)
                if found:
                    numbers.setdefault(found[1], {}).setdefault(url, set()).add(card["key"])

        def link(card, key):
            if not any(w["key"] == key for w in card["waits"]):
                card["waits"].append({"key": key, "title": by_key[key]["title"], "done": by_key[key]["state"] == "done"})

        for card in cards:
            if card["state"] == "done":
                continue
            waiting, stage = card["waiting_on"].strip(), card["stage"]
            # waiting_on 里点名、板上又认得的 PR 链接（给“挪进 waits_for_prs”的提醒用）
            mine = [u for found in numbers.values() for u in found] + card["waits_for_prs"]
            card["named"] = [u for u in mine if u in waiting or re.search(re.escape(pr_name(u)) + r"(?!\d)", waiting)]
            card["named"] += [u for u in LINK.findall(waiting) if u not in card["named"] and db.execute(
                "SELECT 1 FROM prs WHERE url=? UNION SELECT 1 FROM tasks WHERE instr(prs,?)>0", (u, json.dumps(u))).fetchone()]
            if card["waits_for"] or card["waits_for_prs"]:      # 填了条件就只认字段，不再从文字里猜
                for key in card["waits_for"]:
                    if key in by_key:
                        link(card, key)
                    else:
                        card["unknown"].append(key)
                card["pr_waits"] = [self._pr_wait(db, url) for url in card["waits_for_prs"]]
                arrived = not card["unknown"] and all(w["done"] for w in card["waits"])
                card["ready"] = bool(card["waits_for"]) and arrived
                card["cleared"] = arrived and not unmet(card) and not waiting
                continue
            note = stage if WAIT_STAGE.match(stage) else ""
            if not (waiting or note):
                continue
            # waiting_on 整段就是别的任务名（后面常带“（#N）”这种旁注）：认任务名。名字里可以有顿号，所以不按标点切
            rest, named = ANNOTATION.sub("", waiting), []
            for name in sorted(names, key=len, reverse=True):
                keys = names[name] - {card["key"]}
                if len(name) > 1 and len(keys) == 1 and name in rest:
                    rest, named = rest.replace(name, " "), named + [next(iter(keys))]
            if named and not rest.strip(" 、，,和与"):
                for key in named:
                    link(card, key)
                    if by_key[key]["state"] == "done":
                        card["passed"].append(self.t("core.waitClosed", title=by_key[key]["title"]))
                for number in ANNOTATION.findall(waiting):      # 旁注里的号：只看点名那张卡绑的，对不上当 issue 号
                    urls = [u for u, keys in numbers.get(number, {}).items() if keys & set(named)]
                    if len(urls) > 1:
                        card["unknown"].append(f"#{number}")
                    for url in urls if len(urls) == 1 else []:
                        card["pr_refs"].append(url)
                        if self._pr_state(db, url) == "done":
                            card["passed"].append(self.t("core.waitSettled", number=number))
                waiting_text = ""
            else:
                waiting_text = waiting
            text = f"{waiting_text} {note}"
            open_by_number = set()      # 同一张卡有几个号：只要还有一个开着就挡着，和先后无关
            for number in dict.fromkeys(re.findall(r"#(\d+)", text)):
                urls = numbers.get(number, {})
                own = [u for u, keys in urls.items() if card["key"] in keys]
                if len(own) > 1 or (not own and (len(urls) != 1 or len(next(iter(urls.values()))) != 1)):
                    card["unknown"].append(f"#{number}")       # 没卡绑，或好几处都是这个号
                    continue
                url = own[0] if own else next(iter(urls))
                card["pr_refs"].append(url)
                state = self._pr_state(db, url)
                if state == "unknown":
                    card["unknown"].append(f"#{number}")
                elif state == "done":
                    merged = db.execute("SELECT state FROM prs WHERE url=?", (url,)).fetchone()["state"] == "merged"
                    card["passed"].append(self.t("core.waitMerged" if merged else "core.waitClosedPr", number=number))
                if not own:
                    key = next(iter(urls[url]))
                    link(card, key)                             # 等的是这个 PR：挡不挡看它，不看那张卡收没收口
                    if state != "done":
                        open_by_number.add(key)
                    next(w for w in card["waits"] if w["key"] == key)["done"] = key not in open_by_number
            vague = VAGUE_WAIT.search(text)
            if vague and not card["waits"]:      # 自己的 PR 号解释不了“前一个”是谁
                card["unknown"].append(vague[0])
        for card in cards:
            if card["state"] != "done":
                for wait in card["waits"]:
                    before = by_key[wait["key"]]
                    if before["state"] != "done":
                        before["blocks"] += 1
                        # 前置的 PR 全合了只差收口：字段里填的和从文字认出的前置都算
                        if (not wait["done"] and not card["passed"] and before["prs"]      # 文字里点名的号已经有结果的，另有提醒
                                and all(self._pr_met(db, u) for u in before["prs"])):
                            card["stuck"].append(before["title"])

    def _display_state(self, card) -> str:
        """转圈只留给真在做的：在等的、说做完了的、绑的会话全停了的都不转。"""
        if card["state"] != "active":
            return card["state"]
        waiting, stage = card["waiting_on"].strip(), card["stage"]
        if unmet(card):
            return "waiting"
        if card["ready"] or card["cleared"]:           # 等的都到了：写着在等的画停着；还有外部的事照旧画在等
            if waiting:
                return "waiting"
            if not stage or WAIT_STAGE.match(stage):
                return "stalled"
        elif waiting or WAIT_STAGE.match(stage) or (card["waits_for"] and open_waits(card)):
            return "waiting"
        if DONE_STAGE.match(stage):
            return "stalled"
        if card["facts"] and all(f["state"] in ("done", "failed") for f in card["facts"]):
            # 停了但留着问句的，是在等人答
            return "waiting" if any(f["waiting"] for f in card["facts"]) else "stalled"
        return "running"

    def _graph(self, cards):
        """依赖视图：没收口的任务按“等哪些任务”分层。页面只画。

        columns 按最长路径分层（互相等的放同一层）；outside 没有板内前置、写着在等外面的事；lone 上下游都没有；
        held 是 {任务: [它直接和间接在等的、搁置着的任务名]}；done 只给数量。
        """
        live = {c["key"]: c for c in cards if c["state"] != "done"}      # cards 已按列表的次序排好
        pre = {k: [w["key"] for w in c["waits"] if w["key"] in live] for k, c in live.items()}
        reach = {}      # 直接和间接的前置
        for key in live:
            seen, stack = set(), list(pre[key])
            while stack:
                at = stack.pop()
                if at not in seen:
                    seen.add(at)
                    stack += pre[at]
            reach[key] = seen
        linked = {k for k in live if pre[k]} | {p for refs in pre.values() for p in refs}
        linked |= {k for k, c in live.items() if c["cleared"] and c["state"] != "paused"}      # 解开的没有连线也进第一列

        def waits_outside(card):
            if unmet(card):
                return True
            waiting = card["waiting_on"].strip() or WAIT_STAGE.match(card["stage"])
            return bool(waiting) and not card["cleared"] and not (card["ready"] and not card["waiting_on"].strip())

        outside = [k for k in live if not pre[k] and waits_outside(live[k])]
        columns, placed, where = [], set(), {}
        while len(placed) < len(linked):
            layer = []
            for key in live:
                if key not in linked or key in placed:
                    continue
                group = {key} | {x for x in reach[key] if key in reach[x]}      # 互相等的一起落位
                if all(p in placed or p in group for member in group for p in pre[member]):
                    layer.append(key)
            if columns:         # 靠近自己的前置，少交叉
                layer.sort(key=lambda k: sum(where[p] for p in pre[k] if p in where) / max(1, sum(p in where for p in pre[k])))
            else:
                layer.sort(key=lambda k: k in outside)
            where.update({k: i for i, k in enumerate(layer)})
            placed.update(layer)
            columns.append(layer)
        held = {k: [live[p]["title"] for p in live if p in reach[k] and p != k and live[p]["state"] == "paused"] for k in live}
        return {"columns": columns, "outside": outside, "lone": [k for k in live if k not in linked],
                "edges": [[p, k] for k in live for p in pre[k]], "held": {k: v for k, v in held.items() if v},
                "loops": [k for k in live if k in reach[k]], "done": len(cards) - len(live)}

    def _card_rank(self, card):
        """等他定，再按 running、waiting、planned、paused，最后已收口（收得晚的在前）。

        同级保持建的先后：现状、下一步这类普通更新不挪位置。
        """
        return (not card["pending"], card["state"] == "done", card["folded"],
                CARD_ORDER[card["display_state"]], -(card["closed_at"] or 0) if card["state"] == "done" else 0)

    def _layout(self, cards, born):
        """空间页的分组。cards 已按 _card_rank 排好；born 是任务短名 → 建的先后。

        每组：tasks 是卡里直接摆出来的行，closed 是收起的已收口行；done/total 数全组。
        还没开工和暂停、又没什么要他管的进 queued。组的先后看组里最靠前的那一行，同级看哪组先建。
        他的留言超过时限没人看到，也算要他管。
        """
        groups, queued = {}, []
        for card in cards:
            group = groups.setdefault(card["group"], {"name": card["group"], "tasks": [], "closed": [],
                                                      "done": 0, "total": 0})
            group["total"] += 1
            group["done"] += card["state"] == "done"
            needs = (card["decisions"] or card["mismatches"] or any(m["unseen_overdue"] for m in card["messages"])
                     or (card["ready"] and not card["waits_for_prs"]) or (card["cleared"] and card["state"] != "paused")      # 搁置的不因为解开就提上来
                     or card["passed"] or card["unknown"] or self._his_turn(card)
                     or any(f["waiting"] for f in card["facts"]))
            if card["state"] in ("planned", "paused") and not needs:
                queued.append(card)
            else:
                group["closed" if card["state"] == "done" and not needs else "tasks"].append(card)

        def rank(group):
            rows = group["tasks"] + group["closed"]
            return (self._card_rank(rows[0])[:2], CARD_ORDER[rows[0]["display_state"]], first[group["name"]])

        first = {}
        for card in cards:
            first[card["group"]] = min(born[card["key"]], first.get(card["group"], born[card["key"]]))
        shown = sorted((g for g in groups.values() if g["tasks"] or g["closed"]), key=rank)
        for group in shown:
            for part in ("tasks", "closed"):
                group[part] = [c["key"] for c in group[part]]
        return shown, [c["key"] for c in sorted(queued, key=lambda c: born[c["key"]])]

    def _card_times(self, db, tasks):
        """每个会话名下的卡最近一次被写是什么时候：它任何一张卡更新过，就不算没人跟。"""
        latest = {}
        for row in tasks:
            asked = db.execute("SELECT MAX(MAX(created_at,COALESCE(answered_at,0),COALESCE(done_at,0))) FROM decisions"
                               " WHERE space_id=? AND task=?", (row["space_id"], row["key"])).fetchone()[0]
            at = max(row["updated_at"], asked or 0)
            for name in json.loads(row["sessions"]):
                latest[name] = max(at, latest.get(name, 0))
        return latest

    def _merge_stale(self, cards, unfinished):
        """挂着几张卡的会话造成的“落后 / 都没动静”：从卡上拿掉，合成一条会话级的。"""
        hits = {}
        for card in cards:
            for item in card["mismatches"]:
                if item["kind"] in ("card_behind", "both_quiet"):
                    hits.setdefault(item["session"], []).append((card, item))
        merged = []
        for name, found in hits.items():
            if unfinished[name] < 2:
                continue
            for card, item in found:
                card["mismatches"].remove(item)
            behind = any(item["kind"] == "card_behind" for _, item in found)
            merged.append({
                "kind": "card_behind" if behind else "both_quiet", "session": name, "loud": False,
                "text": self.t("mm.behindMany" if behind else "mm.quietMany", name=name, n=len(found)),
                "tasks": [{"key": card["key"], "title": card["title"]} for card, _ in found]})
        return merged

    def _mismatches(self, row, card, card_times):
        """只属于这一张卡的对不上；会话级的见 _board 里的 session_mismatches。"""
        now, found = self.now(), []

        def add(kind, session, text):
            found.append({"kind": kind, "session": session, "loud": False, "text": text})

        facts = card["facts"]
        if row["state"] != "active":
            return found
        states = {fact["state"] for fact in facts}
        if (states & {"done", "failed"} and not states & {"running", "waiting", "unreadable"}
                and not any(f["waiting"] for f in facts)):
            names = self.t("core.list").join(f["name"] for f in facts)
            add("ended", names, self.t("mm.endedFailed" if "failed" in states else "mm.ended", name=names))
        for fact in facts:
            if fact["state"] != "running":
                continue
            name = fact["name"]
            card_at = card_times[name]
            if (fact["progress_at"] or 0) - card_at > QUIET_AFTER:
                add("card_behind", name, self.t("mm.behind", name=name))
            elif (not fact["children"] and now - (fact["updated_at"] or fact["progress_at"] or now) > QUIET_AFTER
                  and now - card_at > QUIET_AFTER):
                add("both_quiet", name, self.t("mm.quiet", name=name))
        return found

    # ---- 读 ----

    def texts(self):
        """页面启动时取当前语言的词条。"""
        return {"lang": self.lang, "texts": texts.CATALOG[self.lang]}

    def spaces(self):
        with self._db(False) as db:
            spaces, homeless = self._board(db)
            out, archived = [], self._archived(db)
            for ident, space in spaces.items():
                if ("space", ident, "") in archived:
                    continue
                space = unarchived(space, ident, archived)
                decisions = [d for c in space["cards"] for d in c["decisions"]] + space["loose"]
                waiting = {f["name"] for c in space["cards"] for f in c["facts"] if f["waiting"]}
                opened = sorted((d for d in decisions if d["status"] == "open"),
                                key=lambda d: (d["session"] not in waiting, d["created_at"]))
                facts = [f for c in space["cards"] if c["state"] != "done" for f in c["facts"]] + space["unassigned"]
                out.append({
                    **{k: space[k] for k in ("name", "intro", "summary", "summary_at", "project_dir", "links", "changed_at",
                                             "seq", "owner", "agent_waiting", "reach", "updated_at", "updated_by")},
                    "messages": sorted(space["done_messages"] + space["loose_messages"], key=lambda m: (m["at"], int(m["id"][1:]))),
                    "pending": ({"id": opened[0]["id"], "task": opened[0]["task"],
                                 "question": opened[0]["question"], "more": len(opened) - 1} if opened else None),
                    "mismatches": sum(m["loud"] for m in space["session_mismatches"]
                                      + [m for c in space["cards"] for m in c["mismatches"]]),
                    "overdue": sum(i["unseen_overdue"] for i in decisions + space["loose_messages"]
                                   + [m for c in space["cards"] for m in c["messages"]]),
                    "pending_count": space["pending_count"],
                    "task_count": sum(1 for c in space["cards"] if c["state"] != "done"),
                    "running": sum(1 for c in space["cards"] if c["display_state"] == "running"),
                    # 整个空间取一个：有在跑的 > 说不清的 > 没人在跑的 > 在等的
                    "activity": next((a for a in ("running", "open", "stalled", "waiting")
                                      if any(c["activity"] == a for c in space["cards"])), ""),
                    "unreadable": len({f["name"] for f in facts if f["state"] == "unreadable"}),
                })
            out.sort(key=lambda s: (not s["pending"], not s["mismatches"], -(s["changed_at"] or 0)))
            return {"lang": self.lang, "spaces": out, "unassigned": homeless, "digest": self._digest_status(db), "archived": self._archived_list(db),
                    "scan": self._scan_status(db), "user": self.user, "link_schemes": list(self.link_schemes),
                    "cursor": self._cursor(db), "now": self.now()}

    def space(self, name):
        with self._db(False) as db:
            space_id = self._space(db, name)["id"]
            archived = self._archived(db)
            value = unarchived(self._board(db)[0][space_id], space_id, archived)
            born = {r["key"]: r["rowid"] for r in db.execute("SELECT rowid,key FROM tasks WHERE space_id=?", (space_id,))}
            groups, queued = self._layout(value["cards"], born)
            return {**{k: v for k, v in value.items() if k not in ("cards", "loose")},
                    "tasks": value["cards"], "groups": groups, "queued": queued, "decisions": value["loose"],
                    "tucked": self._tucked(value), "graph": self._graph(value["cards"]),
                    "archived": ("space", space_id, "") in archived, "cursor": self._cursor(db), "now": self.now()}

    def task(self, space, task):
        with self._db(False) as db:
            space_id = self._space(db, space)["id"]
            self._task(db, space_id, task)
            card = next(c for c in self._board(db)[0][space_id]["cards"] if c["key"] == task)
            if ("task", space_id, task) in self._archived(db):
                card["archived"] = True
            card["decisions"] = [self._decision(db, r["id"]) for r in db.execute(
                "SELECT id FROM decisions WHERE space_id=? AND task=? ORDER BY id", (space_id, task))]
            card["messages"] = [self._message(db, r["id"]) for r in db.execute(
                "SELECT id FROM messages WHERE space_id=? AND task=? ORDER BY id", (space_id, task))]
            card["related_tasks"] = [dict(r) for key in card["related"] for r in db.execute(
                "SELECT key,title,state,waiting_on FROM tasks WHERE space_id=? AND key=?", (space_id, key))]
            card["changes"] = []
            for r in db.execute("SELECT seq,at,by,task,kind,ref,field,old,new,space_id FROM changes"
                                " WHERE space_id=? AND task=? AND kind<>'confirm' ORDER BY seq DESC LIMIT 50",
                                (space_id, task)).fetchall():
                row = dict(r)
                row["text"] = say(db, row, self.user, self.t)
                row.pop("space_id"), row.pop("task")
                card["changes"].append(row)
            return {**card, "space": space, "cursor": self._cursor(db)}

    def brief(self, space=None):
        """现状速览：活任务的短名、标题和待定事项。"""
        with self._db(False) as db:
            only = self._space(db, space)["id"] if space else None
            args = (only, only)
            out = {"tasks": [{k: r[k] for k in r.keys() if k not in ("group", "stage") or r[k]} for r in db.execute(
                'SELECT s.name AS space,t.key,t.title,t."group",t.stage FROM tasks t JOIN spaces s ON s.id=t.space_id'
                " WHERE t.state<>'done' AND (? IS NULL OR s.id=?) ORDER BY s.name,t.key", args)]}
            archived = self._archived_list(db)
            for entry in out["tasks"]:
                if any(a["kind"] == "task" and (a["space"], a["key"]) == (entry["space"], entry["key"]) for a in archived):
                    entry["archived"] = True
            out["decisions"] = []
            for row in db.execute("SELECT id FROM decisions WHERE done_at IS NULL AND (? IS NULL OR space_id=?)"
                                  " ORDER BY id", args).fetchall():
                value = self._decision(db, row["id"])
                out["decisions"].append({k: value[k] for k in ("id", "space", "task", "question", "status_text")})
            spaces, homeless = self._board(db)
            out["ready"] = [{"space": s["name"], "key": c["key"], "title": c["title"]}      # 解开了、还没人动的
                            for ident, s in spaces.items() if only is None or ident == only
                            for c in s["cards"] if c["cleared"] and c["state"] != "paused"]
            lists = [self._review(db, ident, s) for ident, s in spaces.items() if only is None or ident == only]
            merged = {kind: [e for one in lists for e in one[kind]]
                      for kind in ("leads", "answered", "replies", "overdue", "paused", "cleared", "dead")}
            merged["replies"] = batch(merged["replies"])
            out["review"] = ordered(merged)
            for entry in out["review"].get("replies", []):      # 看现状只给开头，全文在取件时给
                entry["outside_text"] = clip(entry["outside_text"], 200)
            out["spaces"] = [{**{k: spaces[r["id"]][k] for k in ("name", "intro", "project_dir", "owner")}} for r in db.execute(
                "SELECT id FROM spaces WHERE (? IS NULL OR id=?) ORDER BY name", args)]
            for entry in out["spaces"]:
                if any(a["kind"] == "space" and a["space"] == entry["name"] for a in archived):
                    entry["archived"] = True
            if space:       # 只在看一个空间时列：哪些 key 用过了
                out["closed"] = [dict(r) for r in db.execute(
                    "SELECT key,title FROM tasks WHERE space_id=? AND state='done' ORDER BY key", (only,))]
            notes = [m for ident, s in spaces.items() if only is None or ident == only
                     for m in s["loose_messages"] + [m for c in s["cards"] for m in c["messages"]]]
            out["messages"] = [{**{k: m[k] for k in ("id", "space", "task", "status_text")}, "text": clip(m["text"], 40)}
                               for m in sorted(notes, key=lambda m: int(m["id"][1:]))]
            out["cursor"] = self._cursor(db)
            out["mismatches"] = self._all_mismatches(db, spaces, homeless, only)
            hints = self._hints(db, spaces, homeless, None if only is None else [only])
            out["hints"] = [{k: h[k] for k in ("space", "session", "hint", "kind", "at")} for h in hints]
            return out

    def _card_checks(self, db, space_id, card):
        """进行中的卡自相矛盾的地方，说给写的人听：(会话, kind, 话)。页面上不加标志。"""
        stage, wait = card["stage"], card["waiting_on"].strip()
        waiting = WAIT_STAGE.match(stage)
        yield from self._wait_checks(card)
        unfinished = (card["waits_for"] and open_waits(card)) or unmet(card)
        if DONE_STAGE.match(stage) and not wait:
            yield "", "stage_done", ("短进度写着做完了，卡却没收口，两样只能留一个："
                                    "做完了写 state=done，没做完就改短进度")
        if BARE_WAIT.match(stage) and not wait and not card["waits"] and not card["waits_for_prs"]:
            yield "", "stage_bare_wait", "短进度只写了在等，没说等什么：写进短进度或 waiting_on"
        if (wait or unfinished) and DOING_STAGE.match(stage) and not waiting:
            yield "", "stale_wait", "短进度写着在做，却还记着在等：不等了就清掉 waiting_on 或 waits_for"
        stopped = "、".join(f["name"] for f in card["facts"] if f["state"] in ("done", "failed") and not f["waiting"])
        if stopped and not any(m["kind"] == "ended" for m in card["mismatches"]):
            yield stopped, "hanging", f"还挂着已停的会话 {stopped}：用 remove_sessions 拿掉，或换成在做的会话"
        prs = card["pr_facts"]
        if prs and not wait and not waiting and not card["waits"] and not card["pr_waits"] and all(p["state"] in ("merged", "closed") for p in prs):
            # 合了之后又写过这张卡，就当写的人知道了：后面还有下一个 PR 的任务不追着催
            ended = db.execute("SELECT MAX(at) FROM changes WHERE space_id=? AND task=? AND kind='pr'"
                               " AND (new LIKE 'merged%' OR new LIKE 'closed%')"    # 合了之后只是 CI 变了不算
                               " AND old NOT LIKE 'merged%' AND old NOT LIKE 'closed%'", (space_id, card["key"])).fetchone()[0]
            if ended and ended > card["updated_at"]:
                yield "", "prs_merged", "PR 都合了或关了，之后这张卡没写过：做完写 state=done，还有下一步就写下一步"

    def _wait_checks(self, card):
        """等的事有结果了，或认不出在等哪件。排着队的卡也查。"""
        stale = f"（短进度还写着“{card['stage']}”）" if WAIT_STAGE.match(card["stage"]) else ""
        kept = "；waiting_on 里的外部事项还在就留着" if card["waiting_on"].strip() else ""
        titles = [f"「{w['title']}」" for w in card["waits"]]
        if card["waits_for_prs"]:
            if not unmet(card) and not card["unknown"] and all(w["done"] for w in card["waits"]):
                done = "、".join(titles + [f"{pr_name(p['url'])} 已合入" for p in card["pr_waits"]])
                yield "", "waits_done", (f"等的都到了（{done}）：用 remove_waits_for_prs、remove_waits_for 拿掉，"
                                         f"短进度改成现在在做什么{stale}{kept}")
        elif card["ready"]:
            yield "", "waits_done", (f"前置都收口了（{'、'.join(titles)}）：用 remove_waits_for 拿掉，短进度改成现在在做什么{stale}{kept}")
        elif card["passed"]:
            yield "", "waits_done", (f"文字里等的已经有结果（{'、'.join(card['passed'])}）：改短进度和 waiting_on；"
                                     "还在等板上的任务就用 waits_for 写")
        closed = [pr_name(p["url"]) for p in card["pr_waits"] if p["state"] == "closed"]
        if closed:
            yield "", "wait_closed", f"等的 PR {'、'.join(closed)} 关掉了、没合：重看还等不等"
        for title in card["stuck"]:
            yield "", "wait_stuck", f"前置「{title}」的 PR 都合了，卡还没收口：让负责它的收口，不然这里一直被挡着"
        # 在等合入却写成了话：挪进字段才会自己解开
        if card["named"] and MERGE_WAIT.search(card["waiting_on"]) and not card["passed"] and not card["unknown"]:
            yield "", "wait_move", (f"waiting_on 里点名了 PR（{'、'.join(map(pr_name, dict.fromkeys(card['named'])))}）：记到 waits_for_prs、"
                                    "从话里拿掉，合入后会自己解开")
        if card["unknown"]:
            yield "", "wait_unknown", (f"认不出在等哪件（{'、'.join(card['unknown'])}）：板上的任务用 waits_for 填它的 key，"
                                       "并改掉原来的说法；外部的事在 waiting_on 里写清是谁、什么事")

    def _all_mismatches(self, db, spaces, homeless, only=None):
        """现状速览用：页面上只做成小标志的也要让 agent 看到。含读不到的会话，每个会话同一种只列一条。"""
        found = {}

        def add(space, item, tasks):
            entry = found.setdefault((space, item["session"], item["kind"], item["text"]), {
                "space": space, "tasks": [], **{k: item[k] for k in ("session", "kind", "loud", "text")}})
            entry["tasks"] += [key for key in tasks if key not in entry["tasks"]]

        def unreadable(space, fact, tasks):
            if fact["state"] == "unreadable":
                add(space, {"session": fact["name"], "kind": "unreadable", "loud": False,
                            "text": f"会话 {fact['name']} 读不到：{fact['error']}"}, tasks)

        for ident, space in spaces.items():
            if only is not None and ident != only:
                continue
            for item in space["session_mismatches"]:
                add(space["name"], item, [t["key"] for t in item["tasks"]])
            for card in space["cards"]:
                for item in card["mismatches"]:
                    if item["kind"] == "ended":
                        item = {**item, "text": item["text"] + "：做完就收口；还要做就换个会话，或用 remove_sessions 拿掉"}
                    add(space["name"], item, [card["key"]])
                checks = (self._card_checks(db, ident, card) if card["state"] == "active"
                          else self._wait_checks(card) if card["state"] in ("planned", "paused") else [])
                for session, kind, text in checks:
                    add(space["name"], {"session": session, "kind": kind, "loud": False, "text": text}, [card["key"]])
                for fact in card["facts"] if card["state"] == "active" else []:
                    unreadable(space["name"], fact, [card["key"]])
            idle = [c["key"] for c in space["cards"]
                    if c["display_state"] == "running" and not c["sessions"]
                    and not c["decisions"] and self.now() - c["updated_at"] > IDLE_AFTER]
            if idle:        # 一个空间一条
                add(space["name"], {"session": "", "kind": "card_idle", "loud": False,
                                    "text": f"{len(idle)} 张进行中的卡超过 4 小时没更新，也没绑会话"}, idle)
            for fact in space["unassigned"]:
                unreadable(space["name"], fact, [])
        for fact in homeless if only is None else []:
            for item in fact["mismatches"]:
                add("", item, [])
            unreadable("", fact, [])
        return list(found.values())

    def _cursor(self, db):
        return db.execute("SELECT COALESCE(MAX(seq),0) FROM changes").fetchone()[0]

    def _wrote(self, db, mark):
        """这次写事务记的变化：[seq, kind, ref, field]。写事务独占，mark 之后的序号都是自己的。"""
        return [list(r) for r in db.execute("SELECT seq,kind,ref,field FROM changes WHERE seq>? ORDER BY seq", (mark,))]

    def changes(self, since=0):
        with self._db(False) as db:
            rows = [dict(r) for r in db.execute(
                "SELECT c.seq,c.at,c.by,s.name AS space,c.task,c.kind,c.ref,c.field,c.old,c.new,c.space_id"
                " FROM changes c LEFT JOIN spaces s ON s.id=c.space_id WHERE c.seq>? ORDER BY c.seq LIMIT 500",
                (int(since),))]
            for row in rows:
                row["text"] = say(db, row, self.user, self.t)
                row.pop("space_id")
            return {"changes": rows, "cursor": rows[-1]["seq"] if rows else int(since)}

    def watched(self):
        """上报方要继续读的会话名：bound 绑在未收口任务上或是空间负责人，alive 上次读到时还活着（结束了要报一次）。"""
        with self._db(False) as db:
            bound = {n for r in db.execute("SELECT sessions FROM tasks WHERE state<>'done'")
                     for n in json.loads(r["sessions"])}
            # 负责人结束了要知道，所以认领后哪怕早就没动静也要读
            bound |= {r["session"] for r in db.execute("SELECT session FROM owners")}
            alive = set()
            for row in db.execute("SELECT name FROM sessions").fetchall():
                state, question = self._last_read(db, row["name"])
                if state == "running" or is_waiting(state, question):
                    alive.add(row["name"])
            return {"bound": sorted(bound), "alive": sorted(alive)}

    def prs(self):
        """prs：每轮要刷新的（未收口任务的）；unread：绑了还没读过的，含收口任务的。"""
        with self._db(False) as db:
            rows = [(r["state"], json.loads(r["prs"]) + json.loads(r["waits_for_prs"]))
                    for r in db.execute("SELECT state,prs,waits_for_prs FROM tasks")]
            read = {r["url"] for r in db.execute("SELECT url FROM prs")}
            named = {u for s in self._board(db)[0].values() for c in s["cards"] for u in c["pr_refs"]}
            return {"prs": sorted(named | {u for state, urls in rows if state != "done" for u in urls}),
                    "unread": sorted({u for _, urls in rows for u in urls} - read)}
