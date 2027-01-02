"""核心、服务、MCP、tb 的测试。只用临时数据库，不依赖任何适配层。"""
import json
import os
import queue
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parent.parent / "src" / "heimdl"
sys.path.insert(0, str(APP))

import client                       # noqa: E402
import mcp_server                   # noqa: E402
from core import Store              # noqa: E402
from server import make_server      # noqa: E402
import texts                        # noqa: E402
texts.DEFAULT_LANG = "zh"         # 这些测试断言的是中文那一套；英文的在 test_texts.py

ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
ENV.pop("TB_BY", None)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "board.db"


class Rules(Base):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("proxy", "甲", intro="一摊事", tasks=[{"key": "t1", "title": "任务一", "sessions": ["s1"]}])

    def session(self, state, question="", name="s1", **more):
        fact = {"name": name, "state": state, "question": question, "updated_at": self.clock.t, **more}
        return self.store.report_sessions("adapter", [fact])["sessions"][0]

    def card(self, key="t1"):
        return next(c for c in self.store.space("甲")["tasks"] if c["key"] == key)

    def kinds(self, key="t1"):
        """和这张卡有关的对不上：卡自己的，加上它绑的会话的。"""
        view = self.store.space("甲")
        card = next(c for c in view["tasks"] if c["key"] == key)
        return [m["kind"] for m in card["mismatches"]] + [
            m["kind"] for m in view["session_mismatches"] if key in [t["key"] for t in m["tasks"]]]

    def test_intro_required_and_limited(self):
        with self.assertRaises(ValueError):
            self.store.update("proxy", "乙")
        with self.assertRaises(ValueError):
            self.store.update("proxy", "乙", intro="字" * 101)
        self.assertEqual(self.store.update("proxy", "乙", intro="字" * 100)["space"]["intro"], "字" * 100)

    def test_bad_item_rolls_back_whole_request_and_unknown_field_is_refused(self):
        with self.assertRaises(ValueError):
            self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "改了"}, {"key": "t2", "staus": "x"}])
        self.assertEqual(self.card()["status"], "")
        with self.assertRaises(ValueError):     # 新建不带标题：多半是短名打错了
            self.store.update("proxy", "甲", tasks=[{"key": "typo", "status": "x"}])

    def test_write_returns_stored_value_and_change_has_writer(self):
        stored = self.store.update("worker", "甲", tasks=[{"key": "t1", "status": "做到一半"}])["tasks"][0]
        self.assertEqual((stored["status"], stored["updated_by"], stored["title"]), ("做到一半", "worker", "任务一"))
        last = self.store.changes()["changes"][-1]
        self.assertEqual((last["by"], last["field"], last["new"], last["at"]), ("worker", "status", "做到一半", self.clock.t))
        cursor = self.store.changes()["cursor"]
        self.store.update("proxy", "甲", summary="到这了")
        self.assertEqual([c["field"] for c in self.store.changes(cursor)["changes"]], ["summary"])

    def test_three_states_of_an_answer(self):
        ident = self.store.ask("proxy", "甲", "选哪个？", task="t1", options=["A", "B"])["id"]
        self.assertEqual(self.card()["decisions"][0]["status"], "open")
        saved = self.store.answer("user", ident, choice="B", note="  先别发版，原话。\n")
        self.assertEqual((saved["status"], saved["unseen_overdue"]), ("saved", False))
        self.clock.t += 61
        late = self.card()["decisions"][0]
        self.assertTrue(late["unseen_overdue"])
        self.assertIn(ident, late["copy_text"])
        got = self.store.inbox("proxy")["decisions"][0]
        self.assertEqual((got["status"], got["choice"], got["note"]), ("seen", "B", "  先别发版，原话。\n"))
        self.assertEqual(self.store.inbox("proxy", new_only=True)["decisions"], [])
        self.assertEqual(len(self.store.inbox("proxy")["decisions"]), 1)     # 没处理完，换会话后还取得到
        done = self.store.done("proxy", ident, "已按 B 做")
        self.assertEqual((done["status"], done["result"]), ("processed", "已按 B 做"))
        self.assertEqual(self.store.inbox("proxy")["decisions"], [])
        detail = self.store.task("甲", "t1")["decisions"][0]
        self.assertEqual(detail["note"], "  先别发版，原话。\n")

    def test_answer_is_not_overwritten_and_chat_answer_keeps_words(self):
        ident = self.store.ask("proxy", "甲", "？", task="t1")["id"]
        closed = self.store.answer("proxy", ident, note="就按你说的", via="chat", result="已记下并执行")
        self.assertEqual((closed["status"], closed["note"], closed["via"]), ("processed", "就按你说的", "chat"))
        with self.assertRaises(ValueError):
            self.store.answer("user", ident, choice="A")
        button = self.store.ask("proxy", "甲", "又一个？", task="t1")["id"]
        self.store.answer("user", button, via="chat")        # 页面上的“已在聊天里答复”
        self.assertEqual([d["id"] for d in self.store.inbox("proxy", new_only=True)["decisions"]], [button])
        with self.assertRaises(ValueError):
            self.store.answer("proxy", self.store.ask("proxy", "甲", "3？")["id"], via="chat")
        filled = self.store.answer("proxy", button, note="聊天里的原话", via="chat", result="照办")
        self.assertEqual((filled["note"], filled["answered_by"], filled["status"]),
                         ("聊天里的原话", "user", "processed"))
        with self.assertRaises(ValueError):
            self.store.answer("proxy", button, note="再改", via="chat")

    def test_answer_can_be_amended_until_processed(self):
        ident = self.store.ask("proxy", "甲", "选哪个？", task="t1")["id"]
        self.store.answer("user", ident, choice="A", note="先这样")
        self.store.inbox("proxy")
        self.clock.t += 5
        same = self.store.answer("user", ident, choice="A")          # 连点两下
        self.assertEqual((same["status"], same["revised"]), ("seen", 0))
        more = self.store.answer("user", ident, note="周一再发")
        self.assertEqual((more["choice"], more["note"], more["status"], more["revised"]),
                         ("A", "先这样\n周一再发", "saved", 1))
        self.assertEqual(self.store.answer("user", ident, note="周一再发")["revised"], 1)
        self.assertEqual([d["id"] for d in self.store.inbox("proxy", new_only=True)["decisions"]], [ident])
        changed = self.store.answer("user", ident, choice="B")
        self.assertEqual((changed["choice"], changed["note"], changed["status"]), ("B", "", "saved"))
        log = [c for c in self.store.task("甲", "t1")["changes"] if c["field"] == "reanswered"]
        self.assertEqual((log[0]["old"], log[0]["new"]), ("A 先这样\n周一再发", "B"))     # 前一次原话还在
        with self.assertRaisesRegex(ValueError, "改过答复"):          # 按旧版回填会被挡住
            self.store.done("proxy", ident, "按 A 做了")
        self.assertEqual(self.store.done("proxy", ident, "按 B 做了", revised=2)["status"], "processed")
        with self.assertRaisesRegex(ValueError, "不能再改"):
            self.store.answer("user", ident, note="还想补")

    def test_amended_answer_restarts_the_reply_clock(self):
        self.session("waiting", "合不合？")
        ident = self.store.ask("proxy", "甲", "合并", task="t1", session="s1")["id"]
        self.store.answer("user", ident, choice="合")
        self.clock.t += 601
        self.session("waiting", "合不合？", updated_at=self.clock.t - 700)
        self.assertEqual(self.kinds(), ["maybe_lost"])
        self.store.answer("user", ident, note="听到没")
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), ([], "已答复，等会话刷新"))

    def test_space_list_counts(self):
        self.store.update("proxy", "甲", tasks=[
            {"key": "t2", "title": "等人的", "sessions": ["s2", "s3"], "waiting_on": "上游"},
            {"key": "t3", "title": "停着", "state": "paused"},
            {"key": "t4", "title": "收口的", "state": "done", "sessions": ["s4"]}])
        for name, state in (("s1", "done"), ("s2", "waiting"), ("s3", "running"), ("s4", "running")):
            self.session(state, name=name)
        answered = self.store.ask("proxy", "甲", "一", task="t1")["id"]
        self.store.ask("proxy", "甲", "二", task="t1")
        self.store.ask("proxy", "甲", "三")
        self.store.answer("user", answered, choice="好")
        home = self.store.spaces()["spaces"][0]
        self.assertEqual((home["pending_count"], home["pending"]["more"], home["task_count"], home["running"]),
                         (2, 1, 3, 0))     # running 按 display_state：t1 绑的会话已停、t2 在等、t3 暂停、t4 收口都不算

    def test_done_needs_answer_unless_withdrawn(self):
        ident = self.store.ask("proxy", "甲", "？")["id"]
        with self.assertRaises(ValueError):
            self.store.done("proxy", ident, "算了")
        self.assertEqual(self.store.done("proxy", ident, "问题作废", withdraw=True)["status"], "withdrawn")

    def test_owner_message_states(self):
        ident = self.store.message("user", "甲", "先别合", task="t1")["id"]
        self.store.message("proxy", "甲", "好的")
        got = self.store.inbox("proxy", "甲", new_only=True)["messages"]
        self.assertEqual([(m["id"], m["status"]) for m in got], [(ident, "seen")])
        self.assertEqual(self.store.done("proxy", ident, "没合")["status"], "processed")

    def test_waiting_without_decision_is_reported(self):
        self.session("waiting", "清缓存后告诉我")
        self.assertEqual(self.kinds(), ["waiting_unasked"])
        self.store.ask("proxy", "甲", "清缓存了吗", task="t1", session="s1")
        self.assertEqual(self.kinds(), [])

    def test_running_session_with_question_counts_as_waiting(self):
        fact = self.session("running", "#8 等你手动合并")
        self.assertEqual((fact["state"], fact["question"], fact["waiting"]), ("running", "#8 等你手动合并", True))
        self.assertEqual(self.kinds(), ["waiting_unasked"])
        home = self.store.spaces()["spaces"][0]
        self.assertEqual((home["mismatches"], home["running"]), (0, 1))     # 还没挂满时限，不计数
        self.session("running", "等你确认", name="loose")
        self.assertEqual([m["kind"] for m in self.store.spaces()["unassigned"][0]["mismatches"]],
                         ["unattached", "waiting_unasked"])

    def test_working_session_question_flickering_does_not_repeat(self):
        self.session("running", "#8 等你手动合并")
        ident = self.store.ask("proxy", "甲", "合 #8 吗", task="t1", session="s1")["id"]
        self.assertEqual(self.store.answer("user", ident, choice="合")["asked"], {"s1": "#8 等你手动合并"})
        self.session("running")                         # 摘要换成了别的进度
        self.session("running", "#8 等你手动合并")
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), ([], "已答复，等会话刷新"))
        self.session("waiting", "#8 等你手动合并")       # 停下来了，还是这句
        self.session("running")                         # 停过又走了：同一句再出现算新的
        self.session("running", "#8 等你手动合并")
        self.assertEqual(self.kinds(), ["waiting_unasked"])

    def test_open_decision_covers_only_the_question_it_recorded(self):
        self.session("waiting", "合不合？")
        ident = self.store.ask("proxy", "甲", "合并", task="t1", session="s1")["id"]
        self.assertEqual(self.kinds(), [])
        self.session("waiting", "要不要删库？")           # 原来那件还没答，问句换了
        self.assertEqual(self.kinds(), ["waiting_unasked"])
        self.assertEqual(self.store.answer("user", ident, choice="合")["asked"], {})   # 答旧的盖不住新的
        self.assertEqual(self.kinds(), ["waiting_unasked"])

    def test_decision_without_session_covers_nothing(self):
        self.session("waiting", "合不合？")
        ident = self.store.ask("proxy", "甲", "别的事", task="t1")["id"]
        self.assertEqual(self.kinds(), ["waiting_unasked"])
        self.store.answer("user", ident, choice="好")
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), (["waiting_unasked"], ""))

    def test_old_question_not_repeated_then_maybe_lost_then_new_question(self):
        self.session("waiting", "A 还是 B？")
        ident = self.store.ask("proxy", "甲", "A 还是 B", task="t1", session="s1")["id"]
        self.clock.t += 5
        self.assertEqual(self.store.answer("user", ident, choice="A")["asked"], {"s1": "A 还是 B？"})
        self.store.done("proxy", ident, "已转达")
        self.session("waiting", "A 还是 B？", updated_at=self.clock.t - 5)   # 状态文件还没刷新
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), ([], "已答复，等会话刷新"))
        self.assertEqual(self.store.spaces()["spaces"][0]["mismatches"], 0)
        self.clock.t += 601
        self.session("waiting", "A 还是 B？", updated_at=self.clock.t - 606)
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), (["maybe_lost"], "可能没收到"))
        self.assertEqual(self.store.spaces()["spaces"][0]["mismatches"], 1)     # 首页能看到
        self.session("waiting", "那 C 呢？")
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), (["waiting_unasked"], ""))

    def test_same_words_asked_again_after_moving_on_is_new(self):
        self.session("waiting", "清好了告诉我")
        ident = self.store.ask("proxy", "甲", "清缓存", task="t1", session="s1")["id"]
        self.store.answer("user", ident, note="清好了")
        self.store.done("proxy", ident, "已转达")
        self.session("unreadable")                  # 一次读不到不抹掉“已答复”
        self.session("waiting", "清好了告诉我")
        self.assertEqual(self.kinds(), [])
        self.session("running")
        self.session("waiting", "清好了告诉我")
        self.assertEqual(self.kinds(), ["waiting_unasked"])

    def test_ended_but_card_active(self):
        self.session("done")
        self.assertEqual(self.kinds(), ["ended"])
        self.session("failed")
        self.assertIn("失败", self.card()["mismatches"][0]["text"])
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "sessions": ["s1", "s2"]}])
        self.session("running", name="s2")
        self.assertNotIn("ended", self.kinds())

    def test_unattached_session_listed(self):
        self.store.claim("proxy", "stray", "甲")
        self.session("running", name="stray")
        view = self.store.space("甲")
        self.assertEqual([(u["name"], u["mismatches"][0]["kind"]) for u in view["unassigned"]], [("stray", "unattached")])
        self.session("done", name="stray")
        self.assertEqual(self.store.space("甲")["unassigned"], [])
        self.session("running", name="nowhere")
        self.assertEqual([u["name"] for u in self.store.spaces()["unassigned"]], ["nowhere"])

    def take(self, **more):
        found = self.store.inbox("agent", "甲", **more)
        return [(d["status"], d["seen_by"]) for d in found["decisions"]], found["read_only"]

    def answered(self):
        ident = self.store.ask("proxy", "甲", "？", task="t1")["id"]
        self.store.answer("user", ident, choice="好")
        return ident

    def test_only_the_space_owner_marks_seen(self):
        self.store.claim("x", "boss", "甲")
        self.answered()
        self.assertEqual(self.take(session="ctl-a"), ([("saved", None)], {"甲": "boss"}))
        self.assertEqual(self.take(), ([("saved", None)], {"甲": "boss"}))       # 没报登记名也只是读
        self.assertEqual(len(self.take(session="boss", new_only=True)[0]), 1)   # 别人读过，负责人照样等得到
        self.assertEqual(self.take(session="boss"), ([("seen", "boss")], {}))
        self.assertEqual(self.card()["decisions"][0]["status_text"], "agent 已看到（boss）")
        self.assertEqual(self.store.spaces()["spaces"][0]["owner"], "boss")

    def test_unclaimed_space_counts_any_agent_and_latest_claim_wins(self):
        self.answered()
        self.assertEqual(self.take(), ([("seen", "agent")], {}))
        self.store.claim("x", "old", "甲")
        self.clock.t += 1
        self.store.claim("x", "new", "甲")
        self.assertEqual(self.store.spaces()["spaces"][0]["owner"], "new")
        self.store.message("user", "甲", "话")
        self.assertEqual(self.store.inbox("a", "甲", session="old")["messages"][0]["status"], "saved")
        self.assertEqual(self.store.inbox("a", "甲", session="new")["messages"][0]["status"], "seen")

    def test_chat_words_from_non_owner_leave_it_unseen(self):
        self.store.claim("x", "boss", "甲")
        ident = self.store.ask("proxy", "甲", "？", task="t1")["id"]
        self.assertEqual(self.store.answer("a", ident, note="行", via="chat", session="ctl-a")["status"], "saved")

    def ask_s1(self):
        return self.store.ask("proxy", "甲", "合并吗", task="t1", session="s1")["id"]

    def decision(self, ident):
        return next(d for d in self.store.task("甲", "t1")["decisions"] if d["id"] == ident)

    def test_decision_filed_before_question_is_read_takes_the_first_one_only(self):
        ident = self.ask_s1()                           # 会话还从没上报过
        self.session("running")                         # 读到了，但还没有问句
        self.assertEqual(self.decision(ident)["asking"], "")
        self.session("waiting", "合不合？")
        self.assertEqual((self.kinds(), self.decision(ident)["asking"]), ([], "合不合？"))
        self.session("waiting", "要不要删库？")
        self.assertEqual((self.kinds(), self.decision(ident)["asking"]), (["waiting_unasked"], "合不合？"))

    def test_answered_before_question_is_read(self):
        ident = self.ask_s1()
        written = self.clock.t
        self.clock.t += 5
        self.store.answer("user", ident, choice="合")
        self.store.done("proxy", ident, "已转达")        # 处理得比下一轮读取还快
        self.clock.t += 5
        self.session("waiting", "合不合？", updated_at=written)
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), ([], "已答复，等会话刷新"))
        self.assertEqual(self.decision(ident)["asked"], {"s1": "合不合？"})

    def test_question_written_after_the_answer_is_not_covered(self):
        ident = self.ask_s1()
        self.store.answer("user", ident, choice="合")
        self.clock.t += 60
        self.session("waiting", "另一件事？")
        self.assertEqual((self.kinds(), self.card()["facts"][0]["reply"]), (["waiting_unasked"], ""))

    def test_ended_owner_leaves_the_space_unattended(self):
        self.store.claim("x", "boss", "甲")
        owner = lambda: self.store.spaces()["spaces"][0]["owner"]
        self.assertEqual(owner(), "boss")               # 没有会话事实：仍算有人负责
        self.answered()
        self.assertEqual(self.take(), ([("saved", None)], {"甲": "boss"}))
        for state in ("running", "waiting", "unreadable"):
            self.session(state, name="boss")
            self.assertEqual(owner(), "boss", state)
        self.session("failed", name="boss")
        self.assertEqual(owner(), "")
        self.session("running", name="boss")            # 被续上了
        self.assertEqual(owner(), "boss")
        self.session("done", name="boss")
        self.session("unreadable", name="boss")
        self.clock.t += 400                             # 结束后不再上报，事实过期
        self.assertEqual(owner(), "")
        self.assertEqual(self.take(), ([("seen", "agent")], {}))

    def test_owner_with_live_wait_is_on_duty_whatever_the_fact_says(self):
        self.store.claim("x", "boss", "甲")
        owner = lambda: next(s for s in self.store.spaces()["spaces"] if s["name"] == "甲")["owner"]
        self.answered()
        for state in ("done", "failed"):
            self.session(state, name="boss")
            self.store.heartbeat("boss", "甲", session="boss")
            self.assertEqual(owner(), "boss", state)
        self.assertEqual(self.take(), ([("saved", None)], {"甲": "boss"}))
        self.clock.t += 31                              # 心跳过期，按会话事实判断
        self.session("done", name="boss")
        self.assertEqual(owner(), "")
        self.assertEqual(self.take(), ([("seen", "agent")], {}))

    def test_someone_else_waiting_does_not_keep_the_owner_on_duty(self):
        self.store.update("proxy", "乙", intro="另一摊")
        self.store.claim("x", "boss", "甲")
        self.session("done", name="boss")
        self.store.heartbeat("ctl-a", "甲", session="ctl-a")     # 别的会话在等
        self.store.heartbeat("boss", "甲")                     # 只是写入者名字相同
        self.store.heartbeat("boss", "乙", session="boss")     # 等的是别的空间
        self.answered()
        self.assertEqual(self.take(), ([("seen", "agent")], {}))

    def test_expired_running_owner_still_owns(self):
        self.store.claim("x", "boss", "甲")
        self.session("running", name="boss")
        self.clock.t += 86400
        self.assertEqual(self.store.spaces()["spaces"][0]["owner"], "boss")
        self.assertIn("boss", self.store.watched()["bound"])

    def test_add_and_remove_single_list_items(self):
        def write(**item):
            return self.store.update("proxy", "甲", tasks=[{"key": "t1", **item}])["tasks"][0]

        self.assertEqual(write(add_sessions=["s2", "s1", "s2"])["sessions"], ["s1", "s2"])
        self.assertEqual(write(remove_sessions=["s1", "没有的"])["sessions"], ["s2"])
        card = write(add_prs=["u1", "u2"], remove_related=["x"], add_related=["t0"])
        self.assertEqual((card["prs"], card["related"]), (["u1", "u2"], ["t0"]))
        self.assertEqual(write(remove_prs=["u1"])["prs"], ["u2"])
        with self.assertRaises(ValueError):
            write(add_prs="u3")
        new = self.store.update("proxy", "甲", tasks=[{"key": "t9", "title": "九", "add_sessions": ["s9"]}])
        self.assertEqual(new["tasks"][0]["sessions"], ["s9"])

    def test_unassigned_drops_stale_discovered_but_keeps_registered_as_unreadable(self):
        self.session("running", name="found", discovered=True)
        self.session("running", name="registered")
        self.store.report_sessions("adapter", [{"name": "ended", "state": "done", "discovered": True}])
        self.assertEqual(self.store.changes()["changes"][-1]["ref"], "registered")   # 第一次见就结束的不记
        names = lambda: sorted((u["name"], u["state"]) for u in self.store.spaces()["unassigned"])
        self.assertEqual(names(), [("found", "running"), ("registered", "running")])
        self.clock.t += 301
        self.assertEqual(names(), [("registered", "unreadable")])
        self.clock.t += 86400
        self.assertEqual(names(), [])

    def test_watched_names_bound_and_alive_sessions(self):
        self.session("running", name="live")
        self.session("done", name="over")
        self.session("unreadable", name="live")
        self.assertEqual(self.store.watched(), {"bound": ["s1"], "alive": ["live"]})

    def owners(self):
        return {s["name"]: s["owner"] for s in self.store.spaces()["spaces"]}

    def two_spaces(self):
        self.store.update("proxy", "乙", intro="另一摊")
        for space in ("甲", "乙"):
            self.store.claim("x", "boss", space)

    def test_one_session_owns_several_spaces_one_owner_each(self):
        self.two_spaces()
        self.assertEqual(self.owners(), {"甲": "boss", "乙": "boss"})
        self.assertEqual(self.store.watched()["bound"], ["boss", "s1"])
        self.store.claim("x", "other", "乙")                    # 一个空间仍只有最近认领的那个
        self.assertEqual(self.owners(), {"甲": "boss", "乙": "other"})
        with self.assertRaisesRegex(ValueError, "现在是 other"):
            self.store.release("x", "boss", "乙")
        released = self.store.release("x", "other", "乙")
        self.assertEqual([row[1:] for row in released.pop("wrote")], [["claim", "other", "space"]])
        self.assertEqual(released, {"session": "other", "space": "乙", "released": True})
        self.assertEqual(self.owners(), {"甲": "boss", "乙": ""})     # 不退回给上一任
        with self.assertRaisesRegex(ValueError, "没人认领"):
            self.store.release("x", "other", "乙")

    def test_beat_without_space_covers_every_owned_space(self):
        self.two_spaces()
        self.store.update("proxy", "丙", intro="没人管")
        self.session("done", name="boss")
        self.assertEqual(self.owners(), {"甲": "", "乙": "", "丙": ""})
        self.store.heartbeat("boss", session="boss")
        self.assertEqual(self.owners(), {"甲": "boss", "乙": "boss", "丙": ""})
        self.assertEqual({s["name"]: s["agent_waiting"] for s in self.store.spaces()["spaces"]},
                         {"甲": True, "乙": True, "丙": False})
        for name in ("甲", "乙", "丙"):
            self.store.message("user", name, f"给{name}")
        mine = self.store.inbox("boss", session="boss", new_only=True, mine=True)["messages"]
        self.assertEqual([m["space"] for m in mine], ["甲", "乙"])
        for bad in ({"session": "nobody"}, {}):
            with self.assertRaises(ValueError):
                self.store.heartbeat("x", **bad)
            with self.assertRaises(ValueError):
                self.store.inbox("x", mine=True, **bad)

    def test_session_owning_several_spaces_is_not_placed_by_claim(self):
        self.store.claim("x", "stray", "甲")
        self.session("running", name="stray")
        self.assertEqual([u["name"] for u in self.store.space("甲")["unassigned"]], ["stray"])
        self.store.update("proxy", "乙", intro="另一摊")
        self.store.claim("x", "stray", "乙")
        self.assertEqual([u["name"] for u in self.store.spaces()["unassigned"]], ["stray"])

    def three_cards(self):
        for key in ("t2", "t3"):
            self.clock.t += 1
            self.store.update("proxy", "甲", tasks=[{"key": key, "title": key, "sessions": ["s1"]}])

    def flagged(self):
        """(会话级, 各卡自己的)"""
        view = self.store.space("甲")
        return ([(m["kind"], m["session"], sorted(t["key"] for t in m["tasks"])) for m in view["session_mismatches"]],
                {c["key"]: [m["kind"] for m in c["mismatches"]] for c in view["tasks"] if c["mismatches"]})

    def home_count(self):
        """对不上一共几条（合并过的算一条）。首页只数醒目的那部分，见 Quiet。"""
        view = self.store.space("甲")
        return len(view["session_mismatches"]) + sum(len(c["mismatches"]) for c in view["tasks"])

    def test_same_question_is_one_space_level_item(self):
        self.three_cards()
        self.session("waiting", "合不合？")
        self.assertEqual(self.flagged(), ([("waiting_unasked", "s1", ["t1", "t2", "t3"])], {}))
        self.assertEqual(self.store.space("甲")["session_mismatches"][0]["tasks"][0].keys(), {"key", "title"})
        self.assertEqual(self.home_count(), 1)
        self.assertEqual(self.card("t1")["facts"][0]["question"], "合不合？")      # 事实每张卡照旧
        self.store.ask("proxy", "甲", "合并吗", task="t2", session="s1")     # 任何一张卡盖住了就没有了
        self.assertEqual((self.flagged(), self.home_count()), (([], {}), 0))

    def test_session_level_and_card_level_add_up(self):
        self.three_cards()
        self.session("waiting", "合不合？")
        ident = self.store.ask("proxy", "甲", "合并吗", task="t1", session="s1")["id"]
        self.store.answer("user", ident, choice="合")
        self.clock.t += 601
        self.session("waiting", "合不合？", updated_at=self.clock.t - 700)
        self.assertEqual(self.flagged(), ([("maybe_lost", "s1", ["t1", "t2", "t3"])], {}))
        self.session("done")                                    # “已经结束”是每张卡各自的事
        self.assertEqual(self.flagged(), ([], {key: ["ended"] for key in ("t1", "t2", "t3")}))
        self.assertEqual(self.home_count(), 3)
        self.session("waiting", "甲问", name="stray", cwd="")
        self.store.claim("x", "stray", "甲")
        self.assertEqual(self.flagged()[0], [("unattached", "stray", []), ("waiting_unasked", "stray", [])])
        self.assertEqual(self.home_count(), 5)

    def test_session_level_does_not_reorder_cards(self):
        self.session("waiting", "合不合？")                # t1 绑的会话有一处会话级对不上
        for key in ("t2", "t3"):
            self.clock.t += 1
            self.store.update("proxy", "甲", tasks=[{"key": key, "title": key}])
        self.assertEqual(self.home_count(), 1)
        self.assertEqual([c["key"] for c in self.store.space("甲")["tasks"]], ["t1", "t2", "t3"])

    def test_seq_moves_only_for_what_he_cares_about(self):
        def seqs():
            return self.card()["seq"], self.store.spaces()["spaces"][0]["seq"]

        def moved(action):
            before = seqs()
            action()
            after = seqs()
            return after[0] > before[0], after[1] > before[1]

        def write(by="proxy", **item):
            return lambda: self.store.update(by, "甲", tasks=[{"key": "t1", **item}])

        for item in ({"status": "a"}, {"next": "b"}, {"waiting_on": "c"}, {"state": "paused"}, {"stage": "最后一轮审阅"}):
            self.assertEqual(moved(write(**item)), (True, True), item)
        ident = []
        self.assertEqual(moved(lambda: ident.append(self.store.ask("proxy", "甲", "？", task="t1")["id"])), (True, True))
        self.assertEqual(moved(lambda: self.store.answer("user", ident[0], choice="好")), (False, False))
        self.assertEqual(moved(lambda: self.store.inbox("proxy")), (False, False))          # 只是看到
        self.assertEqual(moved(lambda: self.store.done("proxy", ident[0], "办了")), (True, True))
        note = []
        self.assertEqual(moved(lambda: note.append(self.store.message("user", "甲", "话", task="t1")["id"])), (False, False))
        self.assertEqual(moved(lambda: self.store.done("proxy", note[0], "回了")), (True, True))
        self.assertEqual(moved(lambda: self.store.message("proxy", "甲", "进展", task="t1")), (True, True))
        self.assertEqual(moved(lambda: self.store.update("proxy", "甲", summary="整体")), (False, True))
        quiet = [write(status="a"), write(title="换个名"), write(add_sessions=["s2"]), write(add_prs=["u"]),
                 write("user", status="他改的"), lambda: self.session("waiting", "？？"),
                 lambda: self.store.report_prs("gh", [{"url": "u", "state": "open"}]), self.digest,
                 lambda: self.store.claim("p", "boss", "甲"), lambda: self.store.heartbeat("boss", "甲", session="boss"),
                 lambda: self.store.settings("user", digest_interval=60)]
        for number, action in enumerate(quiet):
            self.assertEqual(moved(action), (False, False), number)

    def test_done_cards_last_and_pending_first(self):
        def make(key, state):
            self.clock.t += 1
            self.store.update("proxy", "甲", tasks=[{"key": key, "title": key, "state": state}])

        for key, state in (("done-old", "done"), ("paused-ask", "paused"), ("done-ask", "done")):
            make(key, state)
        self.clock.t += 86401
        make("done-new", "done")
        make("paused", "paused")
        make("busy", "active")
        for key in ("paused-ask", "done-ask"):
            self.store.ask("proxy", "甲", "？", task=key)
        self.assertEqual([c["key"] for c in self.store.space("甲")["tasks"]],
                         ["paused-ask", "done-ask", "t1", "busy", "paused", "done-new", "done-old"])

    def test_unread_pr_is_not_unreadable(self):
        def bind(**item):
            self.store.update("proxy", "甲", tasks=[{"key": "t1", **item}])

        bind(add_prs=["u1"])
        fact = self.card()["pr_facts"][0]
        self.assertEqual((fact["state"], fact["error"]), ("unread", "还没读"))
        self.assertEqual(self.store.prs(), {"prs": ["u1"], "unread": ["u1"]})
        self.store.report_prs("gh", [{"url": "u1", "state": "unreadable", "error": "401"}])
        self.assertEqual((self.card()["pr_facts"][0]["state"], self.store.prs()["unread"]), ("unreadable", []))
        bind(remove_prs=["u1"])
        self.clock.t += 1801
        bind(add_prs=["u1"])                                     # 重新绑上：旧读数过期了，当没读过
        self.assertEqual(self.store.prs()["unread"], ["u1"])
        self.store.update("proxy", "甲", tasks=[{"key": "t2", "title": "收了", "state": "done", "prs": ["u2"]}])
        self.assertEqual(self.store.prs(), {"prs": ["u1"], "unread": ["u1", "u2"]})

    def test_old_database_is_upgraded_in_place_once(self):
        import sqlite3
        db = sqlite3.connect(self.db)
        ids = dict(db.execute("SELECT name,id FROM spaces"))
        db.executescript(
            "DROP TABLE owners; PRAGMA user_version=0;"
            "CREATE TABLE claims (session TEXT PRIMARY KEY, space_id INTEGER NOT NULL, by TEXT NOT NULL, at REAL NOT NULL);")
        db.executemany("INSERT INTO claims VALUES(?,?,?,?)",
                       [("older", ids["甲"], "p", 1.0), ("boss", ids["甲"], "p", 2.0)])
        db.commit()
        db.close()
        self.store = Store(self.db, self.clock)
        self.assertEqual(self.owners(), {"甲": "boss"})
        self.assertEqual(self.card()["title"], "任务一")
        self.store.release("p", "boss", "甲")
        self.store = Store(self.db, self.clock)                 # 再开一次不能把放掉的认领搬回来
        self.assertEqual(self.owners(), {"甲": ""})
        db = sqlite3.connect(self.db)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 2)     # 旧表不删
        db.close()

    def test_display_state_and_running_count(self):
        self.store.update("proxy", "甲", tasks=[
            {"key": "wait", "title": "等", "waiting_on": "上游"}, {"key": "plan", "title": "没开始", "state": "planned"},
            {"key": "stop", "title": "停", "state": "paused", "waiting_on": "x"},
            {"key": "end", "title": "收", "state": "done"}])
        self.assertEqual({c["key"]: c["display_state"] for c in self.store.space("甲")["tasks"]},
                         {"t1": "running", "wait": "waiting", "plan": "planned", "stop": "paused", "end": "done"})
        home = self.store.spaces()["spaces"][0]
        self.assertEqual((home["running"], home["task_count"]), (1, 4))

    def test_card_order_by_what_needs_him_then_display_state(self):
        for item in ({"key": "end", "state": "done"}, {"key": "stop", "state": "paused"},
                     {"key": "plan", "state": "planned"}, {"key": "wait", "waiting_on": "上游"},
                     {"key": "bad", "sessions": ["sx"]}, {"key": "ask", "state": "planned"}):
            self.clock.t += 1
            self.store.update("proxy", "甲", tasks=[{"title": item["key"], **item}])
        self.session("done", name="sx")
        self.store.ask("proxy", "甲", "？", task="ask")
        self.assertEqual([c["key"] for c in self.store.space("甲")["tasks"]],
                         ["ask", "t1", "bad", "wait", "plan", "stop", "end"])     # 安静的对不上不插队

    def test_space_view_has_pending_count(self):
        first = self.store.ask("proxy", "甲", "一", task="t1")["id"]
        self.store.ask("proxy", "甲", "二")
        self.assertEqual(self.store.space("甲")["pending_count"], 2)
        self.store.answer("user", first, choice="好")
        self.assertEqual(self.store.space("甲")["pending_count"], 1)

    def test_chat_answer_can_still_be_changed_until_processed(self):
        def ask():
            return self.store.ask("proxy", "甲", "？", task="t1", options=["A", "B"])["id"]

        button = ask()
        self.store.answer("user", button, via="chat")                       # 按钮“已在聊天里答复”
        changed = self.store.answer("user", button, choice="B", note="改主意了")
        self.assertEqual([changed[k] for k in ("choice", "note", "via", "status", "revised")],
                         ["B", "改主意了", "page", "saved", 1])
        recorded = ask()
        self.store.answer("proxy", recorded, note="就这样", via="chat")      # agent 记的，还没处理完
        more = self.store.answer("user", recorded, note="补一句")
        self.assertEqual((more["note"], more["answered_by"]), ("就这样\n补一句", "user"))
        picked = self.store.answer("user", recorded, choice="A")
        self.assertEqual((picked["choice"], picked["status"], picked["revised"]), ("A", "saved", 2))
        self.store.done("proxy", recorded, "照办", revised=2)
        with self.assertRaisesRegex(ValueError, "不能再改"):
            self.store.answer("user", recorded, choice="B")

    def test_change_text_is_a_readable_sentence(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t3", "title": "导入缺陷修复"}])
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "做一半", "waiting_on": "上游", "state": "planned",
                                                "related": ["t3"], "add_prs": ["https://x/o/r/pull/8"]}])
        for ci in ("pending", "passed"):
            self.store.report_prs("gh", [{"url": "https://x/o/r/pull/8", "state": "open", "ci": ci}])
        self.session("running", "等合并")
        ident = self.store.ask("proxy", "甲", "选哪个", task="t1", options=["升到 5", "不升"])["id"]
        self.store.answer("user", ident, choice="升到 5", note="先不升，我想想。")
        self.store.answer("user", ident, choice="不升")
        note = self.store.message("user", "甲", "先别合", task="t1")["id"]
        self.store.inbox("agent")
        self.store.done("proxy", ident, "照办", revised=1)
        self.store.done("proxy", note, "没合")
        other = self.store.ask("proxy", "甲", "作废的", task="t1")["id"]
        self.store.done("proxy", other, "不用了", withdraw=True)
        self.store.claim("p", "boss", "甲")
        self.store.release("p", "boss", "甲")
        self.store.settings("user", digest_enabled=True)       # 默认是关的：先开，关掉才算一处变化
        self.store.settings("user", digest_enabled=False, digest_interval=600)
        texts = [c["text"] for c in self.store.changes()["changes"]]
        for wanted in ("关联任务：「导入缺陷修复」", "标为未开工", "在等：上游", "现状：做一半", "绑定 PR：#8",
                       "PR #8：打开，CI 通过", "会话 s1 在跑，同时在等：等合并", "提出要你定：选哪个",
                       "你答复了「选哪个」：选了「升到 5」｜附言：先不升，我想想。", "你改了答复「选哪个」：选了「不升」",
                       "你留言：先别合", "agent 看到了你的答复「选哪个」", "agent 看到了你的留言",
                       "处理完了你的答复「选哪个」，结果：照办", "处理完了你的留言，结果：没合",
                       "撤回了待定事项「作废的」：不用了", "会话 boss 开始负责空间「甲」", "会话 boss 不再负责空间「甲」",
                       "关闭了会话摘要", "会话摘要间隔改为 10 分钟"):
            self.assertIn(wanted, texts)
        for text in texts:
            self.assertNotRegex(text, r'[\[\]{}]|\b(t1|t3|d\d|m\d|active|planned|running|open|passed|saved|seen)\b')
            self.assertNotEqual(text, "有一处改动")
        detail = self.store.task("甲", "t1")["changes"]
        self.assertTrue(all(c["text"] and "space_id" not in c for c in detail))

    # ---- 旁路摘要 ----

    def digest(self, session="s1", **item):
        return self.store.report_digest("digest", True, [{"session": session, "mark": "m-1", "summary": "在改",
                                                          "hint": "合不合", "kind": "routine", **item}])["digest"]

    def test_digest_settings_defaults_and_limits(self):
        self.assertEqual(self.store.spaces()["digest"], {
            "available": False, "enabled": False, "interval": 300, "calls_today": 0, "in_tokens_today": 0,
            "out_tokens_today": 0, "error": ""})
        for bad in ({"digest_interval": 59}, {"digest_interval": 3601}, {"digest_interval": "300"},
                    {"digest_interval": True}, {"digest_enabled": "false"}):
            with self.assertRaises(ValueError, msg=bad):
                self.store.settings("user", **bad)
        self.store.settings("user", digest_enabled=False, digest_interval=3600)
        stored = Store(self.db, self.clock).spaces()["digest"]
        self.assertEqual((stored["enabled"], stored["interval"]), (False, 3600))

    def test_digest_shows_on_facts_and_counts_for_nothing(self):
        self.session("running")
        self.assertIsNone(self.card()["facts"][0]["digest"])
        look = lambda: (self.store.spaces()["spaces"], self.kinds(), self.card()["changed_at"], self.store.changes())
        before = look()
        self.clock.t += 5
        status = self.digest(usage={"in": 100, "out": 20})
        self.assertEqual(look(), before)                # 不排序、不计数、不进对不上、不记变化
        self.assertEqual(self.card()["facts"][0]["digest"],
                         {"summary": "在改", "hint": "合不合", "kind": "routine", "at": self.clock.t})
        self.assertEqual((status["calls_today"], status["in_tokens_today"], status["out_tokens_today"]), (1, 100, 20))
        self.assertEqual(self.store.brief("甲")["decisions"], [])
        self.session("running", name="stray", cwd="")
        self.digest("stray")
        self.assertEqual(self.store.spaces()["unassigned"][0]["digest"]["hint"], "合不合")
        self.clock.t += 86400
        self.assertEqual(self.store.spaces()["digest"]["calls_today"], 0)

    def test_digest_failure_clear_and_availability(self):
        self.session("running")
        self.digest()
        status = self.store.report_digest("digest", True, [{"session": "s1", "error": "模型接口返回 401"}])["digest"]
        self.assertEqual((status["error"], status["calls_today"], self.card()["facts"][0]["digest"]["summary"]),
                         ("模型接口返回 401", 2, "在改"))
        status = self.store.report_digest("digest", True, [{"session": "s1", "clear_hint": True}])["digest"]
        fact = self.card()["facts"][0]["digest"]
        self.assertEqual((fact["hint"], fact["kind"], fact["summary"], status["calls_today"]), ("", "", "在改", 2))
        self.assertEqual(self.digest()["error"], "")
        self.clock.t += 301                             # 摘要方不再上报
        self.assertFalse(self.store.spaces()["digest"]["available"])

    def test_digest_goes_away_with_unreadable_or_new_session(self):
        self.session("running", ref="a")
        self.digest()
        self.session("unreadable")
        self.assertIsNone(self.card()["facts"][0]["digest"])
        self.session("running", ref="a")
        self.assertIsNotNone(self.card()["facts"][0]["digest"])
        self.session("running", ref="b")
        self.assertIsNone(self.card()["facts"][0]["digest"])

    def test_hints_wake_each_taker_once_per_matter(self):
        self.two_spaces()
        self.session("running")
        self.digest()

        def take(session="boss", **more):
            found = self.store.inbox(session, session=session, new_only=True, hints=True, **more)["hints"]
            return [(h["space"], h["session"], h["hint"]) for h in found]

        self.assertEqual(take(mine=True), [("甲", "s1", "合不合")])
        self.assertEqual(take(mine=True), [])
        self.digest(summary="换个说法")                   # 还是同一条消息
        self.assertEqual(take(mine=True), [])
        self.digest(mark="m-2")                          # 又说了别的，挂着的还是那件事
        self.assertEqual(take(mine=True), [])
        self.digest(mark="m-3", hint="#13 等你合并")       # 换了一件事
        self.assertEqual(len(take(mine=True)), 1)
        self.digest(mark="m-4", hint="", kind="")
        self.assertEqual(take(mine=True), [])
        self.digest(mark="m-5", hint="#13 等你合并")       # 了结过又提起
        self.assertEqual(len(take(mine=True)), 1)
        self.store.report_digest("digest", True, [{"session": "s1", "clear_hint": True}])
        self.digest(mark="m-6")
        self.assertEqual(take(space="乙"), [])           # 别的空间的线索不给
        self.assertEqual(len(take("ctl-a", space="甲")), 1)   # 别人取过不吃掉负责人的
        self.assertEqual(len(take(space="甲")), 1)
        self.assertNotIn("hints", self.store.inbox("boss", session="boss", mine=True))

    def test_brief_carries_hints(self):
        self.session("running")
        self.digest()
        expected = [{"space": "甲", "session": "s1", "hint": "合不合", "kind": "routine", "at": self.clock.t}]
        self.assertEqual(self.store.brief("甲")["hints"], expected)
        self.assertEqual(self.store.brief()["hints"], expected)

    def test_project_dir_places_session_only_when_unique(self):
        self.store.update("proxy", "甲", project_dir="D:\\work\\x")
        self.session("running", name="free", cwd="d:/work/x/sub")
        self.assertEqual([u["name"] for u in self.store.space("甲")["unassigned"]], ["free"])
        self.store.update("proxy", "乙", intro="另一摊", project_dir="D:/work/x")
        self.assertEqual([u["name"] for u in self.store.spaces()["unassigned"]], ["free"])

    def test_stale_card_and_quiet(self):
        self.session("running", detail="第一步", children=1)
        self.clock.t += 8000
        self.session("running", detail="第一步", children=1, updated_at=self.clock.t - 8000)
        self.assertEqual(self.kinds(), [])          # 长构建：有子任务在跑
        self.session("running", detail="第一步", updated_at=self.clock.t - 8000)
        self.assertEqual(self.kinds(), ["both_quiet"])
        self.session("running", detail="第二步")
        self.assertEqual(self.kinds(), ["card_behind"])
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "第二步了"}])
        self.assertEqual(self.kinds(), [])

    def test_behind_and_quiet_wait_two_hours(self):
        self.session("running", detail="一", children=1)
        self.clock.t += 7199
        self.session("running", detail="二", children=1)
        self.assertEqual(self.kinds(), [])
        self.clock.t += 2
        self.session("running", detail="三", children=1)
        self.assertEqual(self.kinds(), ["card_behind"])
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "跟上了"}])
        written = self.clock.t
        self.clock.t += 7199
        self.session("running", detail="三", updated_at=written)
        self.assertEqual(self.kinds(), [])
        self.clock.t += 2
        self.session("running", detail="三", updated_at=written)
        self.assertEqual(self.kinds(), ["both_quiet"])

    def test_one_session_behind_on_several_cards_is_one_item(self):
        self.three_cards()
        self.session("running", detail="一")
        self.clock.t += 7300
        self.session("running", detail="二")
        self.assertEqual(self.flagged(), ([("card_behind", "s1", ["t1", "t2", "t3"])], {}))
        self.assertIn("3 张卡", self.store.space("甲")["session_mismatches"][0]["text"])
        self.assertEqual(self.home_count(), 1)

    def test_behind_and_quiet_from_one_session_merge_too(self):
        self.clock.t += 7300
        self.store.update("proxy", "甲", tasks=[{"key": "t2", "title": "t2", "sessions": ["s1"]}])
        self.session("running", detail="一")
        written = self.clock.t
        self.assertEqual(self.flagged(), ([], {}))             # t2 是刚写的，t1 不算落后
        self.clock.t += 7300
        self.session("running", detail="一", updated_at=written)
        self.assertEqual(self.flagged(), ([("both_quiet", "s1", ["t1", "t2"])], {}))
        self.assertEqual(self.home_count(), 1)

    def test_incomplete_ci_reads_as_not_run(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "prs": ["https://x/o/r/pull/8"]}])
        for ci in ("pending", "incomplete"):
            self.store.report_prs("gh", [{"url": "https://x/o/r/pull/8", "state": "open", "ci": ci}])
        self.assertEqual(self.card()["pr_facts"][0]["ci"], "incomplete")
        self.assertIn("PR #8：打开，CI 没跑成", [c["text"] for c in self.store.changes()["changes"]])

    PR = "https://x/o/r/pull/8"

    def read_pr(self, state, ci=""):
        self.store.report_prs("gh", [{"url": self.PR, "state": state, "ci": ci}])

    def pr_texts(self):
        return [c["text"] for c in self.store.changes()["changes"] if c["kind"] == "pr"]

    def test_pr_change_only_when_state_or_ci_really_changes(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "prs": [self.PR]}])
        for state, ci in (("unread", ""), ("open", "passed"), ("open", "passed"), ("unreadable", ""), ("unread", ""),
                          ("open", "passed")):
            self.read_pr(state, ci)
        self.assertEqual(self.pr_texts(), [])                   # 第一次读到、重复读、读不到又读回来
        self.read_pr("open", "failed")
        self.read_pr("unreadable")
        self.read_pr("merged", "failed")                        # 读不到期间变了，读回来要报
        self.assertEqual(self.pr_texts(), ["PR #8：打开，CI 失败", "PR #8：已合入，CI 失败"])
        self.assertEqual([c["text"] for c in self.store.task("甲", "t1")["changes"] if c["kind"] == "pr"],
                         ["PR #8：已合入，CI 失败", "PR #8：打开，CI 失败"])

    def test_pr_reading_stored_before_upgrade_is_the_baseline(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "prs": [self.PR]}])
        self.read_pr("open", "passed")
        db = sqlite3.connect(self.db)
        db.execute("DROP TABLE pr_last")                        # 老库没有这张表
        db.commit()
        db.close()
        self.store = Store(self.db, self.clock)
        self.read_pr("open", "passed")
        self.assertEqual(self.pr_texts(), [])
        self.read_pr("open", "failed")
        self.assertEqual(self.pr_texts(), ["PR #8：打开，CI 失败"])

    def test_old_pr_records_are_translated_on_read_not_rewritten(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "prs": [self.PR]},
                                                {"key": "t2", "title": "另一张", "prs": [self.PR]}])
        history = [("", "open failed", ""), ("open failed", "open cancelled", "PR #8：打开，CI 没跑成"),
                   ("open cancelled", "unread ", ""), ("unread ", "open cancelled", ""),
                   ("open cancelled", "unreadable ", ""), ("unreadable ", "merged success", "PR #8：已合入，CI 通过"),
                   ("merged success", "OPEN IN_PROGRESS", "PR #8：打开，CI 进行中"),
                   ("open in_progress", "open failure", "PR #8：打开，CI 失败"),
                   ("open failure", "closed mystery", "PR #8：已关闭")]
        db = sqlite3.connect(self.db)
        space = db.execute("SELECT id FROM spaces WHERE name='甲'").fetchone()[0]
        for old, new, _ in history:
            for task in ("t1", "t2"):                           # 一次读数给每张卡各记一条
                db.execute("INSERT INTO changes(at,by,space_id,task,kind,ref,field,old,new) VALUES(?,?,?,?,?,?,?,?,?)",
                           (self.clock.t, "gh", space, task, "pr", self.PR, "state", old, new))
        db.commit()
        stored = db.execute("SELECT * FROM changes ORDER BY seq").fetchall()
        self.assertEqual(self.pr_texts(), [text for *_, text in history for _ in range(2)])
        self.assertEqual([c["text"] for c in self.store.task("甲", "t2")["changes"] if c["kind"] == "pr"],
                         [text for *_, text in reversed(history)])
        self.assertEqual(db.execute("SELECT * FROM changes ORDER BY seq").fetchall(), stored)
        db.close()

    def test_unreadable_and_expired_never_show_old_values(self):
        self.session("waiting", "旧问句")
        fact = self.session("unreadable", error="文件没了")
        self.assertEqual((fact["state"], fact["question"], fact["detail"]), ("unreadable", "", ""))
        self.session("waiting", "旧问句")
        self.clock.t += 301
        fact = self.card()["facts"][0]
        self.assertEqual((fact["state"], fact["question"], fact["error"]), ("unreadable", "", "读取已过期"))
        self.store.report_prs("gh", [{"url": "https://x/pr/1", "state": "open", "ci": "passed"}])
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "prs": ["https://x/pr/1"]}])
        self.clock.t += 1801
        self.assertEqual(self.card()["pr_facts"][0]["state"], "unreadable")

    def test_home_order_preview_counts(self):
        self.clock.t += 10
        self.store.update("proxy", "乙", intro="有对不上", tasks=[{"key": "b", "title": "b", "sessions": ["sb"]}])
        self.store.claim("proxy", "sb", "乙")
        self.session("done", "发不发版？", name="sb")             # 负责人问了他没挂板：醒目
        self.clock.t += 10
        self.store.update("proxy", "丙", intro="最近改过")
        self.clock.t += 10
        self.store.ask("proxy", "甲", "第一件", task="t1")
        self.store.ask("proxy", "甲", "第二件", task="t1")
        self.session("running")
        spaces = self.store.spaces()["spaces"]
        self.assertEqual([s["name"] for s in spaces], ["甲", "乙", "丙"])
        self.assertEqual((spaces[0]["pending"]["question"], spaces[0]["pending"]["more"], spaces[0]["running"]),
                         ("第一件", 1, 1))
        self.assertEqual(spaces[1]["mismatches"], 1)

    def test_closed_task_folds_after_a_day_and_brief_is_short(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t2", "title": "二", "state": "done"}])
        self.assertFalse(self.card("t2")["folded"])
        self.clock.t += 86401
        self.assertTrue(self.card("t2")["folded"])
        brief = self.store.brief("甲")
        self.assertEqual(brief["tasks"], [{"space": "甲", "key": "t1", "title": "任务一"}])
        self.assertEqual(set(brief),
                         {"tasks", "decisions", "messages", "ready", "review", "cursor", "mismatches", "hints", "spaces", "closed"})

    # ---- 分组 ----

    def put(self, key, **item):
        self.clock.t += 1
        if key != "t1":
            item.setdefault("title", key)
        return self.store.update("proxy", "甲", tasks=[{"key": key, **item}])["tasks"][0]

    def layout(self):
        view = self.store.space("甲")
        return [(g["name"], g["tasks"], g["closed"], g["done"], g["total"]) for g in view["groups"]], view["queued"]

    def test_group_is_written_read_and_cleared(self):
        self.assertEqual(self.card()["group"], "")
        cursor, seq = self.store.changes()["cursor"], self.card()["seq"]
        self.assertEqual(self.put("t1", group="  第一批 ")["group"], "第一批")
        self.assertEqual((self.card()["group"], self.store.task("甲", "t1")["group"]), ("第一批", "第一批"))
        self.assertEqual(self.store.brief("甲")["tasks"][0]["group"], "第一批")
        self.assertEqual(self.card()["seq"], seq)                       # 归组不算“有更新”
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "不传组名照旧"}])
        self.assertEqual(self.card()["group"], "第一批")
        self.assertEqual(self.put("t1", group="")["group"], "")
        self.assertNotIn("group", self.store.brief("甲")["tasks"][0])
        texts = [c["text"] for c in self.store.task("甲", "t1")["changes"] if c["field"] == "group"]
        self.assertEqual(texts, ["从分组里拿出来了", "分组：第一批"])
        self.assertEqual(self.store.changes(cursor)["changes"][0]["field"], "group")

    def test_database_without_group_column_gets_it_and_keeps_data(self):
        db = sqlite3.connect(self.db)
        db.executescript('ALTER TABLE tasks DROP COLUMN "group"; PRAGMA user_version=1;')
        db.close()
        self.store = Store(self.db, self.clock)
        self.assertEqual((self.card()["title"], self.card()["sessions"], self.card()["group"]), ("任务一", ["s1"], ""))
        self.put("t1", group="第一批")
        self.store = Store(self.db, self.clock)                 # 再开一次不重复补
        self.assertEqual(self.card()["group"], "第一批")
        db = sqlite3.connect(self.db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
        db.close()

    def test_groups_split_rows_closed_and_queued(self):
        self.put("t1", group="第一批")
        self.put("end", group="第一批", state="done")
        self.put("next", group="第二批", state="planned")
        self.put("stop", state="paused")
        self.put("lone")
        self.put("old", group="上一批", state="done")
        self.assertEqual(self.layout(), ([("第一批", ["t1"], ["end"], 1, 2), ("", ["lone"], [], 0, 2),
                                          ("上一批", [], ["old"], 1, 1)], ["next", "stop"]))

    def test_queued_or_closed_task_that_needs_him_is_a_row(self):
        self.put("next", group="第二批", state="planned")
        self.put("end", group="第二批", state="done")
        for key in ("next", "end"):
            self.store.ask("proxy", "甲", "？", task=key)
        self.assertEqual(self.layout()[0][0], ("第二批", ["next", "end"], [], 1, 2))
        self.assertEqual(self.layout()[1], [])
        ident = self.card("next")["decisions"][0]["id"]
        self.store.answer("user", ident, choice="好")          # 答了没处理完：还在卡里
        self.assertIn("next", self.layout()[0][-1][1] + self.layout()[0][0][1])
        self.store.done("proxy", ident, "办了")
        self.assertEqual(self.layout()[1], ["next"])

    def test_ordinary_updates_move_neither_rows_nor_groups(self):
        self.put("a1", group="甲组")
        self.put("b1", group="乙组")
        self.put("a2", group="甲组")

        def order():
            return [(g["name"], g["tasks"]) for g in self.store.space("甲")["groups"]]

        before = order()
        self.assertEqual(before, [("", ["t1"]), ("甲组", ["a1", "a2"]), ("乙组", ["b1"])])
        for key in ("b1", "a2", "t1"):
            self.clock.t += 100
            self.store.update("proxy", "甲", tasks=[{"key": key, "status": "新的现状", "next": "再下一步"}])
            self.store.message("proxy", "甲", "进展", task=key)
        self.assertEqual(order(), before)

    def test_need_pulls_group_and_row_forward_but_a_quiet_mismatch_does_not(self):
        self.put("a1", group="甲组")
        self.put("b1", group="乙组")
        self.put("b2", group="乙组", sessions=["sx"])
        self.put("b3", group="乙组")
        self.session("done", name="sx")                        # b2 对不上，安静的
        view = self.store.space("甲")
        self.assertEqual([(g["name"], g["tasks"]) for g in view["groups"]][1:],
                         [("甲组", ["a1"]), ("乙组", ["b1", "b2", "b3"])])

        def order():
            return [(g["name"], g["tasks"]) for g in self.store.space("甲")["groups"]][:2]

        first = self.store.ask("proxy", "甲", "？", task="a1")["id"]     # 要他定的排到最前
        self.assertEqual(order(), [("甲组", ["a1"]), ("", ["t1"])])
        self.store.ask("proxy", "甲", "？", task="b3")                  # 两组都要他定：先建的组在前
        self.assertEqual(order(), [("甲组", ["a1"]), ("乙组", ["b3", "b1", "b2"])])
        self.store.answer("user", first, choice="好")
        self.assertEqual([name for name, _ in order()], ["乙组", ""])      # 甲组没事了，退回按先后

    # ---- 短进度（stage）：任务行右侧一句话 ----

    def test_stage_is_written_read_and_cleared(self):
        self.assertEqual(self.card()["stage"], "")
        cursor, seq = self.store.changes()["cursor"], self.card()["seq"]
        self.assertEqual(self.put("t1", stage="  最后一轮审阅 ")["stage"], "最后一轮审阅")
        self.assertEqual((self.card()["stage"], self.store.task("甲", "t1")["stage"]), ("最后一轮审阅", "最后一轮审阅"))
        self.assertEqual(self.store.brief("甲")["tasks"][0]["stage"], "最后一轮审阅")
        self.assertGreater(self.card()["seq"], seq)                     # 进度变了算“有更新”
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "不传进度照旧"}])
        self.assertEqual(self.card()["stage"], "最后一轮审阅")
        self.assertEqual(self.put("t1", stage="")["stage"], "")
        self.assertNotIn("stage", self.store.brief("甲")["tasks"][0])
        texts = [c["text"] for c in self.store.task("甲", "t1")["changes"] if c["field"] == "stage"]
        self.assertEqual(texts, ["清空了进度", "进度：最后一轮审阅"])
        self.assertEqual(self.store.changes(cursor)["changes"][0]["field"], "stage")

    def test_stage_is_at_most_twelve_characters(self):
        self.assertEqual(self.put("t1", stage=" " + "字" * 12 + " ")["stage"], "字" * 12)
        with self.assertRaises(ValueError) as caught:
            self.store.update("proxy", "甲", tasks=[{"key": "t2", "title": "二", "stage": "字" * 13}])
        self.assertIn("12", str(caught.exception))
        self.assertNotIn("t2", [t["key"] for t in self.store.space("甲")["tasks"]])     # 整个请求都没成
        self.assertEqual(self.card()["stage"], "字" * 12)

    def test_database_without_stage_column_gets_it_and_keeps_data(self):
        db = sqlite3.connect(self.db)
        db.executescript('ALTER TABLE tasks DROP COLUMN "stage"; PRAGMA user_version=2;')
        db.close()
        self.store = Store(self.db, self.clock)
        self.assertEqual((self.card()["title"], self.card()["sessions"], self.card()["stage"]), ("任务一", ["s1"], ""))
        self.put("t1", stage="等上游评审")
        self.store = Store(self.db, self.clock)                 # 再开一次不重复补
        self.assertEqual(self.card()["stage"], "等上游评审")
        db = sqlite3.connect(self.db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
        db.close()

    # ---- 一个会话挂几张卡时的“还是旧的” ----

    def behind(self):
        self.three_cards()
        self.session("running", detail="一")
        self.clock.t += 7300
        self.session("running", detail="二")

    def test_updating_one_card_clears_behind_for_the_others(self):
        self.behind()
        self.store.update("proxy", "甲", tasks=[{"key": "t2", "status": "跟上了"}])
        self.assertEqual((self.flagged(), self.home_count()), (([], {}), 0))

    def test_no_card_updated_reports_once_even_if_one_is_in_progress(self):
        self.three_cards()
        for key in ("t2", "t3"):
            self.store.update("proxy", "甲", tasks=[{"key": key, "state": "planned"}])
        self.session("running", detail="一")
        self.clock.t += 7300
        self.session("running", detail="二")
        self.assertEqual(self.flagged(), ([("card_behind", "s1", ["t1"])], {}))

    def test_closing_a_card_counts_as_updating(self):
        self.behind()
        self.store.update("proxy", "甲", tasks=[{"key": "t3", "state": "done"}])
        self.assertEqual(self.flagged(), ([], {}))

    def test_one_updated_card_does_not_turn_the_others_into_quiet(self):
        self.three_cards()
        self.session("running", detail="一")
        written = self.clock.t
        self.clock.t += 7300
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "status": "看过了"}])
        self.session("running", detail="一", updated_at=written)
        self.assertEqual(self.flagged(), ([], {}))


