"""桌面版会话来源：夹具里的进程登记和会话清单，虚构数据。没有 adapters 目录时整组跳过。"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parent.parent / "src" / "heimdl"
sys.path.insert(0, str(APP))

from core import Store              # noqa: E402
import texts                        # noqa: E402
texts.DEFAULT_LANG = "zh"         # 和 test_adapters 一样

if (APP / "adapters").is_dir():
    from adapters import claude_code, claude_desktop, desktop_sessions
else:
    claude_code = claude_desktop = desktop_sessions = None

A, B = "local_aaaaaaaa-0000", "local_bbbbbbbb-0000"


@unittest.skipUnless(claude_desktop, "没有适配层")
class Desktop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.jobs, self.sessions = root / "jobs", root / "sessions"
        self.records = root / "app" / "claude-code-sessions" / "account" / "org"
        for folder in (self.jobs, self.sessions, self.records, root / "projects" / "p"):
            folder.mkdir(parents=True)
        self.desktop = claude_desktop.Desktop(root, [root / "app"], talk=claude_code.messages)
        self.now = time.time()

    def register(self, ident=A, name="菜谱主控", status="busy", file=None, **more):
        row = {"pid": os.getpid(), "entrypoint": "claude-desktop-3p", "hostSessionId": ident, "sessionId": "s-" + ident,
               "name": name, "status": status, "statusUpdatedAt": self.now * 1000, "updatedAt": self.now * 1000, **more}
        (self.sessions / f"{file or ident}.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")

    def keep(self, ident=A, title="菜谱主控", **more):
        row = {"title": title, "cliSessionId": "s-" + ident, "isArchived": False, "lastActivityAt": self.now * 1000,
               "cwd": "D:/x", **more}
        (self.records / f"{ident}.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")

    def job(self, short, name, state, ago=0):
        (self.jobs / short).mkdir()
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now - ago))
        (self.jobs / short / "state.json").write_text(json.dumps(
            {"name": name, "state": state, "tempo": "idle", "updatedAt": stamp}, ensure_ascii=False), encoding="utf-8")

    def collect(self, mapped=None, hours=24, bound=(), alive=(), desktop=True):
        facts = claude_code.collect(self.jobs, mapped or {}, hours, {"bound": list(bound), "alive": list(alive)},
                                    self.desktop if desktop else None)
        return {f["name"]: f for f in facts}

    def states(self, **more):
        return {name: fact["state"] for name, fact in self.collect(**more).items()}

    def test_registry_status_becomes_the_session_state(self):
        for status, state in (("busy", "running"), ("waiting", "waiting"), ("idle", "done"), ("shell", "running"),
                              ("mystery", "unreadable")):
            self.register(status=status, waitingFor="permission prompt")
            fact = self.collect({"ctl": A})["ctl"]
            self.assertEqual(fact["state"], state, status)
            self.assertEqual(fact.get("question", ""), "permission prompt" if status == "waiting" else "", status)
        self.register(status="shell")
        self.assertEqual(self.collect({"ctl": A})["ctl"]["children"], 1)

    def said(self, ident, *entries):
        path = Path(self.tmp.name) / "projects" / "p" / f"s-{ident}.jsonl"
        path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")

    def test_progress_is_the_last_message_not_the_file_time(self):
        at = lambda stamp: {"type": "assistant", "uuid": stamp, "timestamp": stamp, "message": {"content": [{"type": "text", "text": "在改"}]}}
        self.register(statusUpdatedAt=1_000_000)
        self.assertEqual(self.collect({"ctl": A})["ctl"]["updated_at"], 1000)     # 记录里还没有消息
        self.said(A, at("2027-01-15T08:00:00.000Z"), {"type": "queue-operation", "operation": "enqueue"},
                  {"type": "system", "timestamp": "2027-01-15T09:00:00.000Z"})    # 记账行改了文件时间，不算动过
        for ident in (A, B):
            self.assertEqual(self.collect({"ctl": A})["ctl"]["updated_at"], 1800000000.0, ident)
        (self.sessions / f"{A}.json").unlink()
        self.keep()
        self.assertEqual(self.collect({"ctl": A})["ctl"]["updated_at"], 1800000000.0)

    def agent(self, name, ago=0, said_ago=None, meta={}, ident=A):
        """一个子代理的记录和元数据；ago 是文件时间，said_ago 是最后一条记录的时间。meta=None 不写元数据。"""
        folder = Path(self.tmp.name) / "projects" / "p" / f"s-{ident}" / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        said = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now - (ago if said_ago is None else said_ago)))
        log = folder / f"agent-{name}.jsonl"
        log.write_text(json.dumps({"type": "user", "timestamp": said}) + "\n" + json.dumps({"type": "system"}) + "\n",
                       encoding="utf-8")
        os.utime(log, (self.now - ago, self.now - ago))
        if meta is not None:
            (folder / f"agent-{name}.meta.json").write_text(
                meta if isinstance(meta, str) else json.dumps(meta), encoding="utf-8")

    def working(self, **more):
        fact = self.collect({"ctl": A}, **more)["ctl"]
        return fact["state"], fact["children"]

    def test_a_stopped_session_with_a_working_subagent_is_running(self):
        self.register(status="idle", startedAt=(self.now - 7200) * 1000)
        self.assertEqual(self.working(), ("done", 0))
        self.agent("one")
        self.agent("two", ago=20 * 60)
        self.assertEqual(self.working(), ("running", 2))
        for status, want in (("shell", ("running", 3)), ("busy", ("running", 2)), ("waiting", ("waiting", 2))):
            self.register(status=status, startedAt=(self.now - 7200) * 1000)
            self.assertEqual(self.working(), want, status)

    def test_what_does_not_count_as_a_working_subagent(self):
        self.register(status="idle", startedAt=(self.now - 7200) * 1000)
        self.agent("finished", meta={"finished": True})
        self.agent("stopped", meta={"stoppedByUser": True})
        self.agent("copied", meta={"stoppedForCopy": True})
        self.agent("silent", ago=31 * 60)
        self.agent("touched", ago=0, said_ago=31 * 60)          # 只是文件时间动了
        self.agent("no-meta", meta=None)
        self.agent("broken-meta", meta="{半截")
        self.agent("someone-else", ident=B)
        self.assertEqual(self.working(), ("done", 0))
        self.agent("resumed", meta={"stoppedByUser": False})
        self.assertEqual(self.working(), ("running", 1))
        with mock.patch.object(desktop_sessions, "subagents", side_effect=RuntimeError("格式变了")), mock.patch("sys.stderr"):
            self.assertEqual(self.working(), ("done", 0))       # 数不出来按没有，状态照报

    def test_a_subagent_does_not_outlive_the_process(self):
        self.agent("left", ago=120)
        self.register(status="idle", startedAt=(self.now - 60) * 1000)      # 进程是后来才起的
        self.assertEqual(self.working(), ("done", 0))
        (self.sessions / f"{A}.json").unlink()
        self.agent("fresh")
        self.keep()
        self.assertEqual(self.working(), ("done", 0))                       # 没有进程就没有子代理

    def test_the_card_does_not_stall_while_a_subagent_works(self):
        store = Store(Path(self.tmp.name) / "board.db")
        store.update("proxy", "菜谱", intro="菜谱应用这一版", tasks=[{"key": "p1", "title": "第一批", "sessions": ["菜谱主控"]}])
        self.register(status="idle")

        def shown():
            store.report_sessions("claude_code", list(self.collect(bound=store.watched()["bound"]).values()))
            return store.space("菜谱")["tasks"][0]["display_state"]

        self.assertEqual(shown(), "stalled")
        self.agent("one")
        self.assertEqual(shown(), "running")

    def test_side_chats_are_not_sessions_of_their_own(self):
        self.register(A, "Side chat")
        self.register(B, "起的别名", file="b")
        self.keep(B, "Side chat")
        self.assertEqual(self.collect(bound=["Side chat", "起的别名"]), {})
        self.assertEqual(self.states(mapped={"ctl": A}), {"ctl": "running"})      # 明确按编号指定的照报

    def test_command_line_and_child_sessions_are_not_reported(self):
        self.register(A, "命令行", entrypoint="cli")
        self.register(B, "子代理", entrypoint="sdk-cli")
        self.assertEqual(self.collect(), {})

    def test_a_running_session_is_discovered_by_its_name(self):
        self.register()
        fact = self.collect()["菜谱主控"]
        self.assertEqual((fact["state"], fact["discovered"], fact["ref"]), ("running", True, A))
        self.assertEqual(self.collect(hours=0), {})
        self.assertEqual(self.collect(desktop=False), {})

    def test_a_dead_process_is_not_running(self):
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        self.register(pid=gone.pid)
        self.assertEqual(self.collect(), {})
        self.assertEqual(self.collect({"ctl": A})["ctl"]["state"], "unreadable")      # 清单里也没有
        if os.name == "nt":
            self.register(procStart="1")            # 进程号被别人接着用了
            self.assertEqual(self.collect(), {})

    def test_an_unloaded_session_has_stopped_only_if_the_app_still_lists_it(self):
        self.keep()
        self.assertEqual(self.states(mapped={"ctl": A}), {"ctl": "done"})
        self.assertEqual(self.states(bound=["菜谱主控"]), {"菜谱主控": "done"})
        self.assertEqual(self.states(alive=["菜谱主控"]), {"菜谱主控": "done"})
        self.assertEqual(self.states(), {})                                 # 没人盯着就不翻旧账
        (self.records / f"{A}.json").write_text("{半截", encoding="utf-8")
        fact = self.collect({"ctl": A})["ctl"]
        self.assertEqual(fact["state"], "unreadable")
        self.assertIn("读不到", fact["error"])

    def test_a_broken_registration_of_a_live_process_proves_nothing(self):
        self.keep()
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        (self.sessions / f"{gone.pid}.json").write_text("{半截", encoding="utf-8")
        self.assertEqual(self.states(mapped={"ctl": A}), {"ctl": "done"})       # 残留的坏文件不算
        (self.sessions / f"{os.getpid()}.json").write_text("{半截", encoding="utf-8")
        self.assertEqual(self.states(mapped={"ctl": A}), {"ctl": "unreadable"})

    def test_sessions_sharing_a_name_never_take_turns_with_it(self):
        self.register(A)
        self.register(B, status="idle", updatedAt=(self.now + 60) * 1000)
        facts = self.collect(bound=["菜谱主控"])
        self.assertEqual({n: f["state"] for n, f in facts.items()},
                         {"菜谱主控": "unreadable", "菜谱主控@aaaaaaaa": "running"})       # 停着又没人盯的那个不列
        self.assertIn("编号", facts["菜谱主控"]["error"])
        self.assertEqual(self.states(mapped={"菜谱主控": A}), {"菜谱主控": "running"})      # 按编号指定就清楚了

    def test_unloaded_sessions_sharing_a_title_are_unreadable(self):
        self.keep(A)
        self.keep(B)
        self.assertEqual(self.states(bound=["菜谱主控"]), {"菜谱主控": "unreadable"})
        self.keep(B, isArchived=True)
        fact = self.collect(bound=["菜谱主控"])["菜谱主控"]
        self.assertEqual((fact["state"], fact["ref"]), ("done", A))
        self.register(B, status="busy")                     # 有一个跑起来了：以跑着的为准
        self.assertEqual(self.collect(bound=["菜谱主控"])["菜谱主控"]["ref"], B)

    def test_the_newer_of_a_job_and_a_desktop_session_keeps_the_name(self):
        self.job("1234abcd", "菜谱主控", "done", ago=3600)
        self.register()
        facts = self.collect(bound=["菜谱主控"])
        self.assertEqual({n: f["ref"] for n, f in facts.items()}, {"菜谱主控": A})
        self.assertEqual(self.states(bound=["菜谱主控"], desktop=False), {"菜谱主控": "done"})

    def test_a_bad_field_never_takes_the_adapter_down(self):
        self.job("1234abcd", "后台主控", "working")
        self.register(updatedAt="2027-01-02T00:00:00Z")
        self.assertEqual(self.states(bound=["后台主控"]), {"后台主控": "running", "菜谱主控": "running"})
        self.register(pid=10 ** 30)                                  # 系统调用收不下的进程号
        self.keep(title={"text": "菜谱主控"})                          # 标题成了对象
        self.assertEqual(self.states(mapped={"ctl": A}, bound=["后台主控", "菜谱主控"])["后台主控"], "running")
        with mock.patch.object(desktop_sessions, "registry", side_effect=RecursionError()), \
                mock.patch.object(desktop_sessions, "listed", side_effect=RecursionError()), mock.patch("sys.stderr"):
            self.assertEqual(self.states(mapped={"ctl": A}, bound=["后台主控"]), {"ctl": "unreadable", "后台主控": "running"})

    def test_a_format_change_never_turns_a_running_session_into_a_stopped_one(self):
        self.keep()
        for change in ({"entrypoint": "desktop-app"}, {"hostSessionId": None, "hostSessionID": A}):
            self.register(status="busy", **change)
            fact = self.collect({"ctl": A})["ctl"]
            self.assertEqual(fact["state"], "unreadable", change)
        self.assertTrue(desktop_sessions.registry(Path(self.tmp.name))[1])      # 单独加载它的工具也看得出有读不出的

    def test_killed_while_working_or_asking_is_not_finished(self):
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        self.keep()
        for status, state in (("waiting", "unreadable"), ("busy", "unreadable"), ("idle", "done"), ("shell", "done")):
            self.register(pid=gone.pid, status=status)
            self.assertEqual(self.states(mapped={"ctl": A}), {"ctl": state}, status)
        self.register(pid=gone.pid, status="waiting", statusUpdatedAt=(self.now - 3 * 86400) * 1000)
        self.assertEqual(self.states(mapped={"ctl": A}), {"ctl": "done"})      # 后来又用过：那是早先的残留

    def test_a_name_held_by_a_background_job_is_not_given_to_a_stopped_session(self):
        self.job("1234abcd", "菜谱主控", "blocked", ago=1800)
        self.keep()
        facts = self.collect(bound=["菜谱主控"])
        self.assertEqual({n: (f["state"], f["ref"]) for n, f in facts.items()}, {"菜谱主控": ("waiting", "1234abcd")})
        (self.jobs / "1234abcd" / "state.json").unlink()
        (self.jobs / "1234abcd").rmdir()
        self.job("5678abcd", "菜谱主控", "done", ago=3 * 86400)                 # 早就结束的旧任务不占名字
        self.assertEqual(self.collect(bound=["菜谱主控"])["菜谱主控"]["ref"], A)

    def test_archived_twins_are_not_guessed_between(self):
        self.keep(A, isArchived=True)
        self.keep(B, isArchived=True, lastActivityAt=1000)
        self.assertEqual(self.states(bound=["菜谱主控"]), {"菜谱主控": "unreadable"})

    def test_a_running_session_renamed_only_in_the_app_keeps_its_watched_title(self):
        self.keep(B, lastActivityAt=1000)                 # 很久以前同名的那个
        self.keep(A)
        self.register(A, "菜谱主控的别名")
        facts = self.collect(bound=["菜谱主控"])
        self.assertEqual({n: (f["state"], f["ref"]) for n, f in facts.items()}, {"菜谱主控": ("running", A)})

    def test_the_board_stops_saying_never_reported(self):
        store = Store(Path(self.tmp.name) / "board.db")
        store.update("proxy", "菜谱", intro="菜谱应用这一版", tasks=[{"key": "p1", "title": "第一批", "sessions": ["菜谱主控"]}])
        self.register()
        store.report_sessions("claude_code", list(self.collect(bound=store.watched()["bound"]).values()))
        self.assertEqual(store.space("菜谱")["tasks"][0]["facts"][0]["state"], "running")

    def test_the_launcher_switches_the_source_on_only_when_asked(self):
        import run
        config = Path(self.tmp.name) / "run.json"
        for options, present in (({}, False), ({"desktop": False}, False), ({"desktop": True}, True)):
            config.write_text(json.dumps({"adapters": {"claude_code": options}}), encoding="utf-8")
            self.assertEqual("--desktop" in run.load(config)["claude_code"], present, options)

    def test_command_reads_the_desktop_app_directories(self):
        self.register()
        with mock.patch.object(desktop_sessions, "app_dirs", lambda: []), mock.patch.object(claude_code, "call") as call, \
                mock.patch("sys.stdout"), mock.patch.object(claude_code.digest, "run_round"):
            call.side_effect = lambda url, path, body=None, **more: {"sessions": []} if body else {"bound": [], "alive": []}
            self.assertEqual(claude_code.main(["--jobs-dir", str(self.jobs), "--desktop"]), 0)
        sent = call.call_args_list[-1].args[2]["sessions"]
        self.assertEqual([(s["name"], s["state"]) for s in sent], [("菜谱主控", "running")])


@unittest.skipUnless(desktop_sessions, "没有适配层")
class Reader(unittest.TestCase):
    """读取模块另有工具按路径单独加载，这里守住它的用法。"""

    def test_loads_alone_and_keeps_its_shapes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            records = root / "app" / "claude-code-sessions" / "account" / "org"
            records.mkdir(parents=True)
            (root / "sessions").mkdir()
            (root / "sessions" / "1.json").write_text(json.dumps(
                {"pid": os.getpid(), "entrypoint": "claude-desktop", "hostSessionId": A, "sessionId": "now"}), encoding="utf-8")
            (records / f"{A}.json").write_text(json.dumps(
                {"title": "菜谱主控", "cliSessionId": "now", "priorCliSessionIds": ["then"], "lastActivityAt": 2000}), encoding="utf-8")
            script = """
import importlib.util, json, sys
path, root, ident = sys.argv[1:]
before = list(sys.path)
spec = importlib.util.spec_from_file_location("alone", path)
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
live, broken = reader.registry(root)
print(json.dumps([sys.path == before, sorted(set(sys.modules) & {"adapters", "core", "texts", "client"}), list(live), broken,
                  reader.listed([root + "/app"], ident), reader.listed([root + "/app"], "local_*"), len(reader.app_dirs()) > 0,
                  reader.subagents(root, live[ident])]))
"""
            done = subprocess.run([sys.executable, "-I", "-c", script, str(APP / "adapters" / "desktop_sessions.py"), tmp, A],
                                  capture_output=True, check=True)
        row = {"title": "菜谱主控", "archived": False, "sessions": ["then", "now"], "cwd": "", "at": 2.0}
        self.assertEqual(json.loads(done.stdout), [True, [], [A], False, {A: row}, {}, True, 0])


if __name__ == "__main__":
    unittest.main()
