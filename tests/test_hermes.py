"""Hermes 适配器：聊天里问了、板上没有，才报在等人。"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "src" / "heimdl"
sys.path[:0] = [str(ROOT), str(ROOT / "adapters")]
import server  # noqa: E402
from client import call  # noqa: E402
import texts  # noqa: E402
texts.DEFAULT_LANG = "zh"     # 这些测试断言的是中文那一套；英文的在 test_texts.py

if (ROOT / "adapters").is_dir():
    import hermes  # noqa: E402
else:
    hermes = None


@unittest.skipUnless(hermes, "没有适配层")
class HermesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "ask.json"
        self.httpd = server.make_server(Path(self.dir.name) / "t.db", 0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        call(self.url, "/api/update", {"by": "a", "space": "S", "intro": "测试", "tasks": [{"key": "k", "title": "T"}]})
        call(self.url, "/api/claim", {"by": "a", "space": "S", "session": "my-proxy"})

    def report(self, question):
        self.file.write_text(json.dumps({"name": "my-proxy", "question": question, "at": 1.0}), encoding="utf-8")
        self.assertEqual(hermes.main(["--url", self.url, "--file", str(self.file)]), 0)
        return [m["text"] for m in call(self.url, "/api/space", query={"name": "S"})["session_mismatches"]]

    def test_the_configured_chat_link_is_reported_even_if_the_question_file_is_unreadable(self):
        def link():
            self.assertEqual(hermes.main(["--url", self.url, "--file", str(self.file), "--chat", "https://example.org/chat/7"]), 0)
            return call(self.url, "/api/space", query={"name": "S"})["owner_link"]

        self.write(time.time(), "")
        self.assertEqual(link(), "https://example.org/chat/7")
        self.file.write_text("{half", encoding="utf-8")
        self.assertEqual(link(), "https://example.org/chat/7")

    def test_no_file_reports_nothing(self):
        self.assertIsNone(hermes.fact(self.url, self.file))

    def test_asked_only_in_chat_shows_red_until_it_is_on_the_board(self):
        self.assertIn("同意就回“收”", self.report("同意就回“收”")[0])
        call(self.url, "/api/ask", {"by": "a", "space": "S", "task": "k", "question": "收不收", "session": "my-proxy"})
        self.assertEqual(self.report("同意就回“收”"), [])

    def test_open_decision_covers_later_reminders(self):
        call(self.url, "/api/ask", {"by": "a", "space": "S", "task": "k", "question": "收不收", "session": "my-proxy"})
        self.assertEqual(self.report("还在等你定上一件"), [])

    def test_reply_without_a_question_clears_it(self):
        self.report("同意就回“收”")
        self.assertEqual(self.report(""), [])

    def write(self, at, question="同意就回“收”"):
        self.file.write_text(json.dumps({"name": "my-proxy", "question": question, "at": at}), encoding="utf-8")

    def red(self, covered):
        found = hermes.fact(self.url, self.file, covered)
        call(self.url, "/api/facts/sessions", {"by": "hermes", "sessions": [found]})
        return bool(call(self.url, "/api/space", query={"name": "S"})["session_mismatches"])

    def ask(self, task=None):
        # 上一轮报过别的问句：事项记下的是那一句，核心就认不出这一句已经答过
        self.write(time.time(), "上一轮的问句")
        self.red(set())
        return call(self.url, "/api/ask", {"by": "a", "space": "S", "task": task, "question": "收不收",
                                          "session": "my-proxy"})["id"]

    def answer(self, ident) -> float:
        """答复记在 2 秒前，返回那个时间；问句写在它之前还是之后，由各测试用 at 说清。

        不靠先后两次取时钟：Windows 上旧 Python 的时钟约 16 毫秒一格，挨着的两步可能记成同一时刻。
        """
        answered = time.time() - 2
        self.httpd.store.now = lambda: answered
        call(self.url, "/api/answer", {"by": "user", "id": ident, "choice": "收"})
        call(self.url, "/api/done", {"by": "a", "id": ident, "result": "收了"})
        self.httpd.store.now = time.time
        return answered

    def test_once_covered_stays_covered_after_he_answers(self):
        covered = set()
        ident = self.ask()      # 不挂任务：处理完后接口里查不到，只能靠记住
        self.write(time.time())
        self.assertFalse(self.red(covered))
        self.answer(ident)
        self.assertFalse(self.red(covered))

    def test_newly_written_question_is_judged_again(self):
        covered = set()
        ident = self.ask("k")
        self.write(time.time() - 3)
        self.assertFalse(self.red(covered))
        self.write(self.answer(ident) + 1)      # 他答完之后又写了一句
        self.assertTrue(self.red(covered))

    def test_answered_before_the_question_was_written_stays_red(self):
        self.write(self.answer(self.ask("k")) + 1)
        self.assertTrue(self.red(set()))

    def test_answered_but_not_processed_when_the_reply_ends(self):
        ident = self.ask("k")
        call(self.url, "/api/answer", {"by": "user", "id": ident, "choice": "收"})
        self.write(time.time())          # 这一轮的话是他答之前写的
        self.assertFalse(self.red(set()))

    def test_first_read_after_he_answered_and_it_was_closed(self):
        self.write(self.answer(self.ask("k")) - 1)      # 问句写在他答复之前
        self.assertFalse(self.red(set()))

    def test_the_same_instant_cannot_be_ordered_so_it_stays_red(self):
        # 分不出先后时按没答过算：多提醒一次看得见；算成答过的话，这句问话就再也不出现了
        self.write(self.answer(self.ask("k")))
        self.assertTrue(self.red(set()))


if __name__ == "__main__":
    unittest.main()