class Quiet(Base):
    """不需要他看的先安静着：小标志、不计数、不挪位置；该他出面了才醒目。"""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("proxy", "甲", intro="一摊事", tasks=[{"key": "t1", "title": "任务一", "sessions": ["s1"]}])

    def session(self, state, question="", name="s1", **more):
        fact = {"name": name, "state": state, "question": question, "updated_at": self.clock.t, **more}
        return self.store.report_sessions("adapter", [fact])["sessions"][0]

    def loud(self):
        return [(m["kind"], m["loud"]) for m in self.store.space("甲")["session_mismatches"]]

    def count(self):
        return self.store.spaces()["spaces"][0]["mismatches"]

    def test_unasked_question_is_quiet_at_14_minutes_and_loud_at_15(self):
        self.session("waiting", "第 3 步要不要现在做？")
        self.assertEqual((self.loud(), self.count()), ([("waiting_unasked", False)], 0))
        self.clock.t += 14 * 60
        self.session("waiting", "第 3 步要不要现在做？")        # 心跳不重新计时
        self.assertEqual((self.loud(), self.count()), ([("waiting_unasked", False)], 0))
        self.clock.t += 60
        self.session("waiting", "第 3 步要不要现在做？")
        self.assertEqual((self.loud(), self.count()), ([("waiting_unasked", True)], 1))

    def test_new_question_restarts_the_clock(self):
        self.session("waiting", "合不合？")
        self.clock.t += 14 * 60
        self.session("waiting", "要不要删库？")
        self.clock.t += 14 * 60
        self.session("waiting", "要不要删库？")
        self.assertEqual(self.loud(), [("waiting_unasked", False)])
        self.session("running")                                    # 走过去了，同一句再问算新的
        self.session("waiting", "要不要删库？")
        self.clock.t += 14 * 60
        self.session("waiting", "要不要删库？")
        self.assertEqual(self.loud(), [("waiting_unasked", False)])

    def test_one_unreadable_reading_does_not_restart_the_clock(self):
        self.session("waiting", "合不合？")
        self.clock.t += 10 * 60
        self.session("unreadable")
        self.clock.t += 5 * 60
        self.session("waiting", "合不合？")
        self.assertEqual(self.loud(), [("waiting_unasked", True)])

    def test_owner_who_asked_in_chat_is_loud_at_once(self):
        self.store.claim("proxy", "boss", "甲")
        self.session("done", "发不发版？", name="boss")             # 没挂任务的负责人
        self.assertEqual((self.loud(), self.count()), ([("waiting_unasked", True)], 1))
        self.store.update("proxy", "甲", tasks=[{"key": "t1", "sessions": ["boss"]}])      # 挂了任务的负责人也一样
        self.assertEqual((self.loud(), self.count()), ([("waiting_unasked", True)], 1))
        self.session("waiting", "发不发版？", name="boss")          # 停下等人不算“聊天里问了他”
        self.assertEqual(self.loud(), [("waiting_unasked", False)])

    def test_done_question_from_a_non_owner_waits_like_any_other(self):
        self.session("done", "发不发版？")
        self.assertEqual(self.loud(), [("waiting_unasked", False)])

    def test_count_and_order_ignore_quiet_ones(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t2", "title": "二", "sessions": ["s2"]}])
        self.session("running")
        self.session("done", name="s2")                            # t2：卡上进行中，会话结束了
        self.session("running", name="stray")
        self.store.claim("proxy", "stray", "甲")
        view = self.store.space("甲")
        self.assertEqual([c["key"] for c in view["tasks"]], ["t1", "t2"])
        self.assertEqual([(m["kind"], m["loud"]) for m in view["tasks"][1]["mismatches"]], [("ended", False)])
        self.assertEqual(self.loud(), [("unattached", False)])
        self.assertEqual(self.count(), 0)

    def test_maybe_lost_is_loud(self):
        self.session("waiting", "A 还是 B？")
        ident = self.store.ask("proxy", "甲", "A 还是 B", task="t1", session="s1")["id"]
        self.store.answer("user", ident, choice="A")
        self.clock.t += 601
        self.session("waiting", "A 还是 B？", updated_at=self.clock.t - 700)
        self.assertEqual((self.loud(), self.count()), ([("maybe_lost", True)], 1))

    def test_brief_shows_quiet_problems_to_the_agent(self):
        self.store.update("proxy", "甲", tasks=[{"key": "t2", "title": "二", "sessions": ["s2"]}])
        self.session("waiting", "合不合？")
        self.session("unreadable", name="s2", error="读不到文件")
        self.session("running", name="nowhere")
        found = self.store.brief()["mismatches"]
        self.assertEqual([(m["space"], m["session"], m["kind"], m["loud"], m["tasks"]) for m in found],
                         [("甲", "s1", "waiting_unasked", False, ["t1"]), ("甲", "s2", "unreadable", False, ["t2"]),
                          ("", "nowhere", "unattached", False, [])])
        self.assertIn("合不合？", found[0]["text"])
        self.assertEqual([m["session"] for m in self.store.brief("甲")["mismatches"]], ["s1", "s2"])

    def test_message_nobody_saw_brings_a_folded_task_out_and_is_counted(self):
        self.store.update("proxy", "甲", tasks=[{"key": "q", "title": "排队", "state": "planned"},
                                               {"key": "end", "title": "收了", "state": "done"}])
        self.store.message("user", "甲", "这个先做", task="q")
        self.store.message("user", "甲", "再看一眼", task="end")
        self.assertEqual((self.store.space("甲")["queued"], self.store.spaces()["spaces"][0]["overdue"]), (["q"], 0))
        self.clock.t += 61
        view = self.store.space("甲")
        self.assertEqual((view["queued"], view["groups"][0]["tasks"], view["groups"][0]["closed"]),
                         ([], ["t1", "q", "end"], []))
        self.assertEqual(self.store.spaces()["spaces"][0]["overdue"], 2)


class Service(Base):
    def test_starting_the_server_looks_no_name_up(self):
        # 反查在有些 Mac 上要 35 秒，启动器等 20 秒就放弃了
        with mock.patch("socket.getfqdn", side_effect=AssertionError("启动时反查了主机名")):
            make_server(self.db, 0).server_close()

    def setUp(self):
        super().setUp()
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        self.post("/api/update", by="proxy", space="甲", intro="一摊事", tasks=[{"key": "t1", "title": "任务一"}])

    def post(self, path, **body):
        return client.call(self.url, path, body)

    def get(self, path, **query):
        return client.call(self.url, path, query=query)

    def test_group_goes_through_http_tb_and_mcp(self):
        def tb(*args):
            done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, *args],
                                  capture_output=True, env=ENV, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            return json.loads(done.stdout.decode("utf-8"))

        def stored():
            return self.get("/api/task", space="甲", task="t1")["group"]

        self.assertEqual(tb("task", "甲", "t1", "--group", "第一批")["tasks"][0]["group"], "第一批")
        self.assertEqual(tb("show", "甲")["groups"][0]["name"], "第一批")
        self.assertEqual(tb("brief")["tasks"][0]["group"], "第一批")
        tb("task", "甲", "t1", "--status", "不带组名")
        self.assertEqual(stored(), "第一批")
        tb("task", "甲", "t1", "--group", "")
        self.assertEqual(stored(), "")
        mcp = Mcp(self.url)
        self.addCleanup(mcp.close)
        mcp.request("initialize")
        schema = {t["name"]: t for t in mcp.request("tools/list")["result"]["tools"]}["board_update"]
        self.assertIn("group", schema["inputSchema"]["properties"]["tasks"]["items"]["properties"])
        mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "group": "第二批"}])
        self.assertEqual(mcp.tool("board_status", space="甲")["tasks"][0]["group"], "第二批")
        self.assertEqual(mcp.tool("board_status", space="甲", task="t1")["group"], "第二批")
        mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "group": ""}])
        self.assertEqual(stored(), "")

    def test_stage_goes_through_http_tb_and_mcp(self):
        def tb(*args):
            done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, *args],
                                  capture_output=True, env=ENV, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            return json.loads(done.stdout.decode("utf-8"))

        def stored():
            return self.get("/api/task", space="甲", task="t1")["stage"]

        self.assertEqual(tb("task", "甲", "t1", "--stage", "等上游评审")["tasks"][0]["stage"], "等上游评审")
        self.assertEqual(tb("show", "甲")["tasks"][0]["stage"], "等上游评审")
        self.assertEqual(tb("brief")["tasks"][0]["stage"], "等上游评审")
        tb("task", "甲", "t1", "--status", "不带进度")
        self.assertEqual(stored(), "等上游评审")
        too_long = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, "task", "甲", "t1",
                                   "--stage", "字" * 13], capture_output=True, env=ENV, timeout=30)
        self.assertEqual(too_long.returncode, 2)
        self.assertIn("12", too_long.stderr.decode("utf-8", "replace"))
        self.assertEqual(stored(), "等上游评审")
        tb("task", "甲", "t1", "--stage", "")
        self.assertEqual(stored(), "")
        mcp = Mcp(self.url)
        self.addCleanup(mcp.close)
        mcp.request("initialize")
        schema = {t["name"]: t for t in mcp.request("tools/list")["result"]["tools"]}["board_update"]
        self.assertIn("stage", schema["inputSchema"]["properties"]["tasks"]["items"]["properties"])
        mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "stage": "排在高亮之后"}])
        self.assertEqual(mcp.tool("board_status", space="甲", task="t1")["stage"], "排在高亮之后")
        self.assertIn("12", mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "stage": "字" * 13}]))
        with self.assertRaises(client.BoardError) as caught:
            self.post("/api/update", by="proxy", space="甲", tasks=[{"key": "t1", "stage": "字" * 13}])
        self.assertIn("12", str(caught.exception))
        self.assertEqual(stored(), "排在高亮之后")
        mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "stage": ""}])
        self.assertEqual(stored(), "")

    def test_internal_error_is_reported_without_a_dev_prefix(self):
        from unittest import mock
        with mock.patch.object(Store, "spaces", side_effect=RuntimeError("磁盘满了")):
            with self.assertRaises(client.BoardError) as caught:
                self.get("/api/spaces")
        self.assertEqual(str(caught.exception), "磁盘满了")

    def test_concurrent_writers_of_different_fields_lose_nothing(self):
        rounds, errors = 40, []
        gate = threading.Barrier(2)

        def writer(who, field):
            try:
                for i in range(rounds):
                    gate.wait(timeout=30)
                    stored = self.post("/api/update", by=who, space="甲", tasks=[{"key": "t1", field: f"{who}-{i}"}])
                    assert stored["tasks"][0][field] == f"{who}-{i}", stored
            except BaseException as exc:
                errors.append(exc)
                gate.abort()

        threads = [threading.Thread(target=writer, args=args) for args in (("a", "status"), ("b", "next"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(errors, [])
        card = self.get("/api/task", space="甲", task="t1")
        self.assertEqual((card["status"], card["next"]), (f"a-{rounds - 1}", f"b-{rounds - 1}"))
        rows = self.get("/api/changes")["changes"]
        for who, field in (("a", "status"), ("b", "next")):
            self.assertEqual([r["new"] for r in rows if r["field"] == field and r["by"] == who],
                             [f"{who}-{i}" for i in range(rounds)])

    def test_bad_requests_and_foreign_origin_are_refused(self):
        import http.client
        with self.assertRaisesRegex(client.BoardError, "参数不对"):
            self.post("/api/ask", by="x", spaec="甲")
        with self.assertRaisesRegex(client.BoardError, "没有空间"):
            self.get("/api/space", name="无")
        port = int(self.url.rsplit(":", 1)[1])
        for headers in ({"Content-Type": "application/json", "Origin": "http://evil.example"},
                        {"Content-Type": "text/plain"},
                        {"Content-Type": "application/json", "Host": "evil.example"}):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request("POST", "/api/message", json.dumps({"by": "user", "space": "甲", "text": "x"}), headers)
            self.assertEqual(connection.getresponse().status, 403, headers)
            connection.close()

    def test_tb_wait_exits_with_new_answer(self):
        ident = self.post("/api/ask", by="proxy", space="甲", question="发不发？", task="t1")["id"]
        self.assertFalse(self.get("/api/spaces")["spaces"][0]["agent_waiting"])
        process = subprocess.Popen(
            [sys.executable, str(APP / "tb.py"), "--url", self.url, "--me", "proxy", "wait", "--space", "甲",
             "--interval", "0.2"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        deadline = time.time() + 15
        while not self.get("/api/spaces")["spaces"][0]["agent_waiting"]:
            self.assertLess(time.time(), deadline, "没看到心跳")
            time.sleep(0.1)
        time.sleep(0.6)
        self.assertIsNone(process.poll(), "没有新内容就该一直等")
        self.post("/api/answer", by="user", id=ident, choice="发", note="今晚发")
        stdout, stderr = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, stderr.decode("utf-8", "replace"))
        got = json.loads(stdout.decode("utf-8"))["decisions"][0]
        self.assertEqual((got["id"], got["choice"], got["note"], got["status"]), (ident, "发", "今晚发", "seen"))

    def test_concurrent_single_item_adds_lose_nothing(self):
        rounds, errors = 25, []
        gate = threading.Barrier(2)

        def writer(who):
            try:
                for i in range(rounds):
                    gate.wait(timeout=30)
                    self.post("/api/update", by=who, space="甲", tasks=[{
                        "key": "t1", "add_sessions": [f"{who}-{i}"], "add_prs": [f"p-{who}-{i}"],
                        "add_related": [f"r-{who}-{i}"]}])
            except BaseException as exc:
                errors.append(exc)
                gate.abort()

        threads = [threading.Thread(target=writer, args=(who,)) for who in "ab"]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(errors, [])
        card = self.get("/api/task", space="甲", task="t1")
        for field, prefix in (("sessions", ""), ("prs", "p-"), ("related", "r-")):
            self.assertEqual(sorted(card[field]), sorted(f"{prefix}{w}-{i}" for w in "ab" for i in range(rounds)))

    def tb(self, *args):
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, *args],
                              capture_output=True, env=ENV, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8")), done.stderr.decode("utf-8")

    def test_done_owner_with_background_wait_still_gets_the_answer(self):
        """第 4 步叫醒的常态：会话结束一轮（done），后台留着等待命令。"""
        self.post("/api/claim", by="p", space="甲", session="boss")
        self.post("/api/facts/sessions", by="adapter", sessions=[{"name": "boss", "state": "done"}])
        ident = self.post("/api/ask", by="p", space="甲", question="发不发？")["id"]
        process = subprocess.Popen([sys.executable, str(APP / "tb.py"), "--url", self.url, "--me", "boss",
                                    "wait", "--space", "甲", "--interval", "3"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)

        def cleanup():
            if process.poll() is None:
                process.kill()
            process.communicate()

        self.addCleanup(cleanup)
        deadline = time.time() + 15
        while not self.get("/api/spaces")["spaces"][0]["agent_waiting"]:
            self.assertLess(time.time(), deadline, "没看到心跳")
            time.sleep(0.1)
        time.sleep(0.5)                                   # 让这一轮取件做完，下一轮在 3 秒后
        self.post("/api/answer", by="user", id=ident, choice="发")
        other = self.post("/api/inbox", by="other", session="ctl-a")
        self.assertEqual((other["decisions"][0]["status"], other["read_only"]), ("saved", {"甲": "boss"}))
        stdout, stderr = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, stderr.decode("utf-8", "replace"))
        got = json.loads(stdout.decode("utf-8"))["decisions"][0]
        self.assertEqual((got["id"], got["status"], got["seen_by"]), (ident, "seen", "boss"))

    def start_wait(self, *args):
        process = subprocess.Popen([sys.executable, str(APP / "tb.py"), "--url", self.url, "wait", *args],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)

        def cleanup():
            if process.poll() is None:
                process.kill()
            process.communicate()

        self.addCleanup(cleanup)
        return process

    def test_tb_wait_without_space_waits_for_all_owned_spaces(self):
        for name in ("乙", "丙"):
            self.post("/api/update", by="p", space=name, intro="事")
        for name in ("甲", "乙"):
            self.post("/api/claim", by="p", space=name, session="boss")
        self.post("/api/facts/sessions", by="adapter", sessions=[{"name": "boss", "state": "done"}])
        ident = self.post("/api/ask", by="p", space="乙", question="发不发？")["id"]
        self.post("/api/message", by="user", space="丙", text="不归它管")
        process = self.start_wait("--me", "boss", "--interval", "3")
        deadline = time.time() + 15
        while True:
            state = {s["name"]: (s["agent_waiting"], s["owner"]) for s in self.get("/api/spaces")["spaces"]}
            if state["甲"][0] and state["乙"][0]:
                break
            self.assertLess(time.time(), deadline, "没看到心跳")
            time.sleep(0.1)
        self.assertEqual(state, {"甲": (True, "boss"), "乙": (True, "boss"), "丙": (False, "")})
        time.sleep(0.5)
        self.assertIsNone(process.poll(), "别人空间的新留言不该叫醒它")
        self.post("/api/answer", by="user", id=ident, choice="发")
        other = self.post("/api/inbox", by="other", space="乙", session="ctl-a")
        self.assertEqual(other["read_only"], {"乙": "boss"})
        stdout, stderr = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, stderr.decode("utf-8", "replace"))
        got = json.loads(stdout.decode("utf-8"))
        self.assertEqual(([d["id"] for d in got["decisions"]], got["messages"]), ([ident], []))
        self.assertEqual(got["decisions"][0]["seen_by"], "boss")

    def test_tb_wait_with_nothing_claimed_says_so(self):
        process = self.start_wait("--me", "nobody")
        stderr = process.communicate(timeout=20)[1].decode("utf-8")
        self.assertEqual(process.returncode, 2)
        self.assertIn("还没认领任何空间", stderr)

    def fails(self, *args):
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, *args],
                              capture_output=True, env=ENV, timeout=30)
        text = done.stderr.decode("utf-8").strip()
        self.assertEqual((done.returncode, len(text.splitlines())), (2, 1), text)
        return text

    def test_tb_claim_release_brief_errors_are_one_clear_line(self):
        for args in (("claim", "无", "boss"), ("brief", "无"), ("brief", "--space", "无"), ("release", "无", "boss")):
            text = self.fails(*args)
            self.assertIn("没有空间“无”；现有：甲", text, args)
        self.assertIn("写反了", self.fails("claim", "boss", "甲"))
        self.assertIn("引号", self.fails("claim", "My", "Site", "boss"))
        self.assertIn("session", self.fails("claim", "甲"))
        self.assertIn("现在没人认领", self.fails("release", "甲", "boss"))
        self.tb("claim", "甲", "boss")
        self.assertTrue(self.tb("release", "甲", "boss")[0]["released"])
        self.assertEqual(self.tb("brief", "甲")[0], self.tb("brief", "--space", "甲")[0])

    def seed_hint(self, mark):
        self.post("/api/facts/digest", by="digest", available=True, results=[
            {"session": "s1", "mark": mark, "summary": "等着", "hint": "合不合", "kind": "routine"}])

    def waiting(self, process):
        deadline = time.time() + 15
        while not self.get("/api/spaces")["spaces"][0]["agent_waiting"]:
            self.assertLess(time.time(), deadline, "没看到心跳")
            time.sleep(0.1)
        time.sleep(1)
        self.assertIsNone(process.poll(), "没有新东西就该一直等")

    def test_tb_wait_hints_wakes_once_and_only_when_asked(self):
        self.post("/api/claim", by="p", space="甲", session="boss")
        self.post("/api/update", by="p", space="甲", tasks=[{"key": "t1", "sessions": ["s1"]}])
        self.post("/api/facts/sessions", by="a", sessions=[{"name": "s1", "state": "running"}])
        first = self.start_wait("--me", "boss", "--hints", "--interval", "0.2")
        self.waiting(first)
        self.seed_hint("m-1")
        stdout = first.communicate(timeout=20)[0]
        self.assertEqual((first.returncode, json.loads(stdout.decode("utf-8"))["hints"][0]["hint"]), (0, "合不合"))
        self.assertEqual(self.tb("brief", "甲")[0]["hints"][0]["session"], "s1")
        again = self.start_wait("--me", "boss", "--hints", "--interval", "0.2")
        time.sleep(1.5)
        self.assertIsNone(again.poll(), "同一条消息的线索只叫一次")
        plain = self.start_wait("--me", "boss", "--interval", "0.2")
        again.kill()
        self.seed_hint("m-2")
        time.sleep(1.5)
        self.assertIsNone(plain.poll(), "不带 --hints 不因线索退出")

    def test_settings_over_http(self):
        self.assertEqual(self.post("/api/settings", by="user", digest_interval=60)["digest"]["interval"], 60)
        with self.assertRaisesRegex(client.BoardError, "60 到 3600"):
            self.post("/api/settings", by="user", digest_interval=10)
        self.assertEqual(self.get("/api/spaces")["digest"]["interval"], 60)
        self.assertEqual(self.get("/api/digest")["interval"], 60)

    def test_tb_wait_refuses_without_own_session_name(self):
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, "--by", "boss",
                               "wait", "--space", "甲"], capture_output=True, env=ENV, timeout=30)
        self.assertEqual(done.returncode, 2)
        self.assertIn("--me", done.stderr.decode("utf-8"))

    def test_tb_carries_own_session_name(self):
        self.tb("claim", "甲", "boss")
        ident = self.post("/api/ask", by="proxy", space="甲", question="？")["id"]
        self.post("/api/answer", by="user", id=ident, choice="好")
        found, warning = self.tb("--me", "ctl-a", "wait", "--space", "甲")
        self.assertEqual((found["decisions"][0]["status"], found["read_only"]), ("saved", {"甲": "boss"}))
        self.assertIn("只读", warning)
        found, warning = self.tb("--me", "boss", "wait", "--space", "甲")
        self.assertEqual((found["decisions"][0]["seen_by"], warning), ("boss", ""))
        self.post("/api/answer", by="user", id=ident, note="补一句")       # 改口会再次唤醒
        found, _ = self.tb("wait", "--space", "甲", "--me", "boss")      # --me 写在后面也认
        self.assertEqual(found["decisions"][0]["note"], "补一句")
        self.tb("done", ident, "照办", "--revised", "1")
        with self.assertRaisesRegex(client.BoardError, "不能再改"):
            self.post("/api/answer", by="user", id=ident, note="晚了")
        self.tb("task", "甲", "t1", "--add-session", "s1", "--add-pr", "u1")
        card = self.tb("task", "甲", "t1", "--add-session", "s2", "--remove-pr", "u1")[0]["tasks"][0]
        self.assertEqual((card["sessions"], card["prs"]), (["s1", "s2"], []))

    def test_tb_reports_dead_service_instead_of_waiting_silently(self):
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", dead_url(), "--me", "p", "wait", "--space", "甲",
                               "--interval", "0.05", "--give-up", "2"], capture_output=True, env=ENV, timeout=30)
        self.assertEqual(done.returncode, 2)
        self.assertIn("没启动", done.stderr.decode("utf-8"))


def dead_url():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


class ClosedKeyAndStatus(Base):
    def setUp(self):
        super().setUp()
        self.store = Store(self.db)
        self.store.update("p", "甲", intro="一摊事", tasks=[
            {"key": "old", "title": "旧任务", "status": "做完了", "stage": "已合入"}, {"key": "live", "title": "在做"}])
        self.store.update("p", "甲", tasks=[{"key": "old", "state": "done"}])

    def write(self, **fields):
        return self.store.update("p", "甲", tasks=[{"key": "old", **fields}])["tasks"][0]

    def test_closed_key_refuses_new_content_without_state(self):
        for field in ("title", "status", "next", "stage", "waiting_on"):
            with self.subTest(field), self.assertRaisesRegex(ValueError, "old.*已收口.*state=active.*换个 key"):
                self.write(**{field: "撞上来的"})
        card = self.store.task("甲", "old")
        self.assertEqual((card["title"], card["status"], card["state"]), ("旧任务", "做完了", "done"))

    def test_refusal_rolls_back_the_whole_request(self):
        with self.assertRaises(ValueError):
            self.store.update("p", "甲", tasks=[{"key": "live", "status": "不该写进去"}, {"key": "old", "title": "新的"}])
        self.assertEqual(self.store.task("甲", "live")["status"], "")

    def test_closed_card_can_still_be_tidied(self):
        card = self.write(add_prs=["u"], group="第一批", add_related=["live"], add_sessions=["s"])
        self.assertEqual((card["prs"], card["group"], card["related"], card["sessions"], card["state"]),
                         (["u"], "第一批", ["live"], ["s"], "done"))
        self.assertEqual(self.write(title="旧任务", status="做完了")["state"], "done")      # 原样重发，什么也没盖掉

    def test_writing_state_along_is_allowed(self):
        self.assertEqual(self.write(state="done", status="补一句结论")["status"], "补一句结论")
        card = self.write(state="active", title="重新打开", status="又开工")
        self.assertEqual((card["state"], card["title"]), ("active", "重新打开"))

    def test_brief_names_owners_and_closed_keys_only_for_one_space(self):
        self.store.update("p", "乙", intro="另一摊")
        self.store.claim("p", "boss", "甲")
        whole = self.store.brief()
        self.assertEqual({s["name"]: s["owner"] for s in whole["spaces"]}, {"甲": "boss", "乙": ""})
        self.assertNotIn("closed", whole)
        one = self.store.brief("甲")
        self.assertEqual([(s["name"], s["owner"]) for s in one["spaces"]], [("甲", "boss")])
        self.assertEqual(one["closed"], [{"key": "old", "title": "旧任务"}])
        self.assertEqual([t["key"] for t in one["tasks"]], ["live"])


class InboxWithoutSpace(Base):
    """不带 space 的取件只碰自己认领的空间。"""
    def setUp(self):
        super().setUp()
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        for name in ("甲", "乙"):
            client.call(self.url, "/api/update", {"by": "p", "space": name, "intro": "事"})
            client.call(self.url, "/api/message", {"by": "user", "space": name, "text": f"给{name}"})
        client.call(self.url, "/api/claim", {"by": "p", "space": "甲", "session": "boss"})

    def statuses(self):
        return [client.call(self.url, "/api/space", query={"name": n})["loose_messages"][0]["status"] for n in ("甲", "乙")]

    def mcp(self, *args):
        mcp = Mcp(self.url, *args)
        self.addCleanup(mcp.close)
        mcp.request("initialize")
        return mcp

    def tb(self, *args, session=None):
        env = {k: v for k, v in ENV.items() if k != "TB_SESSION"}
        if session:
            env["TB_SESSION"] = session
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, *args],
                              capture_output=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def assert_empty_with_reason(self, got):
        self.assertEqual((got["decisions"], got["messages"]), ([], []))
        self.assertRegex(got["note"], "认领.*space")
        self.assertEqual(self.statuses(), ["saved", "saved"])

    def test_mcp_without_any_name_gets_nothing_and_marks_nothing(self):
        self.assert_empty_with_reason(self.mcp().tool("board_inbox"))

    def test_mcp_with_nothing_claimed_gets_nothing_and_marks_nothing(self):
        self.assert_empty_with_reason(self.mcp("--session", "nobody").tool("board_inbox"))

    def test_mcp_gets_only_claimed_spaces(self):
        got = self.mcp("--session", "boss").tool("board_inbox")
        self.assertEqual([m["space"] for m in got["messages"]], ["甲"])
        self.assertEqual(self.statuses(), ["seen", "saved"])

    def test_tb_with_own_name_gets_only_claimed_spaces(self):
        self.assert_empty_with_reason(self.tb("--me", "nobody", "inbox"))
        self.assertEqual([m["space"] for m in self.tb("--me", "boss", "inbox")["messages"]], ["甲"])
        self.assertEqual(self.statuses(), ["seen", "saved"])

    def test_tb_without_own_name_lists_everything_and_marks_nothing(self):
        got = self.tb("--by", "someone", "inbox")
        self.assertEqual([m["space"] for m in got["messages"]], ["甲", "乙"])
        self.assertRegex(got["note"], "只看")
        self.assertEqual(self.statuses(), ["saved", "saved"])

    def test_tb_without_own_name_marks_nothing_when_a_space_is_given(self):
        # 甲有人认领，乙没人认领：以前不带 --me 取乙，会记在写入者名下
        for space in ("甲", "乙"):
            got = self.tb("--by", "someone", "inbox", "--space", space)
            self.assertEqual([m["space"] for m in got["messages"]], [space])
            self.assertRegex(got["note"], "只看")
        self.assertEqual(self.statuses(), ["saved", "saved"])
        self.tb("inbox", "--space", "乙", session="boss")      # 环境变量里报了自己是谁，和 --me 一样照常记
        self.assertEqual(self.statuses(), ["saved", "seen"])


class Mcp:
    """真的起一个 MCP 子进程，按行收发 JSON-RPC。"""

    def __init__(self, url, *args):
        self.process = subprocess.Popen([sys.executable, str(APP / "mcp_server.py"), "--url", url, *args],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV)
        self.lines, self.ident = queue.Queue(), 0
        self.reader = threading.Thread(target=lambda: [self.lines.put(l) for l in self.process.stdout], daemon=True)
        self.reader.start()

    def send(self, message):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8") + b"\n")
        self.process.stdin.flush()

    def request(self, method, params=None):
        self.ident += 1
        self.send({"id": self.ident, "method": method, "params": params or {}})
        reply = json.loads(self.lines.get(timeout=30).decode("utf-8"))
        assert reply["id"] == self.ident, reply
        return reply

    def tool(self, name, **arguments):
        result = self.request("tools/call", {"name": name, "arguments": arguments})["result"]
        text = result["content"][0]["text"]
        return text if result["isError"] else json.loads(text)

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=15)
        self.reader.join(5)
        self.process.stdout.close()


class Web(Base):
    def test_serves_files_only_from_web_dir(self):
        import http.client
        web = Path(self.tmp.name) / "web"
        (web / "sub").mkdir(parents=True)
        (web / "index.html").write_text("<p>首页</p>", encoding="utf-8")
        (web / "sub" / "app.js").write_text("1", encoding="utf-8")
        secret = Path(self.tmp.name) / "secret.txt"
        secret.write_text("不许读", encoding="utf-8")
        server = make_server(self.db, 0, web_dir=web)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            connection.request("GET", path)          # http.client 原样发送，不替我们消掉 ..
            reply = connection.getresponse()
            out = reply.status, reply.headers["Content-Type"], reply.read().decode("utf-8")
            connection.close()
            return out

        self.assertEqual(get("/"), (200, "text/html; charset=utf-8", "<p>首页</p>"))
        self.assertEqual(get("/sub/app.js?v=1"), (200, "text/javascript; charset=utf-8", "1"))
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/sub/..%2f..%2fsecret.txt", "/..%5csecret.txt",
                     "/" + str(secret).replace("\\", "/"), "/%5c%5chost%5cshare", "//host/share", "/%00",
                     "/sub", "/nope", "/api/nope"):
            status, _, body = get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn("不许读", body, path)
        self.assertEqual(get("/api/spaces")[0], 200)


class McpStdio(Base):
    def test_own_session_name_is_passed_and_claim_is_remembered(self):
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        client.call(url, "/api/update", {"by": "p", "space": "甲", "intro": "事"})
        client.call(url, "/api/message", {"by": "user", "space": "甲", "text": "话"})
        client.call(url, "/api/claim", {"by": "p", "space": "甲", "session": "boss"})
        other, boss, fresh = Mcp(url), Mcp(url, "--session", "boss"), Mcp(url)
        for mcp in (other, boss, fresh):
            self.addCleanup(mcp.close)
            mcp.request("initialize")
        self.assertEqual(other.tool("board_inbox", space="甲")["read_only"], {"甲": "boss"})
        self.assertEqual(boss.tool("board_inbox")["messages"][0]["seen_by"], "boss")
        fresh.tool("board_claim", space="甲", session="next")
        client.call(url, "/api/message", {"by": "user", "space": "甲", "text": "又一句"})
        got = fresh.tool("board_inbox", space="甲")
        self.assertEqual((got["read_only"], got["messages"][-1]["seen_by"]), ({}, "next"))
        client.call(url, "/api/update", {"by": "p", "space": "乙", "intro": "事"})
        fresh.tool("board_claim", space="乙", session="next")
        self.assertEqual([s["owner"] for s in client.call(url, "/api/spaces")["spaces"]], ["next", "next"])
        self.assertTrue(fresh.tool("board_claim", space="乙", session="next", release=True)["released"])
        self.assertEqual(sorted(s["owner"] for s in client.call(url, "/api/spaces")["spaces"]), ["", "next"])
        written = other.tool("board_update", space="甲", tasks=[{"key": "t", "title": "题", "add_prs": ["u"]}])
        other.tool("board_update", space="甲", tasks=[{"key": "t", "state": "planned", "sessions": ["s9"]}])
        client.call(url, "/api/facts/sessions", {"by": "a", "sessions": [{"name": "s9", "state": "running"}]})
        client.call(url, "/api/facts/digest", {"by": "d", "available": True, "results": [
            {"session": "s9", "mark": "1", "summary": "s", "hint": "要你点合并", "kind": "routine"}]})
        self.assertEqual(other.tool("board_status", space="甲")["hints"][0]["hint"], "要你点合并")
        self.assertEqual(written["changed"], {"t": ["created", "prs"]})
        self.assertEqual(other.tool("board_status", space="甲", task="t")["prs"], ["u"])

    def test_handshake_list_and_full_round_trip_against_real_server(self):
        server = subprocess.Popen([sys.executable, str(APP / "server.py"), "--port", "0", "--db", str(self.db)],
                                  stdout=subprocess.PIPE, env=ENV)
        self.addCleanup(lambda: (server.kill(), server.wait(10), server.stdout.close()))
        url = server.stdout.readline().decode("utf-8").strip().split("：", 1)[1]
        mcp = Mcp(url)
        self.addCleanup(mcp.close)
        hello = mcp.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "test-agent", "version": "0"}})["result"]
        self.assertEqual(hello["serverInfo"]["name"], "heimdl")
        mcp.send({"method": "notifications/initialized"})
        names = [t["name"] for t in mcp.request("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["board_status", "board_update", "board_ask", "board_inbox",
                                 "board_resolve", "board_claim"])
        written = mcp.tool("board_update", space="甲", intro="一摊事",
                           tasks=[{"key": "t1", "title": "一"}, {"key": "t2", "title": "二"}])
        self.assertEqual(written, {"ok": True, "space": "甲", "changed": {"t1": ["created"], "t2": ["created"]},
                                   "space_changed": ["created"]})
        self.assertEqual([mcp.tool("board_status", space="甲", task=key)["updated_by"] for key in ("t1", "t2")],
                         ["test-agent", "test-agent"])
        ident = mcp.tool("board_ask", space="甲", task="t1", question="用哪种？", options=["甲案", "乙案"])["id"]
        client.call(url, "/api/answer", {"by": "user", "id": ident, "choice": "乙案", "note": "原话照录"})
        got = mcp.tool("board_inbox", space="甲")["decisions"][0]
        self.assertEqual((got["choice"], got["note"], got["status"]), ("乙案", "原话照录", "seen"))
        self.assertEqual(mcp.tool("board_resolve", id=ident, result="已按乙案")["status"], "processed")
        other = mcp.tool("board_ask", space="甲", question="聊天里会答")["id"]
        chat = mcp.tool("board_resolve", id=other, chat_words="行", result="照做")
        self.assertEqual((chat["status"], chat["changed"]), ("processed", ["answered", "seen", "processed"]))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT via,note FROM decisions WHERE id=?", (other[1:],)).fetchone(),
                             ("chat", "行"))
        self.assertEqual(mcp.tool("board_claim", space="甲", session="ctl")["session"], "ctl")
        self.assertEqual(len(mcp.tool("board_status", space="甲")["tasks"]), 2)
        self.assertEqual(mcp.tool("board_status", space="甲", task="t1")["decisions"][0]["result"], "已按乙案")
        self.assertIn("没有空间", mcp.tool("board_status", space="无"))
        self.assertEqual(mcp.request("nope")["error"]["code"], -32601)

    def test_service_down_gives_clear_error(self):
        mcp = Mcp(dead_url())
        self.addCleanup(mcp.close)
        mcp.request("initialize")
        self.assertEqual(len(mcp.request("tools/list")["result"]["tools"]), 6)
        self.assertIn("任务板服务没启动", mcp.tool("board_status"))


class IdleCards(Base):
    """没绑会话的卡放久了，只在现状速览里提醒 agent。"""
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[
            {"key": "bare", "title": "没人跟"}, {"key": "bound", "title": "绑了会话", "sessions": ["s"]},
            {"key": "waits", "title": "在等前置", "waiting_on": "上游"}, {"key": "asked", "title": "在问他"},
            {"key": "later", "title": "未开工", "state": "planned"}])
        self.store.ask("p", "甲", "？", task="asked", options=["好"])

    def idle(self, space=None):
        return [k for m in self.store.brief(space)["mismatches"] if m["kind"] == "card_idle" for k in m["tasks"]]

    def test_only_an_untouched_active_card_without_anyone_is_reported_after_four_hours(self):
        self.clock.t += 4 * 3600
        self.assertEqual(self.idle(), [])
        self.clock.t += 1
        self.assertEqual(self.idle(), ["bare"])
        item = next(m for m in self.store.brief("甲")["mismatches"] if m["kind"] == "card_idle")
        self.assertEqual((item["loud"], item["space"], item["session"]), (False, "甲", ""))
        self.assertEqual(item["text"], "1 张进行中的卡超过 4 小时没更新，也没绑会话")
        self.store.update("p", "甲", tasks=[{"key": "bare", "title": "没人跟"}])     # 原样重写：看过了，还对
        self.assertEqual(self.idle(), [])

    def test_answered_item_still_counts_and_processing_it_does_not_touch_the_card(self):
        self.store.answer("user", "d1", choice="好")
        self.clock.t += 5 * 3600
        self.assertEqual(self.idle(), ["bare"])
        self.store.done("p", "d1", "办了")
        self.assertCountEqual(self.idle(), ["bare", "asked"])

    def test_page_sees_nothing_of_it(self):
        def page():
            space = self.store.space("甲")
            home = self.store.spaces()["spaces"][0]
            return ([(t["key"], t["mismatches"]) for t in space["tasks"]], space["session_mismatches"],
                    self.store.task("甲", "bare")["mismatches"], home["mismatches"], space["groups"])
        before = page()
        self.clock.t += 5 * 3600
        self.assertEqual(self.idle(), ["bare"])
        after = page()
        self.assertEqual((before[0], before[2:]), (after[0], after[2:]))
        self.assertNotIn("card_idle", json.dumps(after, ensure_ascii=False))


class Delta(Base):
    """MCP 的写返回要短，看现状可以只看增量。HTTP 返回只多字段。"""
    def setUp(self):
        super().setUp()
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        self.post("/api/update", by="p", space="甲", intro="很长的简介" * 10, tasks=[
            {"key": "t1", "title": "任务一", "status": "原来的现状"}, {"key": "t2", "title": "任务二"}])
        self.post("/api/update", by="p", space="乙", intro="另一摊", tasks=[{"key": "x", "title": "别处"}])
        self.mcp = self.session()

    def session(self):
        mcp = Mcp(self.url, "--by", "me")
        self.addCleanup(mcp.close)
        mcp.request("initialize")
        return mcp

    def post(self, path, **body):
        return client.call(self.url, path, body)

    def cursor(self):
        return client.call(self.url, "/api/brief")["cursor"]

    def status(self, **args):
        return self.mcp.tool("board_status", **args)

    def test_update_returns_only_what_changed(self):
        got = self.mcp.tool("board_update", space="甲", tasks=[
            {"key": "t1", "status": "新现状", "title": "任务一"}, {"key": "t3", "title": "新的", "next": "n"}])
        self.assertEqual(got, {"ok": True, "space": "甲",
                               "changed": {"t1": ["status"], "t3": ["created", "next"]}})
        got = self.mcp.tool("board_update", space="甲", summary="到这了", tasks=[{"key": "t1", "status": "新现状"}],
                            messages=[{"task": "t1", "text": "回一句"}])
        self.assertEqual(got, {"ok": True, "space": "甲", "changed": {"t1": []},
                               "space_changed": ["summary"], "messages": ["m1"]})
        got = self.mcp.tool("board_update", space="甲", tasks=[
            {"key": "t1", "next": "a"}, {"key": "t1", "next": "b", "stage": "c"}])
        self.assertEqual(got["changed"], {"t1": ["next", "stage"]})

    def test_http_writes_only_gain_the_rows_they_wrote(self):
        before = self.cursor()
        got = self.post("/api/update", by="p", space="甲", tasks=[{"key": "t1", "next": "n"}])
        self.assertEqual(got["tasks"][0]["next"], "n")
        self.assertEqual(got["wrote"], [[before + 1, "task", "t1", "next"]])

    def test_ask_resolve_claim_are_short(self):
        asked = self.mcp.tool("board_ask", space="甲", task="t1", question="选哪个？", options=["A"])
        self.assertEqual(asked, {"ok": True, "id": "d1", "space": "甲"})
        claimed = self.mcp.tool("board_claim", space="甲", session="boss")
        self.assertEqual(claimed, {"ok": True, "space": "甲", "session": "boss"})
        done = self.mcp.tool("board_resolve", id="d1", chat_words="行", result="照做")
        self.assertEqual(done, {"ok": True, "id": "d1", "status": "processed",
                                "changed": ["answered", "seen", "processed"]})
        freed = self.mcp.tool("board_claim", space="甲", session="boss", release=True)
        self.assertEqual(freed, {"ok": True, "space": "甲", "session": "boss", "released": True})

    def test_resolve_carries_revised_and_reports_what_really_happened(self):
        self.mcp.tool("board_ask", space="甲", question="？", options=["A", "B"])
        self.post("/api/answer", by="user", id="d1", choice="A")
        got = self.mcp.tool("board_resolve", id="d1", chat_words="还是 B")
        self.assertEqual((got["status"], got["revised"], got["changed"]), ("seen", 1, ["reanswered", "seen"]))
        got = self.mcp.tool("board_resolve", id="d1", result="办了", revised=1)
        self.assertEqual((got["status"], got["changed"]), ("processed", ["processed"]))

    def test_writes_carry_current_mismatches_only_when_there_are_some(self):
        self.assertNotIn("mismatches", self.mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "next": "n"}]))
        self.post("/api/facts/sessions", by="adapter", sessions=[{"name": "s", "state": "done"}])
        got = self.mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "sessions": ["s"]}])
        self.assertEqual(got["mismatches"], [{"kind": "ended", "tasks": ["t1"], "text": got["mismatches"][0]["text"]}])
        self.assertIn("已经结束", got["mismatches"][0]["text"])
        asked = self.mcp.tool("board_ask", space="甲", question="？", options=["好"])
        self.assertEqual(asked["mismatches"][0]["kind"], "ended")

    def test_overview_has_cursor_and_no_empty_fields_and_detail_has_no_cursor(self):
        got = self.status()
        self.assertEqual(got["cursor"], self.cursor())
        self.assertNotRegex(json.dumps(got, ensure_ascii=False), r'(""|\[\]|\{\}|null)')
        self.assertEqual([s["name"] for s in got["spaces"]], sorted(["甲", "乙"]))
        self.assertNotIn("cursor", self.status(space="甲", task="t1"))

    def test_nothing_new_is_tiny_and_own_writes_list_only_names(self):
        start = self.status()["cursor"]
        self.assertEqual(self.status(since=start), {"cursor": start})
        self.mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "status": "我写的"}])
        self.assertEqual(self.status(since=start), {"cursor": self.cursor(), "own": ["甲/t1：现状"]})
        middle = self.cursor()
        self.mcp.tool("board_ask", space="甲", question="？", options=["好"])
        self.mcp.tool("board_resolve", id="d1", chat_words="好", result="办了")
        self.assertEqual(self.status(since=middle), {"cursor": self.cursor(), "own": ["甲 d1：提问、记答复、处理"]})

    def test_others_changes_keep_the_last_per_field_and_space_only_narrows_open_items(self):
        start = self.status()["cursor"]
        for text in ("第一版", "第二版"):
            self.post("/api/update", by="other", space="甲", tasks=[{"key": "t1", "status": text}])
        self.post("/api/update", by="other", space="乙", tasks=[{"key": "x", "next": "别处的"}])
        self.post("/api/ask", by="other", space="甲", task="t2", question="要不要？" + "长" * 80, options=["要"],
                  background="背景全文不该带")
        self.post("/api/message", by="user", space="甲", text="他的话" + "长" * 80)
        self.post("/api/ask", by="other", space="乙", question="乙的事？", options=["要"])
        got = self.status(space="甲", since=start)
        lines = "\n".join(got["changes"])
        self.assertIn("甲/t1 · other：现状：第二版", lines)
        self.assertNotIn("第一版", lines)
        self.assertIn("乙/x · other：下一步：别处的", lines)        # space 不过滤变化
        self.assertIn("甲/t2 d1 · other：", lines)
        self.assertEqual([o.split("：")[0] for o in got["open"]], ["d1 等他定 甲/t2", "m1 已保存 甲"])
        self.assertTrue(all(len(o.split("：", 1)[1]) <= 41 for o in got["open"]))
        self.assertNotIn("背景全文不该带", json.dumps(got, ensure_ascii=False))
        self.assertEqual(got["cursor"], self.cursor())
        self.assertEqual(client.call(self.url, "/api/space", query={"name": "甲"})["loose_messages"][0]["status"], "saved")
        again = self.status(space="甲", since=got["cursor"])
        self.assertNotIn("changes", again)
        self.assertEqual(again["open"], got["open"])

    def test_two_sessions_writing_the_same_card_each_see_the_other(self):
        second = self.session()
        start = self.status()["cursor"]
        self.mcp.tool("board_update", space="甲", tasks=[{"key": "t1", "status": "一号写的"}])
        second.tool("board_update", space="甲", tasks=[{"key": "t1", "status": "二号写的"}])
        for mcp, theirs in ((self.mcp, "二号写的"), (second, "一号写的")):
            got = mcp.tool("board_status", since=start)
            self.assertEqual((got["own"], len(got["changes"])), (["甲/t1：现状"], 1))
            self.assertTrue(got["changes"][0].endswith("现状：" + theirs), got["changes"])

    def test_claim_handover_and_changed_answer_collapse_to_one_line(self):
        start = self.status()["cursor"]
        self.post("/api/claim", by="o", space="甲", session="first")
        self.post("/api/claim", by="o", space="甲", session="second")
        self.post("/api/ask", by="o", space="甲", question="？", options=["A", "B"])
        self.post("/api/answer", by="user", id="d1", choice="A")
        self.post("/api/answer", by="user", id="d1", choice="B")
        lines = self.status(since=start)["changes"]
        self.assertEqual(["会话 second" in x for x in lines if "开始负责" in x], [True])
        self.assertEqual(["「B」" in x for x in lines if "答复" in x], [True])

    def test_since_reads_every_page(self):
        start = self.status()["cursor"]
        store = Store(self.db)
        store.update("other", "甲", tasks=[{"key": "t2", "next": "第一页的"}])
        for i in range(520):
            store.update("other", "甲", tasks=[{"key": "t1", "status": f"第{i}次"}])
        got = self.status(since=start)
        self.assertEqual(got["changes"], ["甲/t2 · other：下一步：第一页的", "甲/t1 · other：现状：第519次"])
        self.assertEqual(got["cursor"], self.cursor())

    def test_a_write_landing_mid_read_waits_for_the_next_call(self):
        start = self.status()["cursor"]

        def fake(path, real):
            got = real()
            if path == "/api/brief":
                self.post("/api/update", by="other", space="甲", tasks=[{"key": "t1", "status": "半路写的"}])
            return got
        with self.patched(fake):
            first = mcp_server.run_tool(self.url, "board_status", {"since": start}, "me", None, set())
        self.assertEqual(first, {"cursor": start})      # 和它给的待办、对不上是同一时点
        self.assertEqual(self.status(since=start)["changes"], ["甲/t1 · other：现状：半路写的"])

    def test_a_pr_on_two_cards_is_one_line_naming_both(self):
        url = "http://x/pull/7"
        self.post("/api/update", by="p", space="甲", tasks=[{"key": k, "prs": [url]} for k in ("t1", "t2")])

        def read(ci):
            self.post("/api/facts/prs", by="github", prs=[{"url": url, "state": "open", "ci": ci}])
        read("pending")
        start = self.status()["cursor"]
        read("failed")
        read("passed")
        self.assertEqual(self.status(since=start)["changes"], ["甲/t1、甲/t2 · github：PR #7：打开，CI 通过"])

    def test_a_cursor_from_nowhere_is_not_read_as_no_change(self):
        for bad in (10 ** 9, -1):
            got = self.status(since=bad)
            self.assertEqual(list(got), ["note"])
            self.assertIn("无效", got["note"])

    def test_cli_can_set_what_a_task_waits_for(self):
        for flags, expected in ((["--waits-for", "t2"], ["t2"]), (["--remove-waits-for", "t2"], []),
                                (["--add-waits-for", "t2"], ["t2"])):
            done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, "task", "甲", "t1", *flags],
                                  capture_output=True, env=ENV, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            self.assertEqual(json.loads(done.stdout.decode("utf-8"))["tasks"][0]["waits_for"], expected)
        line = [c["text"] for c in client.call(self.url, "/api/task", query={"space": "甲", "task": "t1"})["changes"]]
        self.assertIn("在等任务：「任务二」", line)

    def test_brief_lists_his_open_messages_without_marking_them_seen(self):
        self.post("/api/message", by="user", space="甲", task="t1", text="他的话")
        self.post("/api/message", by="p", space="甲", text="回话不算")
        self.assertEqual(client.call(self.url, "/api/brief")["messages"],
                         [{"id": "m1", "space": "甲", "task": "t1", "text": "他的话", "status_text": "已保存"}])
        self.assertEqual(client.call(self.url, "/api/brief", query={"space": "乙"})["messages"], [])

    def patched(self, fake):
        return mock.patch.object(mcp_server, "call", lambda url, path, body=None, query=None:
                                 fake(path, lambda: client.call(url, path, body, query)))

    def test_a_write_stays_successful_when_mismatches_cannot_be_read(self):
        def fake(path, real):
            if path == "/api/brief":
                raise client.Unreachable("断了")
            got = real()
            got.pop("mismatches", None)     # 当作服务没带这个字段，才会另读一次
            return got
        with self.patched(fake):
            got = mcp_server.run_tool(self.url, "board_update", {"space": "甲", "tasks": [{"key": "t1", "next": "n"}]},
                                      "me", None, set())
        self.assertEqual(got, {"ok": True, "space": "甲", "changed": {"t1": ["next"]},
                               "mismatches_unavailable": True})

    def test_a_page_that_fails_gives_no_cursor(self):
        store = Store(self.db)
        for i in range(520):
            store.update("other", "甲", tasks=[{"key": "t1", "status": f"第{i}次"}])
        pages = []

        def fake(path, real):
            if path == "/api/changes":
                pages.append(path)
                if len(pages) == 2:
                    raise client.Unreachable("断了")
            return real()
        with self.patched(fake), self.assertRaises(client.BoardError):
            mcp_server.run_tool(self.url, "board_status", {"since": 0}, "me", None, set())

    def test_an_old_server_gets_full_replies_and_no_half_delta(self):
        def fake(path, real):
            got = real()
            for name in ("wrote", "cursor", "messages"):
                got.pop(name, None)
            return got
        with self.patched(fake):
            written = mcp_server.run_tool(self.url, "board_update",
                                          {"space": "甲", "tasks": [{"key": "t1", "next": "n"}]}, "me", None, set())
            got = mcp_server.run_tool(self.url, "board_status", {"since": 0}, "me", None, set())
        self.assertEqual(written["tasks"][0]["next"], "n")
        self.assertEqual(list(got), ["note"])
        self.assertIn("旧版", got["note"])


class Contradictions(Base):
    """转圈只留给真在做的行；自相矛盾的卡在速览和写返回里告诉写的人，页面不加标志。"""
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "t", "title": "任务"}])

    def put(self, key="t", **fields):
        self.clock.t += 1
        self.store.update("p", "甲", tasks=[{"key": key, **fields}])

    def card(self, key="t"):
        return next(c for c in self.store.space("甲")["tasks"] if c["key"] == key)

    def kinds(self, key="t"):
        return sorted(m["kind"] for m in self.store.brief("甲")["mismatches"] if key in m["tasks"])

    def session(self, name, state, question=""):
        self.store.report_sessions("adapter", [{"name": name, "state": state, "question": question,
                                                "updated_at": self.clock.t}])

    def pr(self, url, state):
        self.clock.t += 1
        self.store.report_prs("github", [{"url": url, "state": state, "ci": "passed"}])

    def test_a_stage_that_says_finished_stops_the_spinner_until_the_card_is_closed(self):
        for stage in ("已合入", "已结票", "已合入，待结票", "已收口", "已完成", "done", "Merged", "shipped",
                      "completed", "finished", "released"):
            with self.subTest(stage):
                self.put(stage=stage)
                self.assertEqual((self.card()["display_state"], self.kinds()), ("stalled", ["stage_done"]))
        self.put(state="done")
        self.assertEqual((self.card()["display_state"], self.kinds()), ("done", []))

    def test_a_stage_that_says_waiting_is_drawn_as_waiting_without_waiting_on(self):
        for stage in ("等上游", "在等评审", "待复核", "waiting CI", "Blocked by X", "pending CI", "wait: review",
                      "awaiting PR"):
            with self.subTest(stage):
                self.put(stage=stage)
                self.assertEqual((self.card()["display_state"], self.kinds()), ("waiting", []))

    def test_lookalikes_keep_spinning_and_are_not_nagged(self):
        for stage in ("已合 fork", "一半已合入", "方案已定稿", "在改", "donee", "merge fix", "undone", "waitlist UI",
                      "待办页在改", "等级页在改", "已完成一半", "已完成度修复", "已完成部分"):
            with self.subTest(stage):
                self.put(stage=stage)
                self.assertEqual((self.card()["display_state"], self.kinds()), ("running", []))

    def test_only_a_bare_wait_is_asked_for_whom(self):
        for stage in ("等", "在等", "在等待", "等待中", "等。", "待", "waiting", "Blocked...", "pending"):
            with self.subTest(stage):
                self.put(stage=stage, waiting_on="")
                self.assertEqual(self.kinds(), ["stage_bare_wait"])
                self.put(waiting_on="owner 的答复")
                self.assertEqual(self.kinds(), [])

    def test_saying_in_progress_while_still_marked_waiting(self):
        self.put(waiting_on="上游评审", stage="等上游")
        self.assertEqual(self.kinds(), [])
        self.put(waiting_on="上游评审", stage="在等评审")
        self.assertEqual(self.kinds(), [])
        for stage in ("在改", "working", "in progress", "doing"):
            with self.subTest(stage):
                self.put(stage=stage)
                self.assertEqual(self.kinds(), ["stale_wait"])
        for stage in ("在线调试", "在途订单修复"):
            with self.subTest(stage):
                self.put(stage=stage)
                self.assertEqual(self.kinds(), [])
        self.put(waiting_on="")
        self.assertEqual(self.kinds(), [])

    def test_a_stopped_session_with_a_question_left_is_waiting_not_spinning(self):
        self.put(sessions=["s"])
        self.session("s", "done", "要不要合？")
        self.assertEqual(self.card()["display_state"], "waiting")
        self.assertEqual(self.store.spaces()["spaces"][0]["running"], 0)

    def test_unreadable_sessions_on_cards_not_being_worked_are_not_reported(self):
        for state in ("planned", "paused"):
            with self.subTest(state):
                self.put(state=state, sessions=["ghost"])
                self.assertEqual(self.kinds(), [])

    def test_only_active_cards_are_checked(self):
        self.session("s", "done")
        for state in ("planned", "paused", "done"):
            for stage in ("等", "已合入"):
                with self.subTest(state=state, stage=stage):
                    self.put(state=state, stage=stage, sessions=["s"])
                    self.assertEqual((self.card()["display_state"], self.kinds()), (state, []))

    def test_stopped_sessions_stop_the_spinner_and_each_is_named(self):
        self.put(sessions=["a", "b"])
        self.session("a", "done")
        self.session("b", "running")
        self.assertEqual((self.card()["display_state"], self.kinds()), ("running", ["hanging"]))
        item = self.store.brief("甲")["mismatches"][0]
        self.assertEqual(item["session"], "a")
        self.assertIn("remove_sessions", item["text"])
        self.session("b", "failed")
        self.assertEqual((self.card()["display_state"], self.kinds()), ("stalled", ["ended"]))
        self.assertIn("remove_sessions", self.store.brief("甲")["mismatches"][0]["text"])
        self.assertNotIn("remove_sessions", self.card()["mismatches"][0]["text"])       # 页面上的话不变
        self.put(waiting_on="上游")
        self.assertEqual((self.card()["display_state"], self.kinds()), ("waiting", ["ended"]))

    def test_a_session_that_cannot_be_read_is_not_called_stopped(self):
        self.put(sessions=["ghost"])
        self.assertEqual(self.card()["display_state"], "running")

    def test_merged_prs_are_mentioned_only_until_the_card_is_written_again(self):
        one, two = "http://x/pull/1", "http://x/pull/2"
        self.put(prs=[one, two])
        self.pr(one, "open")
        self.pr(two, "open")
        self.pr(one, "merged")
        self.assertEqual(self.kinds(), [])          # 还有一个开着
        self.pr(two, "closed")
        self.assertEqual(self.kinds(), ["prs_merged"])
        self.assertEqual(self.card()["display_state"], "running")
        self.put(next="开下一个 PR")                 # 写过就算知道了
        self.assertEqual(self.kinds(), [])
        self.clock.t += 1                          # 合入之后只是 CI 又变了，不算新的合入
        self.store.report_prs("github", [{"url": one, "state": "merged", "ci": "pending"}])
        self.assertEqual(self.kinds(), [])

    def test_merged_prs_are_not_mentioned_for_a_card_that_says_it_is_waiting(self):
        url = "http://x/pull/1"
        for fields in ({"waiting_on": "上游"}, {"stage": "等提上游"}):
            with self.subTest(fields):
                self.put(prs=[url], waiting_on="", stage="")
                self.put(**fields)
                self.pr(url, "open")
                self.pr(url, "merged")
                self.assertEqual(self.kinds(), [])

    def test_a_card_waiting_by_its_stage_is_not_called_idle(self):
        self.put(stage="等上游")
        self.clock.t += 5 * 3600
        self.assertEqual(self.kinds(), [])
        self.put(stage="在改")
        self.clock.t += 5 * 3600
        self.assertEqual(self.kinds(), ["card_idle"])

    def test_a_session_says_which_cards_it_is_on(self):
        for key, fields in (("t", {"sessions": ["s"]}), ("w", {"title": "等着的", "sessions": ["s"], "stage": "等上游"}),
                            ("p", {"title": "没开工", "sessions": ["s"], "state": "planned"})):
            self.put(key, **fields)
        self.session("s", "running")
        for key in ("t", "w", "p"):
            self.assertEqual(self.card(key)["facts"][0]["doing"], ["任务"], key)
        self.assertEqual(self.store.task("甲", "p")["facts"][0]["doing"], ["任务"])
        self.session("s", "done")
        self.assertNotIn("doing", self.card("p")["facts"][0])

    def test_page_gets_no_new_marks(self):
        self.put(sessions=["a", "b"], stage="已合入")
        self.session("a", "done")
        self.session("b", "running")
        view = self.store.space("甲")
        self.assertEqual((view["tasks"][0]["mismatches"], view["session_mismatches"],
                          self.store.spaces()["spaces"][0]["mismatches"]), ([], [], 0))
        self.assertEqual(self.store.spaces()["spaces"][0]["running"], 0)


class WriteReminders(Base):
    """写接口的返回直接带上这个空间的矛盾：命令行、HTTP、MCP 都拿得到。"""
    def setUp(self):
        super().setUp()
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"

    def post(self, path, **body):
        return client.call(self.url, path, body)

    def test_every_write_reply_lists_them_and_update_still_starts_with_space(self):
        got = self.post("/api/update", by="p", space="甲", intro="事", tasks=[{"key": "t", "title": "题"}])
        self.assertEqual(got["mismatches"], [])
        got = self.post("/api/update", by="p", space="甲", tasks=[{"key": "t", "stage": "done"}])
        self.assertEqual([(m["kind"], m["tasks"]) for m in got["mismatches"]], [("stage_done", ["t"])])
        tb = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", self.url, "task", "甲", "t", "--next", "n"],
                            capture_output=True, env=ENV, timeout=30)
        self.assertIn('"space"', tb.stdout.decode("utf-8")[:20])     # 有脚本靠开头这几个字判断写成没有
        self.assertIn("stage_done", tb.stdout.decode("utf-8"))
        for path, body in (("/api/ask", {"space": "甲", "question": "？"}), ("/api/claim", {"space": "甲", "session": "boss"}),
                           ("/api/answer", {"id": "d1", "note": "好", "via": "chat"}), ("/api/done", {"id": "d1", "result": "办了"}),
                           ("/api/release", {"space": "甲", "session": "boss"})):
            with self.subTest(path):
                self.assertEqual([m["kind"] for m in self.post(path, by="p", **body)["mismatches"]], ["stage_done"])

    def test_a_write_stays_successful_when_the_check_itself_fails(self):
        self.post("/api/update", by="p", space="甲", intro="事")
        with mock.patch.object(Store, "brief", side_effect=RuntimeError("坏了")):
            got = self.post("/api/update", by="p", space="甲", tasks=[{"key": "t", "title": "题"}])
        self.assertEqual((got["mismatches_unavailable"], got["tasks"][0]["key"]), (True, "t"))
        self.assertNotIn("mismatches", got)

    def test_the_mcp_reply_carries_the_same_reminders(self):
        mcp = Mcp(self.url, "--by", "x")
        self.addCleanup(mcp.close)
        mcp.request("initialize")
        got = mcp.tool("board_update", space="甲", intro="事", tasks=[{"key": "t", "title": "题", "stage": "merged"}])
        self.assertEqual([(m["kind"], m["tasks"]) for m in got["mismatches"]], [("stage_done", ["t"])])
        self.assertNotIn("mismatches", mcp.tool("board_update", space="甲", tasks=[{"key": "t", "state": "done"}]))


class Tucked(Base):
    """空间页：在等的行收起来；球在他手里、有事没处理完的不收。"""
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock, user="Sam")
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "t", "title": "任务"}])

    def put(self, key="t", **fields):
        self.clock.t += 1
        self.store.update("p", "甲", tasks=[{"key": key, "title": key, **fields}])

    def tucked(self):
        return self.store.space("甲")["tucked"]

    def session(self, name, state, question=""):
        self.store.report_sessions("adapter", [{"name": name, "state": state, "question": question,
                                                "updated_at": self.clock.t}])

    def test_only_waiting_rows_are_tucked_and_stay_in_their_group_list(self):
        self.put("t", stage="在改")
        self.put("w", stage="等上游")
        self.put("q", stage="等上游", state="planned")
        self.put("s", stage="已合入")
        self.assertEqual(self.tucked(), {"w": "上游"})
        self.assertIn("w", self.store.space("甲")["groups"][0]["tasks"])      # 旧页面照常能看到

    def test_the_target_is_read_from_the_short_note_first(self):
        for stage, wait, target in (("等上游", "维护者审和 owner", "上游"), ("等 owner 答复", "", "owner"),
                                    ("等检查", "", "检查"), ("", "CI 跑完", "检查"), ("等导入先合", "导入合入上游", "上游"),
                                    ("等试用", "有人在手机上试", "其他")):
            with self.subTest(stage=stage, wait=wait):
                self.put(stage=stage, waiting_on=wait)
                self.assertEqual(self.tucked(), {"t": target})

    def test_rows_where_the_ball_is_with_him_are_not_tucked(self):
        for fields in ({"stage": "等你定"}, {"stage": "等对齐", "waiting_on": "Sam 对齐，再由他跟 owner 谈"},
                       {"waiting_on": "Sam 跟 owner 谈"}, {"stage": "等你和 owner 聊"},
                       {"stage": "等上游", "next": "你定了拆不拆两步再改"}, {"stage": "等拍板"}):
            with self.subTest(**fields):
                self.put(**{"stage": "", "waiting_on": "", "next": "", **fields})
                self.assertEqual(self.tucked(), {})
        self.put(stage="等 owner 答复", waiting_on="owner 私下回信", next="owner 点头后再写", status="你定了现在修")
        self.assertEqual(self.tucked(), {"t": "owner"})      # owner 是上游的人；现状里的“你”是过去的事

    def test_anything_unfinished_keeps_the_row_out(self):
        self.put(stage="等上游")
        ident = self.store.ask("p", "甲", "？", task="t", options=["好"])["id"]
        self.assertEqual(self.tucked(), {})
        self.store.answer("Sam", ident, choice="好")
        self.assertEqual(self.tucked(), {})                  # 答了还没处理
        self.store.done("p", ident, "办了")
        self.assertEqual(self.tucked(), {"t": "上游"})
        note = self.store.message("Sam", "甲", "话", task="t")["id"]
        self.assertEqual(self.tucked(), {})
        self.store.done("p", note, "回了")
        self.assertEqual(self.tucked(), {"t": "上游"})
        self.put(sessions=["s"])
        self.session("s", "running", "要不要这样？")
        self.assertEqual(self.tucked(), {})
        self.session("s", "running")
        self.assertEqual(self.tucked(), {"t": "上游"})


class ChatQuestionOnBoard(Base):
    """负责人在聊天里问了他、自己也把事挂上板了（session 填的是提问题的会话），不再报“没挂”。"""
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        for space in ("甲", "乙"):
            self.store.update("h", space, intro="事", tasks=[{"key": "t", "title": "题"}])
            self.store.claim("h", "boss", space)

    def chat(self, question="要你定一件事"):
        self.store.report_sessions("h", [{"name": "boss", "state": "done", "question": question,
                                          "updated_at": self.clock.t}])

    def alarms(self):
        return [m["kind"] for space in ("甲", "乙") for m in self.store.space(space)["session_mismatches"]]

    def test_its_own_open_item_covers_the_question_in_every_space_it_runs(self):
        self.chat()
        self.assertEqual(self.alarms(), ["waiting_unasked", "waiting_unasked"])
        ident = self.store.ask("h", "甲", "？", task="t", session="worker", options=["好"])["id"]
        self.assertEqual(self.alarms(), [])
        self.clock.t += 100
        self.store.answer("user", ident, choice="好")
        self.assertEqual(self.alarms(), [])                 # 他答了，这句问话也就过去了
        self.store.done("h", ident, "办了")
        self.clock.t += 100
        self.chat("又有一件要你定")
        self.assertEqual(self.alarms(), ["waiting_unasked", "waiting_unasked"])

    def test_someone_elses_item_does_not_cover_it(self):
        self.store.ask("other", "甲", "？", session="worker")
        self.chat()
        self.assertEqual(self.alarms(), ["waiting_unasked", "waiting_unasked"])


class Waits(Base):
    """等哪些任务：填的、从文字里认的；有结果就露出来，认不出就提醒。"""
    PR = "https://github.com/u/r/pull/{}"

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock, user="Sam")
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "a", "title": "导入停止"}, {"key": "b", "title": "封面图"}])

    def put(self, key, **fields):
        self.clock.t += 1
        self.store.update("p", "甲", tasks=[{"key": key, **fields}])

    def view(self):
        return self.store.space("甲")

    def card(self, key):
        return next(c for c in self.view()["tasks"] if c["key"] == key)

    def kinds(self, key):
        return sorted(m["kind"] for m in self.store.brief("甲")["mismatches"] if key in m["tasks"])

    def pr(self, number, state, ci="passed", **more):
        self.store.report_prs("github", [{"url": self.PR.format(number), "state": state, "ci": ci, **more}])

    def test_field_adds_removes_and_says_who(self):
        self.put("c", title="设置页", waits_for=["a", "a"])
        self.put("c", add_waits_for=["b"])
        card = self.card("c")
        self.assertEqual(card["waits_for"], ["a", "b"])
        self.assertEqual(card["waits"], [{"key": "a", "title": "导入停止", "done": False},
                                         {"key": "b", "title": "封面图", "done": False}])
        self.assertEqual((card["display_state"], card["ready"]), ("waiting", False))
        self.assertEqual(self.view()["tucked"], {"c": "「导入停止」等 2 件"})
        self.put("c", remove_waits_for=["a"])
        self.assertEqual(self.view()["tucked"], {"c": "「封面图」"})
        self.assertEqual((self.card("a")["blocks"], self.card("b")["blocks"]), (0, 1))

    def test_bad_targets_are_refused_and_nothing_is_written(self):
        self.store.update("p", "乙", intro="另一摊", tasks=[{"key": "far", "title": "远"}])
        for item, word in (({"key": "a", "waits_for": ["a"]}, "自己"), ({"key": "a", "waits_for": ["nope"]}, "waiting_on"),
                           ({"key": "a", "add_waits_for": ["far"]}, "waiting_on")):
            with self.subTest(item), self.assertRaisesRegex(ValueError, word):
                self.store.update("p", "甲", tasks=[{"key": "a", "status": "写了吗"}, item])
        self.assertEqual(self.card("a")["status"], "")
        self.put("a", waits_for=["b"])
        with self.assertRaisesRegex(ValueError, "互相等"):
            self.put("b", waits_for=["a"])
        # 同一请求里先用后建是合法的
        self.store.update("p", "甲", tasks=[{"key": "c", "title": "丙", "waits_for": ["d"]}, {"key": "d", "title": "丁"}])
        with self.assertRaisesRegex(ValueError, "互相等"):
            self.store.update("p", "甲", tasks=[{"key": "d", "waits_for": ["c"]}])

    def test_all_done_brings_the_card_out_and_keeps_saying_so_until_cleared(self):
        self.put("c", title="设置页", waits_for=["a", "b"])
        self.put("a", state="done")
        self.assertEqual((self.view()["tucked"], self.kinds("c")), ({"c": "「封面图」"}, []))
        got = self.store.update("p", "甲", tasks=[{"key": "b", "state": "done"}])
        self.assertTrue(got)
        card = self.card("c")
        self.assertEqual((card["ready"], card["display_state"], self.view()["tucked"]), (True, "stalled", {}))
        self.assertEqual(self.kinds("c"), ["waits_done"])
        self.put("c", status="补一句别的")                     # 写过别的也不能缩回去
        self.assertEqual((self.card("c")["display_state"], self.view()["tucked"]), ("stalled", {}))
        self.put("c", waiting_on="owner 的答复")               # 还有外部的事：仍在等，但不收起
        self.assertEqual((self.card("c")["display_state"], self.view()["tucked"]), ("waiting", {}))
        self.put("c", waiting_on="", stage="在改")             # 已经接着做了：照常转，只提醒清掉
        self.assertEqual((self.card("c")["display_state"], self.kinds("c")), ("running", ["waits_done"]))
        self.put("c", waits_for=[])
        self.assertEqual(self.kinds("c"), [])

    def test_a_pr_number_points_at_the_card_that_has_it(self):
        self.put("a", prs=[self.PR.format(31)])
        self.pr(31, "draft")
        self.put("c", title="设置页", stage="等 #31 先合", waiting_on="#31 合入上游")
        card = self.card("c")
        self.assertEqual(card["waits"], [{"key": "a", "title": "导入停止", "done": False}])
        # waiting_on 里写着等合入：提醒挪进 waits_for_prs
        self.assertEqual((self.view()["tucked"], self.card("a")["blocks"], self.kinds("c")), ({"c": "「导入停止」"}, 1, ["wait_move"]))
        self.pr(31, "merged")
        card = self.card("c")
        self.assertEqual((card["passed"], card["ready"], card["display_state"]), (["#31 已合入"], False, "waiting"))
        self.assertEqual((self.view()["tucked"], self.card("a")["blocks"]), ({}, 1))      # 卡没收口就还挡着
        self.assertEqual(self.kinds("c"), ["waits_done"])

    def test_a_finished_card_does_not_mean_its_pr_is_merged(self):
        self.put("a", prs=[self.PR.format(32)])
        self.pr(32, "open")
        self.put("a", state="done")
        self.put("c", title="设置页", stage="等 #32 先合")
        self.assertEqual((self.card("c")["passed"], self.view()["tucked"]), ([], {"c": "「导入停止」"}))
        self.assertIn(self.PR.format(32), self.store.prs()["prs"])          # 点名的 PR 继续读
        self.clock.t += 3600                                                  # 读数过时：认不准就露着
        self.assertEqual((self.view()["tucked"], self.kinds("c")), ({}, ["wait_unknown"]))

    def test_what_cannot_be_told_is_shown_and_asked_about(self):
        for stage, wait in (("等 #32 先合", ""), ("等前一个", ""), ("", "上一个合了再说")):
            with self.subTest(stage=stage, wait=wait):
                self.put("b", stage=stage, waiting_on=wait)
                self.assertEqual((self.view()["tucked"], self.kinds("b")), ({}, ["wait_unknown"]))
        self.put("b", stage="等", waiting_on="")
        self.assertEqual((self.view()["tucked"], self.kinds("b")), ({}, ["stage_bare_wait"]))
        self.put("b", stage="等", waits_for=["a"])
        self.assertEqual((self.view()["tucked"], self.kinds("b")), ({"b": "「导入停止」"}, []))

    def test_task_names_in_waiting_on_are_recognised_only_when_all_match(self):
        self.put("c", title="设置页", stage="等前面做完", waiting_on="导入停止、封面图")
        self.assertEqual([w["key"] for w in self.card("c")["waits"]], ["a", "b"])
        self.assertEqual(self.kinds("c"), [])
        self.put("c", waiting_on="封面图库上线", stage="等封面图库")
        self.assertEqual((self.card("c")["waits"], self.view()["tucked"]), ([], {"c": "其他"}))

    def test_a_task_name_with_punctuation_and_a_side_note_still_links(self):
        self.put("c", title="离线记的菜谱不丢、不重复", prs=[self.PR.format(31)])
        self.pr(31, "draft")
        self.put("b", stage="等离线菜谱先合", waiting_on="离线记的菜谱不丢、不重复（#31）")
        self.put("a", stage="等周计划先合", waiting_on="离线记的菜谱不丢、不重复（#33）")      # 33 没有卡绑：当 issue 号
        for key in ("a", "b"):
            self.assertEqual([w["key"] for w in self.card(key)["waits"]], ["c"], key)
        self.assertEqual((self.kinds("a"), self.kinds("b"), sorted(self.view()["tucked"])), ([], [], ["a", "b"]))
        self.assertEqual(self.card("c")["blocks"], 2)
        self.pr(31, "merged")
        self.assertEqual((sorted(self.view()["tucked"]), self.kinds("b")), (["a"], ["waits_done"]))

    def test_his_turn_can_also_be_written_in_status(self):
        self.put("b", stage="等答复", status="等 sam 跟 owner 谈")
        self.assertEqual(self.view()["tucked"], {})
        self.put("b", status="你定了现在修")
        self.assertEqual(self.view()["tucked"], {"b": "其他"})

    def test_a_queued_card_comes_out_when_it_is_his_turn_or_unblocked(self):
        self.put("c", title="第三批", state="planned", waits_for=["a"])
        self.assertEqual(self.view()["queued"], ["c"])
        self.put("c", stage="等你定")
        self.assertEqual(self.view()["queued"], [])
        self.put("c", stage="")
        self.put("a", state="done")
        self.assertEqual((self.view()["queued"], self.kinds("c")), ([], ["waits_done"]))

    def test_pr_review_and_conflict_are_kept_and_go_stale_with_the_rest(self):
        self.put("a", prs=[self.PR.format(7)])
        self.pr(7, "open", review="approved", mergeable="conflicting")
        fact = self.card("a")["pr_facts"][0]
        self.assertEqual((fact["review"], fact["conflict"]), ("approved", True))
        self.pr(7, "open", mergeable="unknown")
        self.assertEqual((self.card("a")["pr_facts"][0]["review"], self.card("a")["pr_facts"][0]["conflict"]), ("", False))
        self.pr(7, "open", review="approved", mergeable="conflicting")
        self.clock.t += 3600
        fact = self.card("a")["pr_facts"][0]
        self.assertEqual((fact["state"], fact["review"], fact["conflict"]), ("unreadable", "", False))

    def test_queued_and_paused_cards_come_out_for_the_same_reasons(self):
        self.put("b", prs=[self.PR.format(5)])
        self.pr(5, "closed")
        for fields in ({"status": "等 Sam 跟 owner 谈"}, {"next": "请你定"}, {"stage": "等 #5 先合"},
                       {"stage": "等前一个"}):
            for state in ("planned", "paused"):
                with self.subTest(state=state, **fields):
                    self.put("a", state=state, **{"status": "", "next": "", "stage": "", **fields})
                    self.assertNotIn("a", self.view()["queued"])
        self.put("b", state="done")
        self.put("a", state="paused", stage="", waits_for=["b"])
        self.assertEqual(self.kinds("a"), ["waits_done"])

    def test_each_card_keeps_its_own_wait_reminder_in_the_write_reply(self):
        self.put("a", waits_for=["b"])
        self.put("b", state="done")
        self.put("c", title="设置页", stage="等 #999 先合")
        self.put("d", title="丁", stage="等前一个")
        got = self.store.brief("甲")["mismatches"]
        texts = {tuple(m["tasks"]): m["text"] for m in got if m["kind"] in ("waits_done", "wait_unknown")}
        self.assertEqual(sorted(texts), [("a",), ("c",), ("d",)])
        self.assertIn("#999", texts[("c",)])
        self.assertIn("前一个", texts[("d",)])

    def test_a_side_note_number_is_only_checked_on_the_named_card(self):
        other = "https://github.com/u/other/pull/{}"
        self.put("a", prs=[other.format(8)])
        self.store.report_prs("github", [{"url": other.format(8), "state": "merged", "ci": "passed"}])
        self.put("c", title="设置页", stage="等", waiting_on="封面图（#8）")
        self.assertEqual((self.card("c")["passed"], self.view()["tucked"]), ([], {"c": "「封面图」"}))

    def test_a_closed_pr_has_to_be_read_recently_a_merged_one_does_not(self):
        self.put("a", prs=[self.PR.format(3), self.PR.format(4)])
        self.pr(3, "closed")
        self.pr(4, "merged")
        self.put("c", title="设置页", stage="等 #3 先合")
        self.put("d", title="丁", stage="等 #4 先合")
        self.clock.t += 3600
        self.assertEqual((self.card("c")["passed"], self.card("c")["unknown"]), ([], ["#3"]))
        self.assertEqual(self.card("d")["passed"], ["#4 已合入"])

    def test_two_numbers_of_one_card_do_not_depend_on_their_order(self):
        self.put("a", prs=[self.PR.format(11), self.PR.format(12)])
        self.pr(11, "open")
        self.pr(12, "merged")
        for text in ("等 #11、#12", "等 #12、#11"):
            with self.subTest(text):
                self.put("b", stage=text)
                self.assertEqual((self.card("b")["waits"][0]["done"], self.card("a")["blocks"], self.card("b")["passed"]),
                                 (False, 1, ["#12 已合入"]))

    def test_a_vague_wait_is_not_explained_by_its_own_pr(self):
        self.put("b", stage="等前一个", waiting_on="#34 合", prs=[self.PR.format(34)])
        self.pr(34, "open")
        self.assertEqual((self.view()["tucked"], self.kinds("b")), ({}, ["wait_unknown"]))

    def test_an_old_database_gains_the_column_and_old_data_shows_as_before(self):
        db = sqlite3.connect(self.db)
        db.execute("ALTER TABLE tasks DROP COLUMN waits_for")
        db.execute("DROP TABLE pr_extra")
        db.execute("PRAGMA user_version=3")
        db.commit()
        db.close()
        self.store = Store(self.db, self.clock, user="Sam")
        self.assertEqual((self.card("a")["waits_for"], self.card("a")["waits"], self.card("a")["blocks"]), ([], [], 0))


class CheckedWaits(Base):
    """等 PR 合入写成字段：合了自己解开；读不到、关掉、过期都不算。"""
    PR = "https://github.com/u/r/pull/{}"

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "a", "title": "等合入的事"}])
        self.store.update("p", "乙", intro="另一摊", tasks=[{"key": "b", "title": "别人的 PR", "prs": [self.PR.format(7)]}])

    def put(self, key, **fields):
        self.clock.t += 1
        self.store.update("p", "甲", tasks=[{"key": key, **fields}])

    def card(self, key="a"):
        return next(c for c in self.store.space("甲")["tasks"] if c["key"] == key)

    def read(self, number, state, **more):
        self.store.report_prs("github", [{"url": self.PR.format(number), "state": state, "ci": "passed", **more}])

    def said(self, key="a"):
        return {m["kind"]: m["text"] for m in self.store.brief("甲")["mismatches"] if key in m["tasks"]}

    def ready(self):
        return [(r["space"], r["key"]) for r in self.store.brief()["ready"]]

    def test_a_merge_elsewhere_clears_a_task_with_no_lines(self):
        self.put("a", waits_for_prs=[self.PR.format(7)], stage="等合入")
        self.assertEqual(self.store.prs()["unread"], [self.PR.format(7)])      # 适配层会去读它
        self.read(7, "open")
        card, view = self.card(), self.store.space("甲")
        self.assertEqual((card["display_state"], card["cleared"], card["pr_waits"]),
                         ("waiting", False, [{"url": self.PR.format(7), "met": False, "state": "open"}]))
        self.assertEqual((view["tucked"], view["graph"]["columns"], self.ready()), ({"a": "#7"}, [], []))
        self.put("a", stage="等")      # 短进度没说等什么也收得起来：字段里说清了
        self.assertEqual(self.store.space("甲")["tucked"], {"a": "#7"})
        self.put("a", stage="等合入")
        self.read(7, "open", review="approved")      # 新评审、新提交不算解开，也不提醒
        self.assertEqual((self.card()["cleared"], self.said()), (False, {}))
        self.read(7, "merged")
        card, view = self.card(), self.store.space("甲")
        self.assertEqual((card["cleared"], card["display_state"], card["state"]), (True, "stalled", "active"))
        self.assertEqual((view["tucked"], view["graph"]["columns"], view["graph"]["lone"]), ({}, [["a"]], []))
        self.assertEqual(self.ready(), [("甲", "a")])
        self.assertIn("#7 已合入", self.said()["waits_done"])
        self.assertIn("等合入", self.said()["waits_done"])      # 短进度还写着在等，引出来
        self.assertNotEqual(next(c for c in self.store.space("乙")["tasks"])["state"], "done")

    def test_only_a_read_that_said_merged_counts(self):
        self.put("a", waits_for_prs=[self.PR.format(7)])
        self.assertEqual((self.card()["cleared"], self.card()["pr_waits"][0]["state"]), (False, "unread"))
        self.read(7, "unreadable")
        self.assertEqual((self.card()["cleared"], self.ready()), (False, []))
        self.read(7, "open")
        self.clock.t += 3600      # 过期
        self.assertEqual((self.card()["cleared"], self.card()["pr_waits"][0]["state"]), (False, "unreadable"))
        self.read(7, "closed")
        self.assertEqual((self.card()["cleared"], self.card()["display_state"]), (False, "waiting"))
        self.assertIn("#7", self.said()["wait_closed"])
        self.read(7, "merged")
        self.read(7, "unreadable")      # 合过之后读不到：不倒退
        self.assertEqual((self.card()["cleared"], self.card()["pr_waits"][0]["state"]), (True, "merged"))

    def test_a_merge_read_before_the_upgrade_still_counts(self):
        self.read(7, "merged")
        self.read(7, "unreadable")
        self.clock.t += 3600
        self.put("a", waits_for_prs=[self.PR.format(7)])      # 过期的旧读数会被扔掉
        self.assertTrue(self.card()["cleared"])

    def test_every_condition_has_to_be_met(self):
        self.put("t", title="前置", state="done")
        self.put("a", waits_for=["t"], waits_for_prs=[self.PR.format(7)])
        self.read(7, "open")
        card = self.card()
        self.assertEqual((card["ready"], card["cleared"], card["display_state"]), (True, False, "waiting"))
        self.assertEqual((self.store.space("甲")["tucked"], self.said()), ({"a": "#7"}, {}))
        self.read(7, "merged")
        self.put("a", waiting_on="法务回信")
        self.assertEqual((self.card()["cleared"], self.card()["display_state"]), (False, "waiting"))
        self.put("a", waiting_on="")
        self.assertTrue(self.card()["cleared"])

    def test_the_blocked_task_is_told_when_a_prerequisite_only_needs_closing(self):
        self.put("t", title="前置", prs=[self.PR.format(8), self.PR.format(9)])
        self.put("a", waits_for=["t"])
        self.read(8, "merged")
        self.read(9, "open")
        self.assertNotIn("wait_stuck", self.said())
        self.read(9, "merged")
        self.assertIn("前置「前置」的 PR 都合了，卡还没收口", self.said()["wait_stuck"])
        self.assertEqual((self.card()["cleared"], self.card("t")["state"]), (False, "active"))      # 只提醒，不收口
        self.put("w", title="旧写法", waiting_on="前置")      # 从文字认出的前置一样提醒
        self.assertIn("卡还没收口", self.said("w")["wait_stuck"])

    def test_a_merge_written_as_words_is_asked_to_move_into_the_field(self):
        self.put("a", waiting_on=f"{self.PR.format(7)} 合入")
        self.assertIn("waits_for_prs", self.said()["wait_move"])
        self.assertFalse(self.card()["cleared"])
        self.put("a", waiting_on=f"{self.PR.format(7)} 的审阅")
        self.assertNotIn("wait_move", self.said())
        self.put("a", waiting_on="等合同确认 https://example.org/doc")      # “合同”和认不得的网址都不算
        self.assertNotIn("wait_move", self.said())
        self.put("t", title="前置")
        self.put("a", waits_for=["t"], waiting_on="等 #7 合入")      # #7 是别的空间那张卡绑的，本空间认不出
        self.put("t", prs=[self.PR.format(5)])
        self.put("a", waiting_on="等 #5 合入")
        self.assertIn("#5", self.said()["wait_move"])

    def test_planned_comes_out_of_the_queue_and_paused_stays(self):
        self.put("q", title="排着的", state="planned", waits_for_prs=[self.PR.format(7)])
        self.put("z", title="搁置的", state="paused", waits_for_prs=[self.PR.format(7)])
        self.read(7, "merged")
        self.put("t", title="前置", state="done")
        self.put("m", title="两样都等的", state="paused", waits_for=["t"], waits_for_prs=[self.PR.format(7)])
        view = self.store.space("甲")
        self.assertEqual(sorted(view["queued"]), ["m", "z"])
        self.assertEqual((self.card("q")["state"], view["graph"]["columns"], self.ready()), ("planned", [["q"]], [("甲", "q")]))

    def test_bad_links_are_refused_and_closed_tasks_are_protected(self):
        for value in (["#7"], ["7"], ["看 https://x/1"], ["http://x/pull/1"]):
            with self.subTest(value), self.assertRaisesRegex(ValueError, "完整链接"):
                self.store.update("p", "甲", tasks=[{"key": "a", "waits_for_prs": value}])
        self.put("a", state="done")
        for field in ({"waits_for_prs": [self.PR.format(7)]}, {"needed_for": "发版"}):
            with self.subTest(field), self.assertRaisesRegex(ValueError, "已收口"):
                self.store.update("p", "甲", tasks=[{"key": "a", **field}])

    def test_what_changed_is_a_sentence_and_a_newly_awaited_link_is_read_again(self):
        self.read(7, "open")
        self.clock.t += 3600
        self.put("a", waits_for_prs=[self.PR.format(7)], needed_for="发版说明")
        self.assertEqual(self.store.prs()["unread"], [self.PR.format(7)])      # 过期的旧读数扔掉，马上重读
        texts = [c["text"] for c in self.store.task("甲", "a")["changes"]]
        self.assertIn("在等 PR 合入：#7", texts)
        self.assertIn("离不开的步骤：发版说明", texts)
        self.read(7, "open")
        self.read(7, "merged")      # 只是在等它的任务，也记得到状态变化
        self.assertIn("PR #7：已合入，CI 通过", [c["text"] for c in self.store.task("甲", "a")["changes"]])

    def test_an_old_database_gains_the_columns_and_old_waits_read_as_before(self):
        self.put("a", waiting_on="法务回信", stage="等回信")
        before = self.card()
        db = sqlite3.connect(self.db)
        db.executescript("ALTER TABLE tasks DROP COLUMN waits_for_prs; ALTER TABLE tasks DROP COLUMN needed_for;"
                         " PRAGMA user_version=4;")
        db.close()
        self.store = Store(self.db, self.clock)
        after = self.card()
        db = sqlite3.connect(self.db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
        db.close()
        self.assertEqual({k: before[k] for k in ("waiting_on", "stage", "display_state", "waits", "passed", "unknown")},
                         {k: after[k] for k in ("waiting_on", "stage", "display_state", "waits", "passed", "unknown")})
        self.assertEqual((after["waits_for_prs"], after["needed_for"], after["cleared"]), ([], "", False))

    def test_the_command_line_and_mcp_write_the_new_fields(self):
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", url, "--by", "p", "task", "甲", "a",
                               "--add-waits-for-pr", self.PR.format(7), "--needed-for", "发版"],
                              capture_output=True, env=ENV, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        mcp_server.run_tool(url, "board_update", {"space": "甲", "tasks": [{"key": "a", "add_waits_for_prs": [self.PR.format(9)]}]}, "p")
        self.assertEqual((self.card()["waits_for_prs"], self.card()["needed_for"]), ([self.PR.format(7), self.PR.format(9)], "发版"))
        self.read(7, "merged")
        self.read(9, "merged")
        for args in ({}, {"since": 0}):
            with self.subTest(args):
                got = mcp_server.run_tool(url, "board_status", args, "p")
                self.assertEqual([r["key"] for r in got["ready"]], ["a"])


class ReviewLists(Base):
    """卡着的定时列给派活的一方重看：超时 6 小时一批、搁置一天一批、解开和关掉立刻一次。"""
    PR = "https://github.com/{}/pull/{}"

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "a", "title": "等回信"}])

    def put(self, key, space="甲", **fields):
        self.store.update("p", space, tasks=[{"key": key, **fields}])

    def hours(self, n):
        self.clock.t += n * 3600

    def lists(self):
        return {k: [e["key"] for e in v] for k, v in self.store.brief()["review"].items()}

    def take(self, session="boss", **more):
        got = self.store.inbox("boss", session=session, review=True, **more).get("review", {})
        return {k: [e["key"] for e in v] for k, v in got.items()}

    def read(self, repo, number, state):
        self.store.report_prs("github", [{"url": self.PR.format(repo, number), "state": state, "ci": "passed"}])

    def test_listed_after_six_hours_and_quiet_for_six_after_confirming(self):
        self.put("a", waiting_on="法务回信")
        self.hours(5)
        self.assertEqual((self.lists(), self.take()), ({}, {}))
        self.hours(1)
        self.assertEqual(self.lists(), {"overdue": ["a"]})
        self.assertEqual(self.store.brief()["review"]["overdue"][0], {"space": "甲", "key": "a", "title": "等回信", "waiting": "法务回信", "hours": 6})
        self.assertEqual(self.take(), {"overdue": ["a"]})
        self.assertEqual(self.take(), {})      # 6 小时内不再投递，看概览还在
        self.assertEqual(self.lists(), {"overdue": ["a"]})
        before = (self.store.space("甲")["seq"], self.store.task("甲", "a")["updated_at"], self.store.changes(0)["cursor"])
        self.store.recheck("p", "甲", ["a"])
        self.assertEqual((self.store.space("甲")["seq"], self.store.task("甲", "a")["updated_at"], self.store.changes(0)["cursor"]), before)      # 页面不动
        self.assertEqual(self.lists(), {})
        self.hours(5)
        self.assertEqual(self.lists(), {})
        self.hours(1)
        self.assertEqual((self.lists(), self.take()), ({"overdue": ["a"]}, {"overdue": ["a"]}))

    def test_only_a_changed_wait_restarts_the_clock(self):
        self.put("a", waiting_on="法务回信", stage="等回信")
        self.hours(7)
        self.put("a", status="别的进展", waiting_on="法务回信", stage="等回信")      # 原样重写不算
        self.assertEqual(self.lists(), {"overdue": ["a"]})
        self.put("a", stage="等第二轮回信")
        self.assertEqual(self.lists(), {})
        self.hours(7)
        self.put("a", waiting_on="法务第二次回信")
        self.assertEqual(self.lists(), {})

    def test_what_counts_as_blocked(self):
        self.put("b", title="等前置", waits_for=["a"])
        self.put("c", title="计划中在等", state="planned", waits_for_prs=[self.PR.format("u/r", 1)])
        self.put("d", title="在做", stage="在改")
        self.put("e", title="等他拍板", stage="等你定")
        self.put("f", title="有要他定的", waiting_on="外部")
        self.store.ask("p", "甲", "选哪个？", task="f")
        self.put("g", title="收口了", state="done", waiting_on="")
        self.put("h", title="都到了", waits_for=["g"], stage="等合")
        self.hours(7)
        self.assertEqual(self.lists()["overdue"], ["b", "c"])
        self.assertEqual(self.lists()["cleared"], ["h"])

    def test_those_without_a_reason_come_first(self):
        self.put("a", waiting_on="甲方", needed_for="发版")
        self.hours(1)
        self.put("b", title="晚一点才开始等的", waiting_on="乙方")
        self.hours(8)
        self.assertEqual(self.lists()["overdue"], ["b", "a"])

    def test_paused_only_in_the_daily_list_and_cleared_and_dead_once(self):
        self.put("a", state="paused", waiting_on="以后再说")
        self.put("b", title="等两个", waits_for_prs=[self.PR.format("u/r", 1), self.PR.format("u/r", 2)])
        self.put("c", title="等一个", waits_for_prs=[self.PR.format("u/r", 3)])
        self.hours(7)
        self.read("u/r", 1, "closed")
        self.read("u/r", 2, "open")
        self.read("u/r", 3, "merged")
        self.assertEqual(self.take(), {"overdue": ["b"], "paused": ["a"], "cleared": ["c"], "dead": ["b"]})
        self.assertEqual(self.take(), {})
        self.assertEqual(self.lists(), {"overdue": ["b"], "paused": ["a"]})
        self.hours(7)
        self.assertEqual(self.take(), {"overdue": ["b"]})      # 搁置的一天才再来一次
        self.hours(18)
        self.assertEqual(self.take()["paused"], ["a"])
        self.put("c", waits_for_prs=[self.PR.format("u/r", 4)])      # 换了等的东西，解开时再告诉一次
        self.read("u/r", 4, "merged")
        self.assertEqual(self.take()["cleared"], ["c"])

    def test_something_that_arrives_again_is_told_again(self):
        self.put("t", title="前置", state="done")
        self.put("a", waits_for=["t"])
        self.put("b", title="等 PR", waits_for_prs=[self.PR.format("u/r", 1)])
        self.read("u/r", 1, "closed")
        self.assertEqual(self.take(), {"cleared": ["a"], "dead": ["b"]})
        self.put("b", stage="等上游")      # 只是短进度变了，同一条关着的链接不再说
        self.assertEqual(self.take(), {})
        self.put("t", state="active")
        self.read("u/r", 1, "open")
        self.assertEqual(self.take(), {})
        self.put("t", state="done")
        self.read("u/r", 1, "closed")
        self.assertEqual(self.take(), {"cleared": ["a"], "dead": ["b"]})

    def test_a_session_asking_is_left_to_the_mismatches_and_order_is_not_a_change(self):
        self.put("a", waiting_on="法务回信", sessions=["s"])
        self.put("p", title="前一")
        self.put("q", title="前二")
        self.put("w", title="等两件", waits_for=["p", "q"])
        self.hours(7)
        self.store.report_sessions("x", [{"name": "s", "state": "waiting", "question": "怎么办？"}])
        self.assertEqual(self.lists()["overdue"], ["w"])
        self.store.recheck("p", "甲", ["w"])
        self.hours(7)
        self.put("w", waits_for=["q", "p"])      # 只换顺序，不重新计时
        self.assertIn("w", self.lists()["overdue"])

    def test_one_list_across_spaces_and_a_recheck_with_old_values_moves_nothing(self):
        self.put("a", waiting_on="甲方", needed_for="发版")
        self.store.update("p", "乙", intro="另一摊", tasks=[{"key": "z", "title": "没写理由的", "waiting_on": "乙方"}])
        self.hours(7)
        self.assertEqual(self.lists()["overdue"], ["z", "a"])
        self.assertEqual(self.take()["overdue"], ["z", "a"])
        before = (self.store.task("甲", "a")["updated_at"], self.store.changes(0)["cursor"])
        self.clock.t += 5
        self.put("a", title="等回信", recheck=True)
        self.assertEqual((self.store.task("甲", "a")["updated_at"], self.store.changes(0)["cursor"]), before)
        self.assertEqual(self.lists()["overdue"], ["z"])

    def test_a_batch_confirmation_cannot_widen_itself(self):
        self.put("a", waiting_on="甲方")
        self.hours(7)
        for bad in ({"overdue": "false"}, {"space": "甲", "keys": ["a"], "overdue": True}):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.store.recheck("p", **bad)
        self.assertEqual(self.lists()["overdue"], ["a"])

    def test_only_the_session_running_the_space_takes_delivery(self):
        self.put("a", waiting_on="法务回信")
        self.store.claim("boss", "boss", "甲")
        self.hours(7)
        self.assertEqual((self.take(session="other"), self.take(session="")), ({}, {}))
        self.assertEqual(self.store.inbox("user", review=True).get("review"), None)
        self.assertNotIn("review", self.store.inbox("boss", session="boss"))      # 没要清单的取件不投递
        self.assertEqual(self.take(mine=True), {"overdue": ["a"]})

    def test_nothing_waiting_means_nothing_to_deliver(self):
        self.put("a", status="在做", stage="在改")
        self.hours(48)
        self.assertEqual((self.lists(), self.take()), ({}, {}))
        self.assertEqual(self.store.inbox("boss", session="boss", review=True)["review"], {})

    def test_old_waits_are_due_at_once_and_can_be_confirmed_in_one_go(self):
        self.put("a", waiting_on="法务回信")
        self.put("b", title="另一件", waiting_on="设计稿")
        self.store.update("p", "乙", intro="另一摊", tasks=[{"key": "z", "title": "别处的", "waiting_on": "外部"}])
        db = sqlite3.connect(self.db)
        db.executescript("ALTER TABLE tasks DROP COLUMN wait_since; ALTER TABLE tasks DROP COLUMN checked_at;"
                         " DROP TABLE told; PRAGMA user_version=5;")
        db.close()
        self.store = Store(self.db, self.clock)
        self.assertEqual(sorted(self.lists()["overdue"]), ["a", "b", "z"])
        self.assertNotIn("hours", self.store.brief()["review"]["overdue"][0])      # 不知道等了多久就不说
        got = self.store.recheck("p", "甲", overdue=True)["rechecked"]
        self.assertEqual(sorted(e["key"] for e in got), ["a", "b"])
        self.assertEqual(self.lists()["overdue"], ["z"])
        self.assertEqual([e["key"] for e in self.store.recheck("p", overdue=True)["rechecked"]], ["z"])
        self.assertEqual(self.lists(), {})
        for bad, word in (({"space": "甲"}, "keys"), ({"space": "甲", "keys": ["nope"]}, "没有任务")):
            with self.subTest(bad), self.assertRaisesRegex((ValueError, LookupError), word):
                self.store.recheck("p", **bad)

    def test_the_command_line_mcp_and_wait_carry_the_lists(self):
        server = make_server(self.db, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"

        def tb(*args):
            done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", url, "--by", "boss", *args],
                                  capture_output=True, env={k: v for k, v in ENV.items() if k != "TB_SESSION"}, timeout=40)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            return json.loads(done.stdout.decode("utf-8"))

        self.put("a", waiting_on="法务回信")
        self.put("b", title="另一件", waiting_on="设计稿")
        tb("claim", "甲", "boss")
        db = sqlite3.connect(self.db)
        db.execute("UPDATE tasks SET wait_since=0")
        db.commit()
        db.close()
        for args in ({}, {"since": 0}):
            with self.subTest(args):
                got = mcp_server.run_tool(url, "board_status", args, "boss")
                self.assertEqual(len(got["review"]["overdue"]), 2)
        self.assertEqual(len(tb("--me", "boss", "wait", "--hints", "--interval", "1")["review"]["overdue"]), 2)
        self.assertEqual(mcp_server.run_tool(url, "board_inbox", {"session": "boss"}, "boss").get("review"), {})      # 刚投递过
        self.assertEqual([e["key"] for e in tb("recheck", "甲", "a")["rechecked"]], ["a"])
        mcp_server.run_tool(url, "board_update", {"space": "甲", "tasks": [{"key": "b", "recheck": True}]}, "boss")
        self.assertEqual(mcp_server.run_tool(url, "board_status", {}, "boss").get("review"), None)
        self.assertEqual(tb("recheck", "--overdue")["rechecked"], [])

    def test_the_same_number_in_two_repositories_is_not_one_group(self):
        self.put("a", waits_for_prs=[self.PR.format("u/app", 7)])
        self.put("b", title="另一个仓库", waits_for_prs=[self.PR.format("u/site", 7)])
        self.assertEqual(self.store.space("甲")["tucked"], {"a": "u/app#7", "b": "u/site#7"})
        self.put("b", waits_for_prs=[self.PR.format("u/app", 7)])
        self.assertEqual(self.store.space("甲")["tucked"], {"a": "#7", "b": "#7"})
        self.put("b", waits_for_prs=["https://example.org/u/app/pull/7"])
        self.assertEqual(self.store.space("甲")["tucked"], {"a": "github.com/u/app#7", "b": "example.org/u/app#7"})


class Replies(Base):
    """卡着的任务所等链接上的新评论：只报开始等之后的，一条只投递一次。"""
    PR = "https://github.com/u/r/pull/1"
    ISSUE = "https://github.com/u/r/issues/2"

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "a", "title": "等合入", "waits_for_prs": [self.PR]}])

    def put(self, key, **fields):
        self.store.update("p", "甲", tasks=[{"key": key, **fields}])

    def said(self, id, at=None, words=None, who="someone", **more):
        return {"id": id, "author": who, "at": self.clock.t if at is None else at, "text": words or f"话{id}",
                "link": f"{self.PR}#{id}", **more}

    def read(self, *comments, url=PR):
        return self.store.report_replies("github", [{"url": url, "comments": list(comments)}])

    def take(self):
        return [e["outside_text"] for e in self.store.inbox("boss", session="boss", review=True).get("review", {}).get("replies", [])]

    def shown(self):
        return self.store.brief()["review"].get("replies", [])

    def test_only_what_blocked_tasks_wait_on_or_name_is_read(self):
        self.put("b", title="文字里写了", waiting_on=f"等对方回：{self.ISSUE}#issuecomment-9。另见 https://x.example/doc, #12")
        self.put("c", title="同一个链接", waits_for_prs=[self.PR])
        self.put("d", title="搁置的", state="paused", waits_for_prs=["https://github.com/u/r/pull/3"])
        self.put("e", title="没在等", status="https://github.com/u/r/pull/4")
        self.put("f", title="做完了", state="done", waiting_on="https://github.com/u/r/pull/5")
        self.assertEqual(self.store.reply_links()["links"], sorted([self.PR, self.ISSUE, "https://x.example/doc"]))

    def test_a_question_from_a_session_or_an_open_decision_does_not_stop_the_reading(self):
        self.put("a", sessions=["s"])
        self.put("b", title="有题要拍板", waiting_on=f"等回话 {self.ISSUE}")
        asking = lambda: self.store.report_sessions("x", [{"name": "s", "state": "waiting", "question": "别的 PR 怎么办？"}])
        asking()
        self.store.ask("p", "甲", "选哪个？", task="b")
        self.assertEqual(self.store.reply_links()["links"], sorted([self.PR, self.ISSUE]))
        self.read(self.said("1"))
        self.read(self.said("2"), url=self.ISSUE)
        self.clock.t += 7 * 3600
        asking()      # 会话事实会过期，过了这么久要还在问
        self.assertNotIn("overdue", self.store.brief()["review"])      # 超时清单照旧不列这两张
        self.assertEqual(sorted(self.take()), ["话1", "话2"])

    def test_a_reply_the_wait_text_never_caught_up_with_is_pointed_out(self):
        answered = lambda: [e["key"] for e in self.store.brief()["review"].get("answered", [])]
        told = lambda: [e["key"] for e in self.store.inbox("boss", session="boss", review=True).get("review", {}).get("answered", [])]
        self.put("b", title="记账的取舍", waiting_on=f"对方在 {self.ISSUE} 选少记还是多记", stage="等对方选")
        self.clock.t += 5 * 3600
        self.read(self.said("1", words="按现状合"), self.said("9", words="自动评审", bot=True), url=self.ISSUE)
        self.read(self.said("8"))       # a 只在 waits_for_prs 里等 PR，不归这条管
        self.clock.t += 1800
        self.put("b", status="对方选了按现状合", stage="等合入")      # 别处都改了，等待那句没改
        self.assertEqual(answered(), [])      # 还没过一阵
        self.clock.t += 2400
        self.assertEqual((answered(), told(), told()), (["b"], ["b"], []))
        entry = self.store.brief()["review"]["answered"][0]
        self.assertEqual((entry["author"], entry["link"], "选少记还是多记" in entry["waiting_on"]), ("someone", self.PR + "#1", True))
        self.clock.t += 6 * 3600
        self.assertEqual(told(), ["b"])       # 一直没改就隔一阵再提
        self.put("b", waiting_on=f"等对方合 {self.ISSUE}")
        self.assertEqual(answered(), [])
        self.clock.t += 60
        self.read(self.said("2"), url=self.ISSUE)
        self.clock.t += 3600
        self.assertEqual(told(), ["b"])
        self.store.recheck("p", "甲", ["b"])
        self.clock.t += 7 * 3600
        self.assertEqual((answered(), told()), ([], []))      # 确认过就不再提
        self.read(self.said("3"), url=self.ISSUE)
        self.clock.t += 3600
        self.assertEqual(answered(), ["b"])
        self.put("b", state="paused")
        self.assertEqual(answered(), [])

    def test_new_ones_once_each_and_only_since_the_wait_began(self):
        start = self.clock.t
        self.clock.t += 3600
        self.read(self.said("old", at=start - 5), self.said("1", at=start + 5), self.said("2"))
        self.assertEqual([(e["key"], e["outside_text"], e["author"], e["link"]) for e in self.shown()],
                         [("a", "话1", "someone", self.PR + "#1"), ("a", "话2", "someone", self.PR + "#2")])
        self.assertEqual(self.shown()[0]["at"], "1970-01-12T13:46Z")
        self.assertEqual(self.take(), ["话1", "话2"])
        self.assertEqual((self.take(), self.shown()), ([], []))
        self.read(self.said("1", at=start + 5), *[self.said(str(n), at=self.clock.t + n) for n in range(3, 9)])
        self.assertEqual(self.take(), [f"话{n}" for n in range(3, 9)])      # 两次读之间来了六条，一条不少
        self.assertEqual(self.read()["added"], 0)

    def test_a_flood_comes_in_batches_oldest_first(self):
        self.read(*[self.said(str(n), at=self.clock.t + n) for n in range(45)])
        shown = self.shown()
        self.assertEqual((len(shown), shown[-1]["more"]), (20, 25))
        got = [self.take() for _ in range(4)]
        self.assertEqual([len(x) for x in got], [20, 20, 5, 0])
        self.assertEqual(sum(got, []), [f"话{n}" for n in range(45)])

    def test_rewording_the_wait_does_not_swallow_a_reply(self):
        self.put("b", title="文字里等", waiting_on=f"等回话 {self.ISSUE}")
        self.read(url=self.ISSUE)
        self.clock.t += 60
        posted = self.clock.t
        self.clock.t += 60
        self.put("b", waiting_on=f"还在等回话 {self.ISSUE}")
        self.read(self.said("1", at=posted), url=self.ISSUE)
        self.assertEqual(self.take(), ["话1"])

    def test_waits_older_than_the_upgrade_start_at_the_first_read(self):
        db = sqlite3.connect(self.db)
        db.executescript("UPDATE tasks SET wait_since=0; DELETE FROM reply_watch;")
        db.close()
        posted = self.clock.t - 60
        self.assertEqual(self.read(self.said("1", at=posted))["added"], 1)
        self.assertEqual(self.take(), [])
        self.clock.t += 60
        self.read(self.said("1", at=posted), self.said("2"))
        self.assertEqual(self.take(), ["话2"])

    def test_the_start_is_taken_when_the_link_is_written(self):
        self.put("b", title="先写链接", waiting_on=f"等回话 {self.ISSUE}：下周")
        self.clock.t += 60
        posted = self.clock.t
        self.clock.t += 60
        self.put("b", waiting_on=f"还在等 {self.ISSUE}", waits_for_prs=[self.PR + "9"])      # 第一次读之前就改过
        self.read(self.said("1", at=posted), url=self.ISSUE)
        self.assertEqual(self.take(), ["话1"])
        self.put("b", waiting_on="")
        self.clock.t += 60
        between = self.clock.t
        self.clock.t += 60
        self.put("b", waiting_on=f"又要等 {self.ISSUE}")      # 拿掉又写回，中间没有读过
        self.read(self.said("2", at=between), url=self.ISSUE)
        self.assertEqual(self.take(), [])

    def test_the_same_second_and_the_same_thread_written_two_ways(self):
        self.clock.t += 0.5
        self.put("a", waits_for_prs=[])
        self.put("a", waits_for_prs=[self.PR], waiting_on=f"也看 {self.PR}/files")
        comment = self.said("1", at=int(self.clock.t))
        self.read(comment)
        self.read(comment, url=self.PR + "/files")
        self.assertEqual(self.take(), ["话1"])
        self.assertEqual(self.take(), [])

    def test_said_just_before_the_merge_but_read_after_it(self):
        self.store.report_prs("github", [{"url": self.PR, "state": "merged"}])
        self.read(self.said("1"))
        self.assertEqual(self.take(), ["话1"])

    def test_a_new_wait_starts_over_and_a_finished_card_drops_out(self):
        self.read(self.said("1"))
        self.assertEqual(self.take(), ["话1"])
        self.clock.t += 60
        between = self.clock.t
        self.put("a", waits_for_prs=[])
        self.clock.t += 60
        self.put("a", waits_for_prs=[self.PR])
        self.read(self.said("1"), self.said("2", at=between - 30))
        self.assertEqual(self.take(), [])      # 中间没在等的那段不算
        self.read(self.said("3"))
        self.put("a", state="done")
        self.assertEqual(self.shown(), [])

    def test_a_reply_not_yet_taken_survives_the_merge(self):
        self.read(self.said("1", bot=True))
        self.store.report_prs("github", [{"url": self.PR, "state": "merged"}])
        self.assertEqual(self.store.reply_links()["links"], [])      # 解开了就不再读
        self.assertEqual((self.take(), self.take()), (["话1"], []))

    def test_links_not_being_watched_are_ignored_and_long_ones_are_cut(self):
        self.assertEqual(self.read(self.said("1"), url="https://github.com/u/r/pull/99")["added"], 0)
        self.read(self.said("2", words="长\n" + "字" * 5000))
        short = self.shown()[0]["outside_text"]
        self.assertEqual(len(short), 201)
        full = self.take()[0]
        self.assertEqual((len(full), full[:2]), (4001, "长\n"))
        for bad in ("x", [{"url": self.PR}], [{"url": self.PR, "comments": [{"id": "1"}]}]):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.store.report_replies("github", bad)


class Scan(Base):
    """什么时候问模型、给什么、收什么，都在核心。"""
    PR = "https://github.com/u/r/pull/1"
    HOUR = 3600

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "a", "title": "等回信", "waiting_on": "法务回信"},
                                                         {"key": "b", "title": "另一件"}])
        self.store.settings("user", scan_enabled=True)       # 默认是关的
        self.assertIsNone(self.begin())      # 第一次见到扫描器：从现在看起

    def put(self, key, **fields):
        self.store.update("p", "甲", tasks=[{"key": key, **fields}])

    def begin(self, available=True, hours=0, away=False):
        """away=False：这几个小时扫描器一直在（真的每分钟问一次）。"""
        self.clock.t += hours * self.HOUR
        if hours and not away:
            db = sqlite3.connect(self.db)
            db.execute("UPDATE settings SET value=? WHERE key='scan_alive_at'", (str(self.clock.t),))
            db.commit()
            db.close()
        request = self.store.scan_begin("scan", available)["request"]
        if request:
            self.batch = request["batch"]
        return request

    def done(self, *leads, **more):
        return self.store.report_scan("scan", more.pop("batch", self.batch), list(leads), **more)["added"]

    def values(self, request):
        return [r.get("value") or r.get("text") for r in request["records"]]

    def shown(self):
        return self.store.brief()["review"].get("leads", [])

    def test_off_until_a_person_switches_it_on_and_off_survives_restarts(self):
        store = Store(Path(self.tmp.name) / "fresh.db", self.clock)
        store.update("p", "甲", intro="事", tasks=[{"key": "a", "title": "等", "waiting_on": "外部"}])
        for change in ("一", "二"):
            self.assertEqual(store.scan_begin("scan", True), {"request": None})
            self.assertFalse(store.spaces()["scan"]["enabled"])
            store.update("p", "甲", tasks=[{"key": "a", "status": change}])
            self.clock.t += 3 * self.HOUR
            store = Store(store.path, self.clock)       # 重启不会变回开
        self.assertEqual(store.scan_begin("scan", True), {"request": None})

    def test_no_call_without_something_blocked_and_something_new(self):
        self.assertIsNone(self.begin(hours=3))      # 打开以后什么都没变
        self.put("b", status="做了一步")
        self.assertIsNone(self.begin(available=False))
        self.store.settings("user", scan_enabled=False)
        self.assertIsNone(self.begin())
        self.store.settings("user", scan_enabled=True)
        self.assertIsNone(self.begin())             # 关着那段的不补发
        self.put("a", waiting_on="")
        self.put("b", status="又一步")
        self.assertIsNone(self.begin())             # 没有卡住的
        self.put("a", waiting_on="法务回信", status="重新等")
        self.assertEqual(self.values(self.begin()), ["重新等", "法务回信"])      # 没卡着时的变化不攒着

    def test_at_most_every_two_hours_across_restarts_and_failures(self):
        self.put("b", status="一")
        first = self.begin()
        self.assertEqual(self.values(first), ["一"])
        self.assertEqual([(t["id"], t["key"], t["waits"]) for t in first["tasks"]], [("t1", "a", "法务回信")])
        self.store = Store(self.db, self.clock)      # 重启
        self.assertIsNone(self.begin(hours=1.9))
        self.done(error="模型接口 502", answered=False)
        self.assertIsNone(self.begin())
        self.put("b", status="二")
        self.assertEqual(self.values(self.begin(hours=0.2)), ["一", "二"])      # 没答上的下次再给
        self.done(error="模型没给 JSON", usage={"in": 9, "out": 1}, answered=True)
        self.assertIsNone(self.begin(hours=3))      # 答过的不再给
        status = self.store.spaces()["scan"]
        self.assertEqual((status["calls_today"], status["in_tokens_today"], status["error"]), (2, 9, "模型没给 JSON"))

    def test_records_are_content_only_and_replies_from_outside(self):
        self.put("a", waits_for_prs=[self.PR])
        self.begin(hours=3)
        self.done()
        self.store.report_prs("github", [{"url": self.PR, "state": "open", "title": "PR 的标题"}])
        self.store.report_prs("github", [{"url": self.PR, "state": "open", "ci": "failed", "title": "PR 的标题"}])
        self.store.report_replies("github", [{"url": self.PR, "comments": [
            {"id": "1", "author": "someone", "at": self.clock.t, "text": "可以了", "link": self.PR + "#1"}]}])
        self.clock.t += 1
        self.store.claim("boss", "boss", "甲")
        self.put("b", title="另一件")      # 值没变：只记“确认过”
        self.store.recheck("p", "甲", ["a"])
        self.store.message("user", "甲", "先看这个", task="a")
        self.store.inbox("boss", session="boss")      # 记“已看到”
        request = self.begin(hours=3)
        self.assertEqual([r.get("what") or "reply" for r in request["records"]], ["pr.state", "reply", "message.written"])
        self.assertEqual(request["records"][1]["tasks"], ["甲/a"])
        self.assertEqual(request["pr_titles"], {self.PR: "PR 的标题"})

    def test_leads_are_checked_and_told_once(self):
        self.put("b", status="回信到了")
        request = self.begin()
        number = request["records"][0]["n"]
        good = {"task": "t1", "line": "法务好像回了", "records": [number], "extra": "丢掉"}
        self.assertEqual(self.done({"task": "t9", "line": "没这个任务", "records": [number]},
                                   {"task": "t1", "line": "没发过的记录", "records": ["c999"]},
                                   {"task": "t1", "line": "没依据", "records": []},
                                   {"task": ["t1"], "line": "乱的", "records": [number]}, good), 1)
        self.assertEqual(self.done(good), 0)      # 一次请求只收一次
        self.assertEqual(self.shown(), [{"space": "甲", "key": "a", "title": "等回信", "lead": "法务好像回了",
                                         "based_on": [{"n": number, "task": "b", "what": "task.status", "value": "回信到了"}]}])
        before = self.store.task("甲", "a")
        take = lambda: self.store.inbox("boss", session="boss", review=True).get("review", {}).get("leads", [])
        self.assertEqual([e["lead"] for e in take()], ["法务好像回了"])
        self.assertEqual((take(), self.shown()), ([], []))
        self.assertEqual(self.store.task("甲", "a"), before)      # 线索不改任务、不加待定事项
        self.assertEqual(self.store.brief()["decisions"], [])

    def test_same_task_and_records_never_twice_and_unblocked_is_dropped(self):
        self.put("b", status="一")
        number = self.begin()["records"][0]["n"]
        lead = {"task": "t1", "line": "看看", "records": [number]}
        self.assertEqual(self.done(lead, dict(lead, line="换个说法")), 1)
        self.put("b", status="二")
        number = self.begin(hours=3)["records"][0]["n"]
        self.put("a", waiting_on="")      # 模型还没答，它已经不等了
        self.assertEqual(self.done({"task": "t1", "line": "晚了", "records": [number]}), 0)

    def test_a_late_answer_cannot_touch_the_next_batch(self):
        self.put("b", status="一")
        first = self.begin()
        self.put("b", status="二")
        second = self.begin(hours=3)
        lead = {"task": "t1", "line": "看看", "records": [second["records"][-1]["n"]]}
        self.assertEqual(self.done(lead, batch=first["batch"]), 0)
        self.assertEqual(self.done(lead), 1)

    def test_nothing_from_a_stretch_without_the_scanner_or_while_nothing_was_blocked(self):
        self.clock.t += 60
        self.put("b", status="断开时写的")
        self.clock.t += 60
        self.assertIsNone(self.begin(hours=3, away=True))
        self.put("b", status="回来之后")
        self.assertEqual(self.values(self.begin()), ["回来之后"])
        self.done()
        self.put("a", waiting_on="")
        self.assertIsNone(self.begin(hours=0.5))       # 冷却期里也看有没有卡着的
        self.put("b", status="没人卡着时")
        self.assertIsNone(self.begin())
        self.put("a", waiting_on="又要等", group="整理")
        self.put("b", group="整理", sessions=["s"])
        self.assertEqual(self.values(self.begin(hours=2)), ["又要等"])      # 分组、会话不算内容

    def test_a_batch_that_never_gets_an_answer_is_dropped(self):
        self.put("b", status="一")
        for n in range(3):
            self.assertEqual(self.values(self.begin(hours=3)), ["一"])
            self.done(error="接口 400", answered=False)
        self.assertIn("跳过", self.store.spaces()["scan"]["error"])
        self.assertIsNone(self.begin(hours=3))

    def test_the_limit_holds_as_sent_and_a_line_is_one_line(self):
        for n in range(200):
            self.put(f"w{n}", title="任" * 100, waiting_on="<" * 100)
        self.store.settings("user", scan_enabled=False)      # 建卡那些记录不看
        self.store.settings("user", scan_enabled=True)
        self.put("b", status="新" + "<" * 30_000)
        request = self.begin(hours=3)
        text = json.dumps(request, ensure_ascii=False)
        self.assertLessEqual(len(text) + 5 * text.count("<"), 48_000)
        self.assertLess(len(request["tasks"]), 200)
        self.assertTrue(request["records"][-1]["value"].endswith("…"))
        self.done({"task": "t1", "line": "第一句\n" + "长" * 300, "records": [request["records"][0]["n"]]})
        line = self.shown()[0]["lead"]
        self.assertEqual((len(line), "\n" in line), (121, False))

    def test_records_go_whole_and_the_rest_next_time(self):
        for n in range(30):
            self.put("b", status=f"{n}" + "长" * 3000)
        seen = []
        while request := self.begin(hours=2):
            self.assertLessEqual(len(json.dumps(request, ensure_ascii=False)), 49_000)
            seen += [r["value"] for r in request["records"]]
            self.done()
        self.assertEqual([v[:2].rstrip("长") for v in seen], [str(n) for n in range(30)])
        self.assertTrue(all(len(v) > 3000 for v in seen))
        self.put("b", status="超" * 90_000)
        value = self.begin(hours=2)["records"][0]["value"]
        self.assertLess(len(value), 48_100)
        self.assertTrue(value.endswith("…"))

    def test_the_two_switches_are_separate_and_the_scan_one_exists_only_when_configured(self):
        status = self.store.spaces()
        self.assertEqual((status["scan"]["enabled"], status["digest"]["enabled"]), (True, False))
        self.store.settings("user", scan_enabled=False)
        self.store.settings("user", scan_enabled=True)
        self.assertFalse(self.store.spaces()["digest"]["enabled"])
        self.assertEqual([c["text"] for c in self.store.changes(0)["changes"] if c["kind"] == "scan"], ["开启了模型扫描", "关闭了模型扫描", "开启了模型扫描"])
        self.clock.t += 301
        self.assertIsNone(self.store.spaces()["scan"])      # 扫描器没在报到：页面上没有开关
        with self.assertRaisesRegex(ValueError, "scan_enabled"):
            self.store.settings("user", scan_enabled="yes")


class ChatLinks(Base):
    """负责人的聊天链接：配置放行的协议才给出去；会话停了按钮也还在。"""
    BAD = ("javascript:alert(1)", " JavaScript:alert(1)", "java\tscript:alert(1)", "file:///etc/passwd", "data:text/html,x", "vbscript:x", "otherapp://x", "plain text", "//no-scheme")

    def owner_link(self, link, schemes=("myapp",), state="done"):
        store = Store(self.db, link_schemes=schemes)
        store.update("p", "甲", intro="事", tasks=[{"key": "a", "title": "题"}])
        store.claim("boss", "boss", "甲")
        store.report_sessions("host", [{"name": "boss", "state": state, "link": link}])
        view = store.space("甲")
        self.assertEqual(view["unassigned"][0]["link"] if view["unassigned"] else view["owner_link"], view["owner_link"])
        return view["owner_link"]

    def test_only_web_and_configured_schemes_get_through(self):
        for link in ("myapp://open/7", "https://example.org/chat", "http://127.0.0.1/x"):
            self.assertEqual(self.owner_link(link), link)
        for link in self.BAD:
            self.assertEqual(self.owner_link(link), "", link)
        self.assertEqual(self.owner_link("myapp://open/7", schemes=()), "")      # 默认一个新协议都不放行

    def test_dangerous_schemes_cannot_be_configured(self):
        for name in ("javascript", "file", "data", "vbscript", "My:app", "", None):
            with self.subTest(name), self.assertRaises(ValueError):
                Store(self.db, link_schemes=(name,))

    def test_an_ended_turn_does_not_take_the_link_away(self):
        self.assertEqual(self.owner_link("myapp://open/7", state="done"), "myapp://open/7")
        store = Store(self.db, link_schemes=("myapp",))
        self.assertEqual(store.space("甲")["owner"], "")       # 不在岗了
        self.assertEqual(store.spaces()["link_schemes"], ["myapp"])
        store.release("boss", space="甲", session="boss")
        self.assertEqual(store.space("甲")["owner_link"], "")      # 没人负责就没有

    def test_ended_session_is_not_red_while_someone_is_awaited(self):
        store = Store(self.db, user="小明")
        store.update("p", "甲", intro="事", tasks=[{"key": k, "title": k, "sessions": [k]} for k in ("asked", "you", "owner", "plain")])
        store.ask("p", "甲", "选哪个？", task="asked")
        store.update("p", "甲", tasks=[{"key": "you", "stage": "等你定"}, {"key": "owner", "stage": "等 owner 选"}, {"key": "plain", "stage": "在改"}])
        store.report_sessions("host", [{"name": k, "state": "done"} for k in ("asked", "you", "owner", "plain")])
        calm = {k: [m.get("calm", False) for m in store.task("甲", k)["mismatches"] if m["kind"] == "ended"] for k in ("asked", "you", "owner", "plain")}
        self.assertEqual(calm, {"asked": [True], "you": [True], "owner": [True], "plain": [False]})
        told = {key for m in store.brief()["mismatches"] if m["kind"] == "ended" for key in m["tasks"]}
        self.assertEqual(told, {"asked", "you", "owner", "plain"})      # 给负责人的提醒照旧


class Tidy(Base):
    """人在页面上收拾看板：归档、放回、删掉没主的会话记录。主控写的内容不改。"""
    HOUR = 3600

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[{"key": "a", "title": "一件"}, {"key": "b", "title": "另一件", "waits_for": ["a"]}])
        self.store.update("p", "乙", intro="另一摊", tasks=[{"key": "z", "title": "别处"}])

    def keys(self, space="甲"):
        return [t["key"] for t in self.store.space(space)["tasks"]]

    def names(self):
        return sorted(s["name"] for s in self.store.spaces()["spaces"])

    def session(self, name, state="done", question="", **more):
        self.store.report_sessions("host", [{"name": name, "state": state, "question": question, "updated_at": self.clock.t, **more}])

    def unassigned(self):
        return [f["name"] for f in self.store.spaces()["unassigned"]]

    def test_archiving_hides_from_the_page_and_changes_nothing_the_agents_wrote(self):
        before = self.store.task("甲", "a")
        self.assertEqual([x["key"] for x in self.store.archive("user", "甲", "a")["archived"]], ["a"])
        self.assertEqual(self.keys(), ["b"])
        view = self.store.space("甲")
        self.assertEqual(([k for g in view["groups"] for k in g["tasks"]], view["graph"]["edges"]), (["b"], []))
        self.assertEqual(next(s for s in self.store.spaces()["spaces"] if s["name"] == "甲")["task_count"], 1)
        after = self.store.task("甲", "a")
        self.assertEqual((after.pop("archived"), after), (True, before))
        brief = {(t["space"], t["key"]): t.get("archived", False) for t in self.store.brief()["tasks"]}
        self.assertEqual((brief[("甲", "a")], brief[("甲", "b")]), (True, False))
        self.store.update("p", "甲", tasks=[{"key": "a", "status": "又有进展"}])
        self.assertEqual(self.keys(), ["b"])       # 普通进展不让它回来
        self.assertEqual(self.store.unarchive("user", "甲", "a")["archived"], [])
        self.assertEqual(sorted(self.keys()), ["a", "b"])

    def test_a_space_can_be_put_away_and_brought_back(self):
        self.store.archive("user", "乙")
        self.assertEqual(self.names(), ["甲"])
        self.assertEqual([(x["kind"], x["space"], x["title"]) for x in self.store.spaces()["archived"]], [("space", "乙", "乙")])
        self.assertTrue(self.store.space("乙")["archived"])
        self.assertTrue(next(s for s in self.store.brief()["spaces"] if s["name"] == "乙")["archived"])
        self.store.unarchive("user", "乙")
        self.assertEqual(self.names(), ["乙", "甲"])

    def test_nothing_with_an_open_question_can_be_put_away(self):
        ident = self.store.ask("p", "甲", "选哪个？", task="a")["id"]
        for args in (("甲", "a"), ("甲",)):
            with self.subTest(args), self.assertRaisesRegex(ValueError, "要你定"):
                self.store.archive("user", *args)
        self.store.archive("user", "甲", "b")        # 别的卡不受影响
        self.store.ask("p", "乙", "空间自己的事？")
        with self.assertRaisesRegex(ValueError, "要你定"):
            self.store.archive("user", "乙")
        self.store.answer("user", ident, note="好")
        self.store.archive("user", "甲", "a")

    def test_a_new_question_brings_it_back_for_good(self):
        self.store.archive("user", "甲", "a")
        self.store.archive("user", "甲", "b")
        self.store.archive("user", "甲")
        ident = self.store.ask("p", "甲", "还做不做？", task="a")["id"]
        self.assertEqual((self.names(), self.keys()), (["乙", "甲"], ["a"]))      # 只有问到的那张和它的空间回来
        self.store.answer("user", ident, note="做")
        self.assertEqual(self.keys(), ["a"])

    def test_deleting_an_orphan_lasts_until_it_says_something_new(self):
        self.session("孤儿", question="要合吗？")
        self.assertEqual(self.unassigned(), ["孤儿"])
        self.assertTrue(self.store.dismiss("user", "孤儿")["hidden"])
        self.assertEqual(self.unassigned(), [])
        self.assertEqual([m for m in self.store.brief()["mismatches"] if m.get("session") == "孤儿"], [])
        self.clock.t += 60
        self.session("孤儿", question="要合吗？")
        self.assertEqual(self.unassigned(), [])          # 同一句话重报不算新的
        self.session("孤儿", question="还有一件？")
        self.assertEqual(self.unassigned(), ["孤儿"])

    def test_undoing_a_delete_keeps_it_until_it_changes(self):
        self.session("孤儿", question="要合吗？")
        self.store.dismiss("user", "孤儿")
        self.clock.t += 25 * self.HOUR
        self.session("孤儿", question="要合吗？")
        self.assertFalse(self.store.restore("user", "孤儿")["hidden"])
        self.assertEqual(self.unassigned(), ["孤儿"])

    def test_only_an_orphan_that_stopped_can_be_deleted(self):
        self.store.update("p", "甲", tasks=[{"key": "a", "sessions": ["有主"]}])
        self.session("有主")
        self.session("在跑", state="running")
        self.session("主控", state="running")
        self.store.claim("主控", "主控", "乙")
        for name, word in (("有主", "不能删"), ("主控", "不能删"), ("在跑", "还在跑")):
            with self.subTest(name), self.assertRaisesRegex(ValueError, word):
                self.store.dismiss("user", name)
        flags = {f["name"]: f["deletable"] for s in [self.store.space("甲"), self.store.space("乙")] for f in s["unassigned"]}
        flags.update({f["name"]: f["deletable"] for f in self.store.spaces()["unassigned"]})
        self.assertEqual(flags, {"在跑": False, "主控": False})

    def test_left_alone_it_goes_after_a_day_of_asking_or_an_hour_unreadable(self):
        def report():
            self.session("问着", question="要合吗？")
            self.session("在跑", state="running")

        report()
        self.clock.t += 23 * self.HOUR
        report()
        self.assertEqual(sorted(self.unassigned()), ["在跑", "问着"])
        self.clock.t += 2 * self.HOUR
        report()
        self.assertEqual(self.unassigned(), ["在跑"])         # 在跑的不清
        self.session("问着", question="换了一句？")
        self.assertEqual(sorted(self.unassigned()), ["在跑", "问着"])      # 一变就回来，重新计时
        since = next(f for f in self.store.spaces()["unassigned"] if f["name"] == "问着")["since"]
        self.assertEqual(since, self.clock.t)
        self.session("读不到", state="running")
        self.session("读不到", state="unreadable", error="读不了")
        self.assertIn("读不到", self.unassigned())
        self.clock.t += self.HOUR + 1
        self.session("读不到", state="unreadable", error="读不了")
        self.assertNotIn("读不到", self.unassigned())

    def test_an_old_database_opens_and_has_nothing_put_away(self):
        db = sqlite3.connect(self.db)
        db.executescript("DROP TABLE user_archive; DROP TABLE user_dismissed;")
        db.close()
        self.store = Store(self.db, self.clock)
        self.assertEqual((self.store.spaces()["archived"], sorted(self.keys())), ([], ["a", "b"]))


class Activity(Base):
    """图标看的 activity：只有绑着的会话确实在跑才算在跑。"""

    def setUp(self):
        super().setUp()
        self.store = Store(self.db)

    def test_what_each_card_and_space_says_about_who_is_working(self):
        self.store.update("p", "甲", intro="事", tasks=[
            {"key": k, "title": k, "stage": "审阅中", "sessions": [k]} for k in ("run", "gone", "blind")]
            + [{"key": "none", "title": "none"}, {"key": "wait", "title": "wait", "waiting_on": "上游"},
               {"key": "later", "title": "later", "state": "planned"}])

        def report(**states):
            self.store.report_sessions("host", [{"name": k, "state": v} for k, v in states.items()])
            cards = {t["key"]: t["activity"] for t in self.store.space("甲")["tasks"]}
            return cards, self.store.spaces()["spaces"][0]["activity"]

        cards, space = report(run="running", gone="done", blind="unreadable")
        self.assertEqual(cards, {"run": "running", "gone": "stalled", "blind": "open", "none": "open",
                                 "wait": "waiting", "later": "planned"})
        self.assertEqual(space, "running")
        self.assertEqual(report(run="done", blind="unreadable")[1], "open")     # 说不清的盖过确定停了的
        self.store.update("p", "甲", tasks=[{"key": k, "state": "done"} for k in ("blind", "none")])
        self.assertEqual(report()[1], "stalled")
        self.store.update("p", "甲", tasks=[{"key": k, "state": "done"} for k in ("run", "gone")])
        self.assertEqual(report()[1], "waiting")
        self.store.update("p", "甲", tasks=[{"key": "wait", "state": "done"}])
        self.assertEqual(report()[1], "")


class HomeMessage(Base):
    """首页卡上给负责人留言：送不送得到照实说，处理完还看得到一天。"""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock, user="小明")
        self.store.update("p", "甲", intro="事", tasks=[{"key": "a", "title": "题"}])

    def home(self):
        return self.store.spaces()["spaces"][0]

    def test_the_whole_way_and_the_result_stays_for_a_day(self):
        self.store.claim("boss", "boss", "甲")
        sent = self.store.message("小明", "甲", "先做 a")
        self.assertEqual([(m["text"], m["status"]) for m in self.home()["messages"]], [("先做 a", "saved")])
        got = self.store.inbox("boss", session="boss", new_only=True, mine=True)
        self.assertEqual([m["id"] for m in got["messages"]], [sent["id"]])
        self.assertEqual(self.home()["messages"][0]["status"], "seen")
        self.store.done("boss", sent["id"], "做了")
        self.assertEqual([(m["status"], m["result"]) for m in self.home()["messages"]], [("processed", "做了")])
        view = self.store.space("甲")
        self.assertEqual(([m["id"] for m in view["done_messages"]], view["loose_messages"]), ([sent["id"]], []))
        self.assertEqual(self.store.brief()["messages"], [])          # 给 agent 的速览仍只有没处理的
        self.clock.t += 86400 + 1
        self.assertEqual(self.home()["messages"], [])

    def test_whether_it_can_be_delivered_is_said_as_it_is(self):
        self.assertEqual(self.home()["reach"], "none")
        self.store.heartbeat("someone", space="甲")
        self.assertEqual(self.home()["reach"], "waiting")             # 没人认领时，谁在等都收得到
        self.clock.t += 60
        self.store.claim("boss", "boss", "甲")
        self.assertEqual((self.home()["reach"], self.store.space("甲")["reach"]), ("away", "away"))
        self.store.heartbeat("别人", space="甲")
        self.assertEqual(self.home()["reach"], "away")                # 在等的不是负责人
        self.store.heartbeat("boss", space="甲", session="boss")
        self.assertEqual(self.home()["reach"], "waiting")
        self.clock.t += 60
        self.store.report_sessions("host", [{"name": "boss", "state": "done"}])
        self.assertEqual(self.home()["reach"], "gone")


class SummaryTime(Base):
    """现状那句的时间：写了或确认了才动，改别的不动；旧数据从变化记录里取。"""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="事", summary="在做", tasks=[{"key": "a", "title": "题"}])
        self.first = self.clock.t

    def home(self):
        return self.store.spaces()["spaces"][0]

    def test_saying_it_again_moves_the_time_and_nothing_else(self):
        self.assertEqual(self.home()["summary_at"], self.first)
        before, cursor = self.home(), self.store.changes()["cursor"]
        self.clock.t += 600
        self.store.update("p", "甲", summary="在做")
        after = self.home()
        self.assertEqual((after["summary_at"], self.store.space("甲")["summary_at"]), (self.clock.t, self.clock.t))
        self.assertEqual((after["seq"], after["changed_at"], self.store.changes()["cursor"]), (before["seq"], before["changed_at"], cursor))

    def test_other_writes_leave_it(self):
        self.clock.t += 600
        self.store.update("p", "甲", intro="换个简介", links=["https://example.com"], project_dir="x")
        self.store.update("p", "甲", tasks=[{"key": "a", "status": "动了"}])
        self.assertEqual(self.home()["summary_at"], self.first)

    def test_no_summary_no_time(self):
        self.store.update("p", "甲", summary="")
        self.assertIsNone(self.home()["summary_at"])

    def test_older_data_takes_the_time_from_the_change_record(self):
        self.clock.t += 600
        self.store.update("p", "甲", summary="换了一句")
        changed = self.clock.t
        self.clock.t += 600
        self.store.update("p", "甲", intro="后来改了简介")
        db = sqlite3.connect(self.db)
        db.execute("DROP TABLE summary_times")
        db.commit()
        self.assertEqual(Store(self.db, self.clock).spaces()["spaces"][0]["summary_at"], changed)
        db.execute("DELETE FROM changes WHERE field='summary'")
        db.commit()
        db.close()
        self.assertEqual(Store(self.db, self.clock).spaces()["spaces"][0]["summary_at"], self.clock.t)      # 记录也没有：退到 updated_at

    def test_writing_a_task_says_when_the_summary_has_fallen_behind(self):
        write = lambda **more: self.store.update("p", "甲", tasks=[{"key": "a", "status": f"第 {self.clock.t} 版"}], **more)
        self.clock.t += 2 * 3600 - 60
        self.assertNotIn("reminder", write())
        self.clock.t += 3600 + 120
        self.assertIn("现状是 3 小时前写的", write()["reminder"])
        self.assertEqual(self.home()["summary_at"], self.first)            # 只提醒，不代为刷新
        self.assertNotIn("reminder", self.store.update("p", "甲", intro="只改简介"))
        self.assertNotIn("reminder", write(summary="在做"))
        self.clock.t += 3 * 3600
        self.store.update("p", "甲", summary="")
        self.assertNotIn("reminder", write())

    def test_the_mcp_reply_keeps_the_reminder(self):
        self.clock.t += 3 * 3600
        result = self.store.update("p", "甲", tasks=[{"key": "a", "status": "动了"}])
        out = mcp_server.short("http://127.0.0.1:1", "board_update", {**result, "mismatches": []}, set())
        self.assertIn("小时前写的", out["reminder"])


class Graph(Base):
    """依赖视图的分层：由核心算，页面只画。"""
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("p", "甲", intro="一摊事", tasks=[
            {"key": "root", "title": "根"}, {"key": "owner", "title": "等上游的", "stage": "等 owner", "waiting_on": "owner"},
            {"key": "mid", "title": "中", "waits_for": ["root", "owner"]}, {"key": "leaf", "title": "叶子", "waits_for": ["mid"]},
            {"key": "far", "title": "跨层", "waits_for": ["leaf", "root"]}, {"key": "alone", "title": "独"},
            {"key": "queued", "title": "排队提", "waiting_on": "排队发给维护者", "stage": "等排队发"}])

    def graph(self):
        return self.store.space("甲")["graph"]

    def put(self, key, **fields):
        self.clock.t += 1
        self.store.update("p", "甲", tasks=[{"key": key, **fields}])

    def test_layers_follow_the_longest_path_and_the_first_one_splits(self):
        got = self.graph()
        self.assertEqual(got["columns"], [["root", "owner"], ["mid"], ["leaf"], ["far"]])
        self.assertEqual(got["outside"], ["owner", "queued"])
        self.assertEqual(got["lone"], ["alone", "queued"])      # 排队顺序不是依赖
        self.assertCountEqual(got["edges"], [["root", "mid"], ["owner", "mid"], ["mid", "leaf"], ["leaf", "far"],
                                             ["root", "far"]])
        self.assertEqual((got["held"], got["loops"], got["done"]), ({}, [], 0))

    def test_closed_tasks_are_counted_not_drawn(self):
        self.put("root", state="done")
        self.put("owner", state="done", stage="", waiting_on="")
        got = self.graph()
        self.assertEqual((got["columns"], got["done"]), ([["mid"], ["leaf"], ["far"]], 2))
        self.assertEqual(got["outside"], ["queued"])            # mid 的前置都收口了：能推进
        self.assertCountEqual(got["edges"], [["mid", "leaf"], ["leaf", "far"]])

    def test_a_paused_task_marks_everything_downstream(self):
        self.put("mid", state="paused")
        self.assertEqual(self.graph()["held"], {"leaf": ["中"], "far": ["中"]})
        self.put("owner", state="paused")
        self.assertEqual({k: sorted(v) for k, v in self.graph()["held"].items()},
                         {"mid": ["等上游的"], "leaf": sorted(["中", "等上游的"]), "far": sorted(["中", "等上游的"])})

    def test_a_loop_from_the_text_stays_in_one_layer(self):
        self.put("root", stage="等", waiting_on="叶子")           # root 等 leaf，leaf → mid → root
        got = self.graph()
        self.assertEqual(sorted(got["loops"]), ["leaf", "mid", "root"])
        self.assertEqual([sorted(c) for c in got["columns"]], [["owner"], ["leaf", "mid", "root"], ["far"]])

    def test_a_card_is_blocking_until_the_prerequisite_card_is_closed(self):
        url = "https://github.com/u/r/pull/9"
        self.put("alone", prs=[url])
        self.store.report_prs("github", [{"url": url, "state": "open", "ci": "passed"}])
        self.put("queued", stage="等 #9 先合", waiting_on="")
        self.store.report_prs("github", [{"url": url, "state": "merged", "ci": "passed"}])
        self.assertIn(["alone", "queued"], self.graph()["edges"])       # PR 合了只提醒，卡没收口还挡着
        self.assertEqual(next(c for c in self.store.space("甲")["tasks"] if c["key"] == "alone")["blocks"], 1)


class WhoIsAsking(Base):
    """红条只给要他出面的；话里写清谁在问、要不要他做事，不用会话名。"""
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.store = Store(self.db, self.clock)
        self.store.update("h", "甲", intro="事", tasks=[{"key": "t", "title": "打印版", "sessions": ["worker"]}])

    def says(self, name, state, question):
        self.store.report_sessions("a", [{"name": name, "state": state, "question": question, "updated_at": self.clock.t}])

    def items(self):
        return [(m["loud"], m["text"]) for m in self.store.space("甲")["session_mismatches"]]

    def test_a_workers_question_belongs_to_whoever_runs_the_space(self):
        self.store.claim("h", "boss", "甲")
        self.says("boss", "running", "")
        self.says("worker", "waiting", "把 #21 合掉")
        self.clock.t += 3600
        self.says("worker", "waiting", "把 #21 合掉")
        (loud, text), = self.items()
        self.assertEqual((loud, text), (False, "「打印版」的会话在等主控：把 #21 合掉（不用你做事）"))
        self.assertEqual(self.store.spaces()["spaces"][0]["mismatches"], 0)

    def test_with_nobody_running_it_he_is_told_what_to_do(self):
        self.says("worker", "waiting", "要不要合？")
        self.assertEqual(self.items(), [(False, "「打印版」的会话在等人回话：要不要合？")])
        self.clock.t += 15 * 60
        self.says("worker", "waiting", "要不要合？")
        self.assertEqual(self.items(), [(True, "「打印版」的会话在等人回话，现在没有主控在管：要不要合？。要你做的：叫一个会话接手")])

    def test_a_controller_gone_for_hours_is_nobody(self):
        self.store.claim("h", "boss", "甲")
        self.says("boss", "done", "")
        self.says("worker", "waiting", "要不要合？")
        self.clock.t += 3 * 3600
        self.says("worker", "waiting", "要不要合？")
        self.assertEqual([loud for loud, _ in self.items()], [True])

    def test_what_the_controller_asked_him_in_chat_says_so(self):
        self.store.claim("h", "boss", "甲")
        self.says("boss", "done", "发不发版？")
        self.assertEqual(self.items(), [(True, "主控在聊天里问了你，板上还没挂：发不发版？。要你做的：去聊天里回它")])

    def test_an_old_unprocessed_answer_does_not_cover_a_new_question(self):
        self.store.claim("h", "boss", "甲")
        ident = self.store.ask("h", "甲", "？", task="t", session="worker", options=["好"])["id"]
        self.store.answer("user", ident, choice="好")
        self.clock.t += 3600
        self.says("boss", "done", "另一件要你定")
        self.assertEqual([loud for loud, _ in self.items()], [True])

    def test_a_controller_that_says_running_but_has_gone_silent_is_nobody(self):
        self.store.claim("h", "boss", "甲")
        self.says("boss", "running", "")
        self.says("worker", "waiting", "要不要合？")
        self.clock.t += 3 * 3600
        self.says("worker", "waiting", "要不要合？")       # 只有干活会话还在上报
        self.assertEqual([loud for loud, _ in self.items()], [True])

    def test_an_item_he_answered_still_covers_the_question_until_it_is_processed(self):
        self.store.claim("h", "boss", "甲")
        ident = self.store.ask("h", "甲", "？", task="t", session="worker", options=["好"])["id"]
        self.clock.t += 100
        self.store.answer("user", ident, choice="好")
        self.clock.t += 2
        self.says("boss", "done", "那一项还在等你定")         # 话是他答之前写的，读到时他刚答完
        self.assertEqual(self.items(), [])
        self.store.done("h", ident, "办了")
        self.assertEqual(self.items(), [])                      # 同一句话，问完之后才处理的
        self.clock.t += 100
        self.says("boss", "done", "又有一件要你定")
        self.assertEqual([loud for loud, _ in self.items()], [True])


class UserName(Base):
    """拍板人的名字可配；以前写死名字的库，不配置也认得旧答复。"""
    def seed(self, name):
        store = Store(self.db, user=name)
        store.update("p", "甲", intro="事", tasks=[{"key": "t", "title": "题"}])
        ident = store.ask("p", "甲", "？", task="t", options=["好"])["id"]
        store.answer(name, ident, choice="好")
        store.message(name, "甲", "一句话")
        return ident

    def test_an_existing_database_says_who_the_user_is(self):
        self.seed("Sam")
        store = Store(self.db)
        self.assertEqual((store.user, store.user_source), ("Sam", "从库里认出"))
        self.assertEqual([m["status"] for m in store.space("甲")["loose_messages"]], ["saved"])
        self.assertEqual(len(store.inbox("proxy", "甲")["messages"]), 1)

    def test_a_configured_name_wins_and_a_new_database_uses_user(self):
        self.assertEqual((Store(self.db).user, Store(self.db).user_source), ("user", "默认"))
        self.seed("Sam")
        self.assertEqual((Store(self.db, user=" Kim ").user, Store(self.db, user="").user), ("Kim", "Sam"))

    def test_only_a_configured_name_is_looked_for_in_text(self):
        for user, tucked in ((None, ["t"]), ("Sam", [])):
            with self.subTest(user=user):
                store = Store(Path(self.tmp.name) / f"{user}.db", user=user)
                store.update("p", "甲", intro="事", tasks=[
                    {"key": "t", "title": "题", "stage": "等回复", "waiting_on": "Sam 和 user research 的结论"}])
                self.assertEqual(list(store.space("甲")["tucked"]), tucked)

    def test_the_page_and_the_command_line_ask_the_server_for_the_name(self):
        server = make_server(self.db, 0, user="Sam")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        client.call(url, "/api/update", {"by": "p", "space": "甲", "intro": "事"})
        client.call(url, "/api/message", {"by": "Sam", "space": "甲", "text": "话"})
        self.assertEqual(client.call(url, "/api/spaces")["user"], "Sam")
        done = subprocess.run([sys.executable, str(APP / "tb.py"), "--url", url, "inbox"],
                              capture_output=True, env={k: v for k, v in ENV.items() if k != "TB_SESSION"}, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        got = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual([(m["text"], m["status"]) for m in got["messages"]], [("话", "saved")])      # 只看，不记已看到


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class LoneCards(unittest.TestCase):
    def test_active_tasks_without_links_are_not_folded(self):
        script = (APP / "web" / "app.js").read_text(encoding="utf-8")
        split = next(line for line in script.splitlines() if line.startswith("const splitLone"))
        run = split + """
const t = (key, state, full) => ({ key, state, full });
const got = splitLone([t('run', 'active'), t('next', 'planned'), t('held', 'paused'), t('ask', 'planned', true)], (x) => !!x.full);
console.log(JSON.stringify(got.map((l) => l.map((x) => x.key))));"""
        done = subprocess.run([shutil.which("node"), "-"], input=run, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [["ask", "run"], ["next", "held"]])


if __name__ == "__main__":
    unittest.main()
